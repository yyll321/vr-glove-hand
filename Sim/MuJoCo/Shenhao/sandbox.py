"""Run the Shenhao simulator against the hardware UDP or ROS 1 motion interface."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from time import monotonic, sleep

from arm_model import ArmSimulation
from planner import Planner
from protocol import UdpBridge
from tactile import DisabledTactile, TactileProvider


PLANNER_PERIOD = 0.01
WINDOWS_SOURCE = Path("D:/博科/shenhao_new_ws")


def source_workspace(path: Path) -> Path:
    """Accept either the Catkin root or the outer folder of the supplied copy."""
    urdf = Path("src/arm5_urdf/urdf/arm5_urdf.urdf")
    for candidate in (path, path / "shenhao_new_ws"):
        if (candidate / urdf).is_file():
            return candidate.resolve()
    raise ValueError(f"Cannot find {urdf} in {path}. Set --source to the Catkin workspace.")


class UdpMotion:
    def __init__(self, bridge: UdpBridge, tactile: TactileProvider):
        self.bridge = bridge
        self.tactile = tactile
        self.planner = Planner()
        self.last_plan_time = None

    def reset(self, arm: ArmSimulation) -> None:
        self.planner.clear()
        self.last_plan_time = None

    def commands(self, arm: ArmSimulation, now: float):
        for command in self.bridge.poll(now):
            self.planner.accept(command.mode, command.values)
        simulation_time = float(arm.data.time)
        previous = self.last_plan_time
        if previous is not None and simulation_time + 1e-9 < previous + PLANNER_PERIOD:
            return None, None
        self.last_plan_time = simulation_time
        dt = PLANNER_PERIOD if previous is None else simulation_time - previous
        drive = self.planner.step(dt, arm.positions())
        if drive is None:
            return None, None
        return drive.velocity_degrees, drive.position_degrees

    def publish(self, arm: ArmSimulation, now: float) -> None:
        tactile = self.tactile.sample()
        self.bridge.publish(
            arm.positions(), arm.current_feedback(), now,
            tactile_status=tactile.status, tactile_force=tactile.force,
        )

    def running(self) -> bool:
        return True

    def close(self) -> None:
        self.bridge.close()


def make_transport(args, arm):
    if args.transport in ("ros", "ros-vr"):
        from ros_driver import RosMotion

        return RosMotion(arm, vr_sim=args.transport == "ros-vr")
    return UdpMotion(
        UdpBridge(
            bind_host=args.bind,
            command_port=args.command_port,
            feedback_port=args.feedback_port,
            feedback_mode=args.feedback_mode,
            feedback_host=args.feedback_host,
            broadcast_address=args.broadcast_address,
            discovery_enabled=not args.no_discovery,
            discovery_port=args.discovery_port,
        ),
        DisabledTactile(),
    )


def run(arm: ArmSimulation, transport, *, headless: bool, duration: float | None) -> None:
    reset = Event()

    def on_key(key: int) -> None:
        if key in (ord("R"), ord("r")):
            reset.set()

    display = nullcontext(None)
    if not headless:
        from mujoco import viewer

        display = viewer.launch_passive(
            arm.model, arm.data, key_callback=on_key,
            show_left_ui=False, show_right_ui=False,
        )

    with display as window:
        if window is not None:
            with window.lock():
                window.cam.lookat[:] = (0.16, 0.0, 0.30)
                window.cam.distance = 1.6
                window.cam.azimuth = 130
                window.cam.elevation = -20
        start = monotonic()
        next_step = start
        next_draw = start
        dt = float(arm.model.opt.timestep)
        while transport.running() and (window is None or window.is_running()):
            now = monotonic()
            if duration is not None and now - start >= duration:
                break
            if now < next_step:
                sleep(next_step - now)
                continue
            if reset.is_set():
                arm.reset()
                transport.reset(arm)
                reset.clear()
            velocity, position = transport.commands(arm, now)
            arm.step(velocity, position)
            transport.publish(arm, now)
            if window is not None and now >= next_draw:
                window.sync()
                next_draw = now + 1.0 / 60.0
            # Catch up normal scheduler jitter without running a large burst after a pause.
            next_step = max(next_step + dt, now - 4 * dt)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=WINDOWS_SOURCE, help="original Catkin workspace")
    parser.add_argument("--transport", choices=("udp", "ros", "ros-vr"), default="udp",
                        help="ros-vr uses /shenhao_sim and starts at a bent elbow")
    parser.add_argument("--headless", action="store_true", help="run without the MuJoCo viewer")
    parser.add_argument("--seconds", type=float, help="exit after this many real-time seconds")
    parser.add_argument("--bind", default="127.0.0.1", help="UDP command bind address")
    parser.add_argument("--command-port", type=int, default=14550)
    parser.add_argument("--feedback-port", type=int, default=14551)
    parser.add_argument("--feedback-mode", choices=("auto", "broadcast", "fixed"), default="auto")
    parser.add_argument("--feedback-host", help="UDP destination in fixed mode")
    parser.add_argument("--broadcast-address", help="UDP discovery and fallback destination")
    parser.add_argument("--discovery-port", type=int, default=14552)
    parser.add_argument("--no-discovery", action="store_true")
    args = parser.parse_args()
    if args.seconds is not None and not args.seconds > 0:
        parser.error("--seconds must be positive")
    try:
        source = source_workspace(args.source)
        arm = ArmSimulation(source)
        transport = make_transport(args, arm)
    except (ImportError, OSError, ValueError) as error:
        parser.exit(2, f"Shenhao sandbox: {error}\n")

    if args.transport == "udp":
        connection = f"{args.bind}:{args.command_port}, feedback port {args.feedback_port}"
    elif args.transport == "ros-vr":
        connection = "ROS 1 /shenhao_sim motion topics"
    else:
        connection = "ROS 1 eRob motion topics"
    print(f"Shenhao sandbox ready ({connection}). Tactile disabled.", flush=True)
    try:
        run(arm, transport, headless=args.headless, duration=args.seconds)
    except KeyboardInterrupt:
        pass
    finally:
        transport.close()


if __name__ == "__main__":
    main()
