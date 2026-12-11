"""Configure the PICO APK and run the laptop side of the Shenhao integration."""

import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "pico-link.json"
ADB = ROOT / "ADB" / "adb.exe"
APK = ROOT.parent / "Shenhao-WaterArm-PICO.apk"
PACKAGE = "com.boke.shenhao.waterarm"
ACTIVITY = PACKAGE + "/com.unity3d.player.UnityPlayerActivity"


def ipv4(value):
    address = ipaddress.IPv4Address(value.strip())
    if address.is_loopback or address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF:
        raise ValueError("请填写局域网的单播 IPv4 地址，例如在 ipconfig 或头显 Wi-Fi 详情中找到的地址。")
    return str(address)


def ask_ip(label, default=""):
    answer = input(label + (f" [{default}]" if default else "") + "：").strip()
    return ipv4(answer or default)


def route_ipv4(headset):
    try:
        peer = ipv4(headset)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # UDP connect only selects a route and local address here.
            probe.connect((peer, 14561))
            return probe.getsockname()[0]
    except (ValueError, OSError):
        return ""


def host_settings(settings, suggested=""):
    value = ask_ip("笔记本连接 PICO 的网卡 IPv4", suggested or settings.get("laptop_ipv4", ""))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check:
        check.bind((value, 0))
    settings["laptop_ipv4"] = value
    return value


def save(settings):
    temporary = CONFIG.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    temporary.replace(CONFIG)


def adb(serial, *args):
    return subprocess.run([str(ADB), "-s", serial, *args], stdin=subprocess.DEVNULL, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout.strip()


def device_serial():
    result = subprocess.run([str(ADB), "devices"], stdin=subprocess.DEVNULL, check=True, capture_output=True, text=True,
                            encoding="utf-8", errors="replace").stdout
    rows = [line.split() for line in result.splitlines()[1:] if line.strip()]
    online = [row[0] for row in rows if len(row) >= 2 and row[1] == "device"]
    if not online:
        raise ValueError("ADB 没有已授权设备。用数据线连接 PICO，并在头显中确认 USB 调试授权。")
    if len(online) == 1:
        return online[0]
    for index, serial in enumerate(online, 1):
        print(f"{index}. {serial}")
    selection = int(input("输入 PICO 对应的设备序号："))
    if not 1 <= selection <= len(online):
        raise ValueError("设备序号超出范围")
    return online[selection - 1]


def glove_setting(previous="off"):
    choice = input(f"J5 张开角,闭合角（沙箱可用 0,400；off 停用 J5；回车保留 {previous}）：").strip() or previous
    if choice.lower() == "off":
        return "off"
    try:
        opened, closed = [float(item) for item in choice.split(",")]
    except ValueError as error:
        raise ValueError("请用英文逗号分隔两个角度，或输入 off") from error
    if not all(math.isfinite(angle) and 0 <= angle <= 400 for angle in (opened, closed)) or abs(opened - closed) <= 2:
        raise ValueError("J5 的两个标定角需在 0–400° 内，且相距超过 2°。")
    return f"{opened:g},{closed:g}"


def install(settings, configure_only):
    serial = device_serial()
    print(adb(serial, "shell", "getprop", "ro.product.model"))
    try:
        addresses = adb(serial, "shell", "ip", "-o", "-4", "addr", "show", "dev", "wlan0")
        match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+/\d+)", addresses)
    except subprocess.CalledProcessError:
        match = None
    wifi = ipaddress.IPv4Interface(match[1]) if match else None
    headset_hint = str(wifi.ip) if wifi else settings.get("pico_ipv4", "")
    suggested = route_ipv4(headset_hint)
    if wifi and suggested and ipaddress.IPv4Address(suggested) not in wifi.network:
        print(f"当前电脑去往 PICO 的网卡是 {suggested}，头显 Wi-Fi 是 {wifi}。同一路由器联调时，请先核对 Wi-Fi 再填写地址。")
    laptop = host_settings(settings, suggested)
    headset = ask_ip("PICO Wi-Fi IPv4", headset_hint)
    if headset == laptop:
        raise ValueError("笔记本和头显应填写不同设备的地址")
    preferred = route_ipv4(headset)
    if preferred and laptop != preferred:
        print(f"当前去往 PICO 的系统路由使用 {preferred}，本次填写的是 {laptop}。请确认这个地址与头显互通。")
    gripper = glove_setting(settings.get("gripper", "off"))
    if not configure_only:
        print(adb(serial, "install", "-r", str(APK)))
    result = adb(serial, "shell", "am", "start", "-S", "-W", "-n", ACTIVITY, "--es", "shenhao_gateway", laptop,
                 "--es", "shenhao_gripper", gripper)
    if "Error:" in result or "Exception" in result or "Status: timeout" in result:
        raise RuntimeError(result)
    settings.update(pico_ipv4=headset, gripper=gripper)
    save(settings)
    print(f"头显已启动，保存的网关地址是 {laptop}:14560。头显地址是 {headset}。")
    print("戴上头显确认 Shenhao 控制菜单显示正确地址。之后控制走 Wi-Fi，可以拔掉 USB。")


def start_gateway(mode, settings):
    bundled_ui = ROOT / "ManipulatorUI"
    ui_root = Path(os.environ.get("SHENHAO_UI_ROOT") or bundled_ui)
    if not all((ui_root / name).is_file() for name in ("ui_server.py", "udp_gateway.py", "index.html")):
        raise ValueError(f"找不到完整的显控目录 · {ui_root}")
    saved_laptop = settings.get("laptop_ipv4")
    saved_headset = settings.get("pico_ipv4")
    laptop = host_settings(settings)
    headset = ask_ip("PICO Wi-Fi IPv4", settings.get("pico_ipv4", ""))
    if headset == laptop:
        raise ValueError("笔记本和头显应填写不同设备的地址")
    preferred = route_ipv4(headset)
    if preferred and preferred != laptop:
        print(f"当前去往 PICO 的系统路由使用 {preferred}，网关将监听 {laptop}。请核对连接头显的网卡。")
    if (laptop, headset) != (saved_laptop, saved_headset):
        print("本次地址与电脑上保存的配置不同。头显地址需通过 USB 运行 Configure-PICO.cmd 同步。")
    robot = "127.0.0.1"
    if mode == "real":
        robot = ask_ip("机械臂 ROS 控制机的 IPv4", settings.get("robot_ipv4", ""))
        if robot in (laptop, headset):
            raise ValueError("实机从端地址应属于机械臂控制机")
        settings["robot_ipv4"] = robot
    settings["pico_ipv4"] = headset
    save(settings)

    import manipulator_ui_link

    simulated_arm = None
    try:
        if mode == "sandbox":
            simulated_arm = subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(ROOT / "sandbox.py"),
                "--source", str(ROOT / "ArmModel"), "--feedback-mode", "fixed", "--feedback-host", "127.0.0.1",
                "--no-discovery"], cwd=ROOT, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        print("打开 http://127.0.0.1:4173/ 查看关节状态，保持此窗口运行。Ctrl+C 退出。", flush=True)
        print(f"使用显控目录 {ui_root}", flush=True)
        sys.argv = ["manipulator_ui_link.py", "--robot-host", robot, "--unity-bind", laptop, "--unity-host", headset,
                    "--ui-root", str(ui_root), "--source", str(ROOT / "ArmModel")]
        if ui_root != bundled_ui:
            sys.argv.extend(("--three-module", str(bundled_ui / "vendor/three.module.js")))
        manipulator_ui_link.main()
    finally:
        if simulated_arm is not None and simulated_arm.poll() is None:
            simulated_arm.terminate()
            simulated_arm.wait(timeout=8)


def check():
    with urlopen("http://127.0.0.1:4173/api/unity-link", timeout=3) as response:
        state = json.load(response)
    print(f"PICO 命令目的地 {state['unity_command']} | 反馈发往 {state['unity_feedback']}")
    print(f"机械臂目标 {state['robot']} | 有效反馈 {state['feedback_fresh']} | 反馈 {state['feedback_frames']} 帧 | 收到 PICO 命令 {state['command_frames']} 帧")
    if state["feedback_fresh"] and state["command_frames"] == 0:
        print("机械臂 → 笔记本已通。等待头显回零速确认。请核对同一 Wi-Fi 的实际 IPv4，并用 Configure-PICO.cmd 同步头显存的网关地址。")
    return 0 if state["feedback_fresh"] else 2


def diagnose():
    try:
        check()
    except OSError as error:
        print(f"笔记本网关诊断未响应：{error}")
    serial = device_serial()
    found = adb(serial, "shell", "dumpsys", "package", PACKAGE)
    version = re.search(r"\bversionName=([^\s]+)", found)
    if not version:
        print(f"PICO 未安装 {PACKAGE}。请运行本目录的 Install-PICO.cmd。")
        return 2
    manifest = ROOT.parent / "版本清单.json"
    expected = json.loads(manifest.read_text(encoding="utf-8-sig")).get("apk_version") if manifest.is_file() else None
    print(f"已安装 {PACKAGE} | {version.group(1)}" + (f"（本目录版本 {expected}）" if expected else ""))
    active = adb(serial, "shell", "dumpsys", "activity", "activities")
    foreground = [line for line in active.splitlines() if "mResumedActivity" in line or "topResumedActivity" in line]
    if foreground:
        print("前台为 Shenhao Water Arm" if any(PACKAGE in line for line in foreground) else "当前前台是其他应用。请在头显打开 Shenhao Water Arm。")
    log = adb(serial, "logcat", "-d", "-s", "Unity")
    rows = [row for row in log.splitlines() if "Shenhao PICO" in row]
    if rows:
        print("\n".join(rows[-12:]))
    else:
        print("没有捕获到新版的菜单和网络日志。启动 Shenhao Water Arm 后再检查。")
    return 0 if expected is None or version.group(1) == expected else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("install", "configure", "sandbox", "real", "check", "diagnose"))
    operation = parser.parse_args().operation
    try:
        settings = json.loads(CONFIG.read_text(encoding="utf-8-sig")) if CONFIG.is_file() else {}
        if operation == "check":
            return check()
        if operation == "diagnose":
            return diagnose()
        if operation in ("install", "configure"):
            install(settings, configure_only=operation == "configure")
        else:
            start_gateway(operation, settings)
        return 0
    except (ValueError, OSError, EOFError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"启动失败 · {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
