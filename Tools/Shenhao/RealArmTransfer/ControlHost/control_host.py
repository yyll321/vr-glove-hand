"""Windows entry point for the packaged gateway and its read-only link status."""

import argparse
import ipaddress
import json
from pathlib import Path
import sys
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "robot-ip.json"


def robot_ip(override):
    saved = json.loads(CONFIG.read_text(encoding="utf-8-sig")).get("robot_ipv4", "")
    reply = override or saved or input("输入机械臂 ROS 控制电脑的固定 IPv4 地址：").strip()
    target = ipaddress.IPv4Address(reply)
    if target.is_loopback or target.is_unspecified or target.is_multicast or int(target) == 0xFFFFFFFF:
        raise ValueError("实机模式需要机械臂控制机的单播 IPv4 地址")
    return str(target)


def check():
    with urlopen("http://127.0.0.1:4173/api/unity-link", timeout=3) as response:
        state = json.load(response)
    print(f"机械臂目标 {state['robot']} · Robot UDP 14550/14551 · Unity UDP 14560/14561")
    print(f"新鲜 UDP 反馈 {'是' if state['feedback_fresh'] else '否'} · 反馈 {state['feedback_frames']} 帧")
    print(f"运动转发 {'有' if state['motion_outstanding'] else '空闲'} · 超时恢复 {'等待零指令' if state['interrupted'] else '就绪'}")
    print("检查不会向机械臂发送指令。实机还应检查 ROS 驱动的 /erob_joint_state_real。")
    return 0 if state["feedback_fresh"] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("real", "sandbox", "check"))
    parser.add_argument("--robot-ip", help="fixed IPv4 of the robot-side ROS computer")
    args = parser.parse_args()
    try:
        if args.operation == "check":
            return check()
        target = "127.0.0.1" if args.operation == "sandbox" else robot_ip(args.robot_ip)
        sys.path.insert(0, str(ROOT))
        import manipulator_ui_link

        sys.argv = ["manipulator_ui_link.py", "--robot-host", target, "--ui-root", str(ROOT / "ManipulatorUI"),
                    "--source", str(ROOT / "ArmModel")]
        manipulator_ui_link.main()
        return 0
    except (ValueError, OSError, EOFError) as error:
        print(f"无法完成操作 · {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
