"""ROS 1 motion-topic replacement for the default five-axis eRob configuration."""

from __future__ import annotations

from math import isfinite
import re
from threading import Lock
from time import monotonic


JOINT_NAMES = [f"Joint{index}" for index in range(1, 6)]
VR_SIM_NAMESPACE = "/shenhao_sim"
VR_SIM_START = (12., -25., 38., 17., 60.)
FIRST_NUMBER = re.compile(r"[0-9]+")


def joint_entries(names, values):
    if not names:
        names = JOINT_NAMES
    for index, (name, value) in enumerate(zip(names, values), start=1):
        number = FIRST_NUMBER.search(name)
        node_id = int(number[0]) if number else index
        if 1 <= node_id <= len(JOINT_NAMES) and isfinite(value):
            yield node_id, value


class RosMotion:
    """Use the original planner and remote_communicator with a virtual eRob plant."""

    def __init__(self, arm, vr_sim=False):
        try:
            import rospy
            from sensor_msgs.msg import JointState
            from std_msgs.msg import String
        except ImportError as error:
            raise ImportError("ROS mode requires a sourced ROS 1 Python environment.") from error

        self.ros = rospy
        self.vr_sim = vr_sim
        self.JointState = JointState
        self.lock = Lock()
        self.reset(arm)
        prefix = VR_SIM_NAMESPACE + "/" if vr_sim else ""
        rospy.init_node("shenhao_virtual_erob" if vr_sim else "simple_erob_control", disable_signals=True)
        self.joint_state = rospy.Publisher(prefix + "erob_joint_state_real", JointState, queue_size=1)
        self.status = rospy.Publisher(prefix + "erob_status", String, queue_size=1)
        self.subscribers = [
            rospy.Subscriber(prefix + "target_velocity", JointState, self.on_velocity, queue_size=1),
            rospy.Subscriber(prefix + "target_position_order", JointState, self.on_position, queue_size=1),
        ]

    def on_velocity(self, message):
        with self.lock:
            for node_id, value in joint_entries(message.name, message.velocity):
                if node_id <= 3:
                    self.velocity[node_id - 1] = value
                    self.velocity_at[node_id - 1] = monotonic()

    def on_position(self, message):
        with self.lock:
            for node_id, value in joint_entries(message.name, message.position):
                if node_id >= 4:
                    self.position[node_id - 4] = value

    def reset(self, arm):
        with self.lock:
            if self.vr_sim:
                arm.reset(VR_SIM_START)
            self.velocity = [0.0, 0.0, 0.0]
            self.velocity_at = [0.0] * 3
            self.position = list(arm.positions()[3:])
            self.next_feedback = 0.0

    def commands(self, arm, now):
        with self.lock:
            # Don't let a dead ROS publisher leave the simulated arm spinning.
            return tuple(v if now - stamp <= 0.2 else 0.0
                         for v, stamp in zip(self.velocity, self.velocity_at)), tuple(self.position)

    def publish(self, arm, now):
        if now + 1e-9 < self.next_feedback:
            return
        if self.next_feedback < now - 0.01:
            self.next_feedback = now
        self.next_feedback += 0.01
        message = self.JointState()
        message.header.stamp = self.ros.Time.now()
        message.header.frame_id = "Joint State Real Value Feedback"
        message.name = JOINT_NAMES
        message.position = list(arm.positions())
        message.velocity = list(arm.velocities())
        # The source publishes the raw milliamp-scale current in JointState.effort.
        message.effort = list(arm.current_feedback())
        self.joint_state.publish(message)
        self.status.publish("操作已启用")

    def running(self):
        return not self.ros.is_shutdown()

    def close(self):
        self.ros.signal_shutdown("Shenhao sandbox stopped")
