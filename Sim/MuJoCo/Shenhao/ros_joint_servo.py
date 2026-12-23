"""ROS 1 host for Unity ROS-TCP joint targets. All eRob angles here are degrees.

The servo is independent of rospy so the same code can be checked against the
CAD plant without starting ROS or opening a connection to a robot.
"""

import argparse
from collections import deque
import json
import math
from pathlib import Path
import secrets
import sys
import threading
import time

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_limits import Limits, SIM_LIMITS, five_angles
from ros_driver import JOINT_NAMES, VR_SIM_NAMESPACE


PERIOD = 0.01
SENSOR_AGE = 0.10
ECHO_AGE = 0.15
COMMAND_AGE = 0.20


def ordered_feedback(names, positions):
    if len(names) != 5 or set(names) != set(JOINT_NAMES) or len(positions) != 5:
        return None
    by_name = dict(zip(names, positions))
    return five_angles([by_name[name] for name in JOINT_NAMES])


def jacobian(q_deg):
    """d(base_link position of link4) / d(J1..3 rad), matching ShenhaoSpatialPose."""
    yaw, shoulder, elbow = np.deg2rad(q_deg[:3])
    c, s = math.cos(yaw), math.sin(yaw)
    a, b = shoulder, elbow - shoulder
    r = -0.414 * math.sin(a) + 0.2667 * math.sin(b)
    dr2 = -0.414 * math.cos(a) - 0.2667 * math.cos(b)
    dr3 = 0.2667 * math.cos(b)
    return np.array([[-r * s - 0.001 * c, dr2 * c, dr3 * c],
                     [r * c - 0.001 * s, dr2 * s, dr3 * s],
                     [0.0, r, -0.2667 * math.sin(b)]])


def capped(vector, maximum):
    return vector * (maximum / max(maximum, float(np.linalg.norm(vector))))


class Admittance:
    """Experimental translation only. Wrench is external force ON link4 in base_link."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.x = np.zeros(3)
        self.v = np.zeros(3)

    def correction(self, q_nominal, force, dt):
        force = np.asarray(force)
        norm = np.linalg.norm(force)
        external = force * (max(0.0, norm - 0.5) / max(norm, 1e-9))
        # M*x'' + D*x' + K*x = F. Semi-implicit Euler, SI units.
        self.v = capped(self.v + (external - 90 * self.v - 1000 * self.x) * (dt / 2), 0.012)
        proposed = self.x + dt * self.v
        self.x = capped(proposed, 0.006)
        if np.linalg.norm(proposed) > 0.006:
            self.v.fill(0.0)
        # Local DLS correction relative to the *nominal* solution. Do not
        # integrate a force offset into subsequent nominal hand targets.
        u, sigma, vt = np.linalg.svd(jacobian(q_nominal))
        damping = 0.003 + 0.027 * max(0.0, 1.0 - sigma[-1] / 0.05) ** 2
        inverse = sigma / (sigma**2 + damping**2)
        return capped(np.rad2deg(vt.T @ (inverse * (u.T @ self.x))), 2.0)


class JointServo:
    def __init__(self, limits, velocity_gain, admittance=False):
        self.limits = limits
        self.gain = np.array(velocity_gain, dtype=float)
        if self.gain.shape != (3,) or not np.isfinite(self.gain).all() or min(self.gain) <= 0:
            raise ValueError("Need three calibrated positive deg/s per velocity unit")
        self.compliance = Admittance() if admittance else None
        self.history = deque(maxlen=64)
        self.sample = 0
        self.q = self.target = self.force = None
        self.q_at = self.force_at = self.last_tick = -math.inf
        self.last_q_stamp = self.last_force_stamp = 0
        self.brake_until = -math.inf
        self.hold = None
        self.reset("waiting for joints", 0.0)

    def stop_motion(self, now):
        if self.active:
            self.brake_until = now + COMMAND_AGE
            self.hold = self.q[3:] if self.q is not None and now - self.q_at <= SENSOR_AGE else None
        self.active = self.arm = self.grip = False
        self.velocity = np.zeros(3)
        self.target = self.q
        if self.compliance:
            self.compliance.reset()

    def reset(self, reason, now):
        if getattr(self, "stream", ""):
            self.stop_motion(now)
        self.active = self.arm = self.grip = False
        self.stream = ""
        self.epoch = secrets.token_hex(12)
        self.seq = self.accepted = 0
        self.command_at = -math.inf
        self.history.clear()
        self.reason = reason

    def feedback(self, names, positions, stamp, ros_time, now):
        self.watchdog(now)
        q = ordered_feedback(names, positions)
        if (q is None or self.limits.unsafe(q) or not self.last_q_stamp < stamp
                or not 0 <= ros_time - stamp <= SENSOR_AGE):
            self.reset("invalid, delayed or out-of-range joints", now)
            self.q = self.hold = None
            return
        self.last_q_stamp = stamp
        self.q, self.q_at = q, now - (ros_time - stamp)
        if self.reason == "waiting for joints":
            self.reason = "feedback live"
        self.sample += 1
        self.history.append((self.sample, self.q_at))

    def wrench(self, frame, force, stamp, ros_time, now):
        self.watchdog(now)
        if (frame != "base_link" or len(force) != 3 or not np.isfinite(force).all()
                or np.linalg.norm(force) > 12 or not self.last_force_stamp < stamp
                or not 0 <= ros_time - stamp <= SENSOR_AGE):
            self.reset("invalid or excessive external force", now)
            self.force = None
            return
        self.last_force_stamp = stamp
        self.force, self.force_at = force, now - (ros_time - stamp)

    def fresh(self, now):
        return (self.q is not None and now - self.q_at <= SENSOR_AGE and
                (not self.compliance or (self.force is not None and now - self.force_at <= SENSOR_AGE)))

    def watchdog(self, now):
        if self.stream and (not self.fresh(now) or now - self.command_at > COMMAND_AGE):
            self.reset("feedback or Unity timed out", now)

    def command(self, data, now):
        self.watchdog(now)
        if len(data) > 2048:
            return False
        try:
            msg = json.loads(data)
        except (ValueError, RecursionError):
            return False
        if not isinstance(msg, dict) or msg.get("epoch") != self.epoch:
            return False
        seq, stream, action = msg.get("seq"), msg.get("stream"), msg.get("action")
        if (type(seq) is not int or not self.seq < seq < 2**53 or not isinstance(stream, str)
                or not 1 <= len(stream) <= 40 or (self.stream and self.stream != stream)):
            return False
        if action == "hold" and self.stream:
            self.reset("disabled", now)
            return True
        echo = msg.get("feedback_seq")
        if (not self.fresh(now) or type(echo) is not int or
                not any(n == echo and now - at <= ECHO_AGE for n, at in self.history)):
            return False
        if action == "idle":
            self.stop_motion(now)
            self.stream = stream
            self.reason = "ready"
        elif (action == "drive" and self.stream and msg.get("mode") == "joint_abs"
              and msg.get("robotType") == "5" and msg.get("type") == "control"):
            target = five_angles(msg.get("target"))
            arm, grip = msg.get("arm_motion"), msg.get("gripper_motion")
            if (not target or type(arm) is not bool or type(grip) is not bool or not (arm or grip)
                    or self.limits.unsafe(target)):
                self.reset("invalid target", now)
                return False
            # Latch inactive position axes once. Re-issuing the measured value
            # on every tick can integrate measurement noise into a slow drift.
            if not self.active or (self.arm and not arm):
                self.wrist_hold = self.q[3]
            if not self.active or (self.grip and not grip):
                self.gripper_hold = self.q[4]
            self.nominal, self.arm, self.grip = target, arm, grip
            self.active = True
            self.reason = "tracking"
        else:
            return False
        self.seq, self.command_at = seq, now
        return True

    def tick(self, now):
        dt = now - self.last_tick
        self.last_tick = now
        if dt > SENSOR_AGE and self.stream and math.isfinite(dt):
            self.reset("servo scheduling gap", now)
        self.watchdog(now)
        if self.active:
            dt = min(max(dt, 0.0), 0.02)
            request = np.array(self.nominal)
            if self.compliance:
                if self.arm:
                    request[:3] += self.compliance.correction(request, self.force, dt)
                else:
                    self.compliance.reset()
            bounded = self.limits.bound(request, self.q, self.target, dt, self.arm, self.grip)
            if bounded is None:
                self.reset("tracking limit", now)
            else:
                if not self.arm:
                    bounded[3] = self.wrist_hold
                if not self.grip:
                    bounded[4] = self.gripper_hold
                if any(abs(bounded[i] - self.q[i]) > self.limits.lead[i] + 1e-6 for i in (3, 4)):
                    self.reset("position hold lost", now)
                    return [0.0] * 3, self.hold
                # Joint position outer loop. Preserve vector direction at speed saturation.
                rate = np.array(self.limits.rate[:3])
                desired = 4.0 * (np.array(bounded[:3]) - self.q[:3])
                desired /= max(1.0, np.max(np.abs(desired) / rate))
                dv = 4.0 * rate * dt
                self.velocity += np.clip(desired - self.velocity, -dv, dv)
                if not self.arm:
                    self.velocity.fill(0.0)
                # Braking envelope for the commanded velocity near range limits.
                distance = np.where(self.velocity > 0, np.subtract(self.limits.high[:3], self.q[:3]),
                                    np.subtract(self.q[:3], self.limits.low[:3]))
                allowed = np.sqrt(8.0 * rate * np.maximum(distance, 0.0))
                self.velocity = np.clip(self.velocity, -allowed, allowed)
                self.target = tuple(bounded)
                self.accepted = self.seq
                return (self.velocity / self.gain).tolist(), self.target[3:]
        if now <= self.brake_until:
            return [0.0] * 3, self.hold
        return None

    def state(self, mode, now):
        live = self.fresh(now)
        label = self.reason
        if self.q is None or now - self.q_at > SENSOR_AGE:
            label = "waiting for fresh joints"
        elif not live:
            label = "waiting for base_link force"
        return dict(type="feedback", arm=5, encoding=mode + " / " + label,
                    joint_position=self.q if live else None, unity_epoch=self.epoch,
                    unity_feedback_seq=self.sample, unity_protocol_ready=live,
                    unity_stream=self.stream, unity_ready=bool(self.stream), unity_active=self.active,
                    unity_accepted_seq=self.accepted, unity_target=self.target,
                    offset_m=self.compliance.x.tolist() if self.compliance else None)


def parameters(args):
    if args.mode == "sim":
        return SIM_LIMITS, (6.0, 6.0, 6.0)
    if args.limits is None:
        raise ValueError("Preview and hardware require --limits with measured joint limits and velocity gain")
    if args.mode == "hardware" and args.admittance:
        raise ValueError("Experimental admittance is restricted to sim and preview")
    limits = Limits.load(args.limits)
    config = json.loads(args.limits.read_text(encoding="utf-8-sig"))
    if limits.low[1] < -105 or limits.low[4] < 0 or limits.high[4] > 400:
        raise ValueError("Limits exceed the supplied eRob driver bounds")
    return limits, config["velocity_deg_s_per_unit"]


def topics(mode):
    root = "/shenhao/vr/" + mode
    feedback = VR_SIM_NAMESPACE if mode == "sim" else ""
    output = "/shenhao/preview" if mode == "preview" else feedback
    return root, feedback + "/erob_joint_state_real", output + "/target_velocity", output + "/target_position_order"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("sim", "preview", "hardware"), default="sim")
    parser.add_argument("--limits", type=Path)
    parser.add_argument("--admittance", action="store_true", help="require calibrated WrenchStamped in base_link")
    args = parser.parse_args()
    try:
        servo = JointServo(*parameters(args), admittance=args.admittance)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))

    import rospy
    from geometry_msgs.msg import WrenchStamped
    from sensor_msgs.msg import JointState
    from std_msgs.msg import String

    rospy.init_node("shenhao_vr_" + args.mode, anonymous=True)
    root, feedback, velocity, position = topics(args.mode)
    if args.mode == "hardware":
        # The original planner also writes these topics, even while idle.
        conflicts = set(dict(rospy.get_published_topics())) & {velocity, position}
        if conflicts:
            raise RuntimeError("Another driver command source is running: " + str(conflicts))
    pub_v = rospy.Publisher(velocity, JointState, queue_size=1, latch=False)
    pub_p = rospy.Publisher(position, JointState, queue_size=1, latch=False)
    pub_state = rospy.Publisher(root + "/state", String, queue_size=1, latch=False)
    lock = threading.Lock()

    def on_joints(msg):
        with lock:
            servo.feedback(msg.name, msg.position, msg.header.stamp.to_sec(), rospy.get_time(), time.monotonic())

    def on_wrench(msg):
        f = msg.wrench.force
        with lock:
            servo.wrench(msg.header.frame_id, (f.x, f.y, f.z), msg.header.stamp.to_sec(),
                         rospy.get_time(), time.monotonic())

    def on_command(msg):
        with lock:
            servo.command(msg.data, time.monotonic())

    def write(output):
        if output is None:
            return
        v, p = output
        msg = JointState(name=JOINT_NAMES[:3], velocity=v)
        msg.header.stamp = rospy.Time.now()
        pub_v.publish(msg)
        if p is not None:
            msg = JointState(name=JOINT_NAMES[3:], position=list(p))
            msg.header.stamp = rospy.Time.now()
            pub_p.publish(msg)

    def shutdown():
        with lock:
            now = time.monotonic()
            servo.reset("shutdown", now)
            write(servo.tick(now))

    rospy.on_shutdown(shutdown)
    rospy.Subscriber(feedback, JointState, on_joints, queue_size=1, tcp_nodelay=True)
    if args.admittance:
        rospy.Subscriber(root + "/wrench", WrenchStamped, on_wrench, queue_size=1, tcp_nodelay=True)
    rospy.Subscriber(root + "/command", String, on_command, queue_size=1, tcp_nodelay=True)
    rospy.loginfo("Unity %s -> %s + %s, actual from %s", root, velocity, position, feedback)
    next_state = 0.0
    try:
        while not rospy.is_shutdown():
            start = time.monotonic()
            with lock:
                now = time.monotonic()
                write(servo.tick(now))
                if now >= next_state:
                    pub_state.publish(json.dumps(servo.state(args.mode, now), allow_nan=False))
                    next_state = now + 0.02
            time.sleep(max(0.0, start + PERIOD - time.monotonic()))
    finally:
        if not rospy.is_shutdown():
            shutdown()


if __name__ == "__main__":
    main()
