"""Run the original ManipulatorUI as a monitor with one Unity command source.

The original gateway owns the robot-facing UDP path and WebSocket state stream.
Unity uses a separate port pair, on loopback or with one configured PICO peer.
"""

import argparse
import importlib
import ipaddress
import json
import math
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time
from urllib.parse import unquote, urlsplit

from protocol import decode_command, pack_command, pack_feedback


LOCAL = "127.0.0.1"
UI_PROJECT = Path("D:/博科/ManipulatorUI_1209dev")
DEFAULT_UI = UI_PROJECT if (UI_PROJECT / "index.html").is_file() else UI_PROJECT / "ManipulatorUI_1209dev"
DEFAULT_WORKSPACE = Path("D:/博科/shenhao_new_ws")
ARM_ASSET_URL = "/shenhao-arm5/"
STOP_PACKET = pack_command(1, (0.0,) * 5)
THREE_CDN = "https://cdn.jsdelivr.net/npm/three@0.163.0/build/three.module.js"
MAX_COMMAND_GAP = 0.28
MAX_FEEDBACK_AGE = 0.45


def arm_package(path):
    for root in (path, path / "shenhao_new_ws"):
        package = root / "src" / "arm5_urdf"
        if (package / "urdf" / "arm5_urdf.urdf").is_file():
            return package.resolve()
    raise ValueError(f"找不到 arm5_urdf/urdf/arm5_urdf.urdf · {path}")


def read_frame(data):
    command = decode_command(data)
    if command is None or command.mode not in (1, 2) or not all(map(math.isfinite, command.values)):
        return None
    values = command.values
    frame = {"type": "control", "robotType": "5", "source": "unity"}
    if command.mode == 1:
        frame.update(mode="joint", velocities=values)
    else:
        frame.update(mode="cartesian", velocity=dict(zip(("x", "y", "z", "roll", "gripper"), values)))
    return frame, any(values)


class UnityLink:
    def __init__(self, gateway, command_port, feedback_port, bind_host=LOCAL, unity_host=LOCAL):
        self.gateway = gateway
        self.bind_host = bind_host
        self.command_port = command_port
        self.feedback_target = (unity_host, feedback_port)
        self.lock = threading.Lock()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            self.socket.bind((bind_host, command_port))
            self.socket.settimeout(0.05)
        except OSError:
            self.socket.close()
            raise
        self.running = threading.Event()
        self.running.set()
        self.last_feedback = 0.0
        self.last_command = 0.0
        self.last_report = 0.0
        self.motion_outstanding = False
        self.interrupted = False
        self.command_count = 0
        self.feedback_count = 0
        self.publish_web = gateway.broadcast_state

    def on_state(self, state):
        if state.get("type") != "feedback":
            self.publish_web(state)
            return
        position = state.get("joint_position", ())
        current = state.get("joint_current", ())
        if state.get("arm") != 5 or len(position) != 5 or len(current) != 5:
            return
        try:
            status = int(state.get("gripper_status", 0))
            force = float(state.get("gripper_force", 0))
            if not all(math.isfinite(value) for value in (*position, *current, force)):
                return
            packet = pack_feedback(position, current, gripper_status=status, gripper_force=force)
        except (TypeError, ValueError, OverflowError, struct.error):
            return
        with self.lock:
            self.last_feedback = time.monotonic()
            self.feedback_count += 1
        try:
            self.socket.sendto(packet, self.feedback_target)
        except OSError:
            pass
        self.publish_web(state)

    def command(self, data):
        decoded = read_frame(data)
        if decoded is None:
            return
        frame, moving = decoded
        now = time.monotonic()
        report = False
        with self.lock:
            if moving and (self.interrupted or now - self.last_feedback > MAX_FEEDBACK_AGE):
                return
            if not self.send(data):
                return
            self.last_command = now
            self.motion_outstanding = moving
            if not moving:
                self.interrupted = False
            self.command_count += 1
            if now - self.last_report >= 0.10 or not moving:
                self.last_report = now
                report = True
        if report:
            # This is the gateway's existing event for commands generated outside the browser.
            self.publish_web({"type": "sigma7_command", "source": "unity", "frame": frame,
                              "bytes": len(data), "udpTarget": self.gateway.UDP_SENDER.describe_target()})

    def send(self, packet):
        try:
            # Keep the established Unity/sandbox wire format independent of the display release.
            return self.gateway.UDP_SENDER.send(packet) == len(packet)
        except OSError as error:
            self.gateway.log(f"Unity command UDP failed: {error}")
            return False

    def check_stop(self):
        with self.lock:
            if not self.motion_outstanding:
                return
            now = time.monotonic()
            if now - self.last_command <= MAX_COMMAND_GAP and now - self.last_feedback <= MAX_FEEDBACK_AGE:
                return
            self.interrupted = True
            if self.send(STOP_PACKET):
                self.motion_outstanding = False
                self.gateway.log("Unity command or robot feedback timed out; zero command sent")

    def serve(self):
        while self.running.is_set():
            try:
                packet, source = self.socket.recvfrom(256)
            except TimeoutError:
                pass
            except OSError as error:
                if not self.running.is_set():
                    return
                # Windows reports oversized datagrams and ICMP port-unreachable replies here.
                if getattr(error, "winerror", None) not in (10040, 10054):
                    raise
            else:
                if source[0] == self.feedback_target[0]:
                    self.command(packet)
            self.check_stop()

    def status(self):
        with self.lock:
            return {"mode": "unity", "command_frames": self.command_count, "feedback_frames": self.feedback_count,
                    "feedback_fresh": time.monotonic() - self.last_feedback <= MAX_FEEDBACK_AGE,
                    "motion_outstanding": self.motion_outstanding, "interrupted": self.interrupted,
                    "robot": self.gateway.UDP_SENDER.describe_target(),
                    "unity_command": f"{self.bind_host}:{self.command_port}",
                    "unity_feedback": f"{self.feedback_target[0]}:{self.feedback_target[1]}"}

    def close(self):
        self.running.clear()
        with self.lock:
            if self.motion_outstanding:
                self.send(STOP_PACKET)
            self.motion_outstanding = False
            self.socket.close()


def serve_ui(ui, package, gateway_port, link, three_module=None, *, operator=None):
    config = json.loads((ui.BASE_DIR / "config/control-config.json").read_text(encoding="utf-8-sig"))
    config["robotType"] = "5"
    config["baseOrientation"] = "base-z-to-z-pos"
    config["network"]["udp"].update(wsHost=LOCAL, wsPort=gateway_port)
    for role in ("state", "command"):
        config["network"][role].update(ip=LOCAL, port=gateway_port)
    config["robots"]["5"].update(
        urdf=f"{ARM_ASSET_URL}urdf/arm5_urdf.urdf", assetRoot=ARM_ASSET_URL.rstrip("/"),
        packageName="arm5_urdf", jointSigns=[1] * 5, jointOffsets=[0] * 5)
    page = (ui.BASE_DIR / "index.html").read_text(encoding="utf-8-sig")
    if operator is None:
        operator = "Unity Game" if ipaddress.IPv4Address(link.bind_host).is_loopback else "PICO 头显"
    bootstrap = Path(__file__).with_name("shenhao_monitor.js").read_bytes()
    renderer = None
    if three_module is not None:
        renderer = (ui.BASE_DIR / "src/renderer.js").read_text(encoding="utf-8-sig").replace(
            THREE_CDN, "/vendor/three.module.js")
    main = (ui.BASE_DIR / "src/main.js").read_text(encoding="utf-8-sig")
    main = main.replace("\ninit();\n", "\nexport const shenhaoReady = init();\n", 1).replace(
        '`状态: ${stateStatus} | 控制: ${commandStatus}`', f'`状态: ${{stateStatus}} · 运动由 {operator} 操作`', 1)
    page = page.replace('<p id="runtimeStatus">未连接</p>',
                        f'<p id="runtimeStatus" hidden>未连接</p><p>{operator} 控制 · 网页监视</p>', 1)
    page = page.replace('<select id="robotType">', '<select id="robotType" disabled>', 1)
    page = page.replace('id="toggleSimulation" type="button"', 'id="toggleSimulation" type="button" disabled', 1)
    page = page.replace('id="connectCommand" type="button">连接控制',
                        'id="connectCommand" type="button" disabled hidden style="display:none">Unity 控制', 1)
    page = page.replace('class="emergency-stop" type="button">急停',
                        'class="emergency-stop" type="button" disabled hidden style="display:none">Unity 停止', 1)
    page = page.replace('<p id="controlStatus">控制通道未连接</p>',
                        '<p id="controlStatus">正在连接关节反馈…</p>'
                        '<p><a href="/api/unity-link" target="_blank" rel="noopener">查看网关诊断</a></p>', 1)
    page = page.replace('id="connectState" type="button"', 'id="connectState" type="button" disabled', 1)
    page = page.replace("</head>",
                        "<style>#sendAbsTarget,#startTrajectory,#stopTrajectory,#startTrajectoryRecord,"
                        "#stopTrajectoryRecord,#saveTrajectoryRecord{display:none!important}</style></head>", 1)
    page = page.replace('<script type="module" src="./src/main.js"></script>',
                        f'<script defer src="/shenhao-monitor.js" data-port="{gateway_port}" data-operator="{operator}"></script>', 1)

    class Monitor(ui.Handler):
        # Honor browser module MIME requirements even if Windows associates .js with plain text.
        extensions_map = {**ui.Handler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript"}

        def bytes_response(self, body, content_type):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                self.bytes_response(page.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/shenhao-monitor.js":
                self.bytes_response(bootstrap, "text/javascript; charset=utf-8")
            elif path == "/src/main.js":
                self.bytes_response(main.encode("utf-8"), "text/javascript; charset=utf-8")
            elif path == "/src/renderer.js" and renderer is not None:
                self.bytes_response(renderer.encode("utf-8"), "text/javascript; charset=utf-8")
            elif path == "/vendor/three.module.js" and three_module is not None:
                self.bytes_response(three_module.read_bytes(), "text/javascript; charset=utf-8")
            elif path == "/config/control-config.json":
                self.write_json(config)
            elif path == "/api/unity-link":
                self.write_json(link.status())
            elif path.startswith(ARM_ASSET_URL):
                relative = unquote(path.removeprefix(ARM_ASSET_URL))
                asset = (package / relative).resolve()
                if asset.is_relative_to(package) and asset.is_file() and asset.suffix.lower() in (".urdf", ".stl"):
                    content = "application/xml" if asset.suffix.lower() == ".urdf" else "model/stl"
                    self.bytes_response(asset.read_bytes(), content)
                else:
                    self.send_error(404)
            else:
                super().do_GET()

        def do_POST(self):
            self.write_json({"ok": False, "error": "Unity 联调为显控监视模式，轨迹写入请使用原显控启动方式"}, 405)

    return ui.ThreadingHTTPServer((LOCAL, ui.PORT), Monitor)


def coerce_port(value):
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口需在 1–65535")
    return port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-root", type=Path, default=DEFAULT_UI)
    parser.add_argument("--three-module", type=Path, help="Use the packaged Three.js module for offline browser rendering")
    parser.add_argument("--source", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--robot-host", type=ipaddress.IPv4Address, default=ipaddress.IPv4Address(LOCAL))
    parser.add_argument("--robot-command-port", type=coerce_port, default=14550)
    parser.add_argument("--robot-feedback-port", type=coerce_port, default=14551)
    parser.add_argument("--unity-bind", type=ipaddress.IPv4Address, default=ipaddress.IPv4Address(LOCAL),
                        help="Laptop IPv4 listening for Unity commands; loopback for PC Editor")
    parser.add_argument("--unity-host", type=ipaddress.IPv4Address, default=ipaddress.IPv4Address(LOCAL),
                        help="Fixed IPv4 of the Unity computer or PICO headset")
    parser.add_argument("--unity-command-port", type=coerce_port, default=14560)
    parser.add_argument("--unity-feedback-port", type=coerce_port, default=14561)
    parser.add_argument("--http-port", type=coerce_port, default=4173)
    parser.add_argument("--ws-port", type=coerce_port, default=9000)
    args = parser.parse_args()
    if not all((args.ui_root / name).is_file() for name in ("ui_server.py", "udp_gateway.py", "index.html")):
        parser.error(f"指定包含 ui_server.py、udp_gateway.py、index.html 的显控目录 · {args.ui_root}")
    if args.three_module is not None and not args.three_module.is_file():
        parser.error(f"找不到用于离线显示的 Three.js 模块 · {args.three_module}")
    if len({args.robot_command_port, args.robot_feedback_port, args.unity_command_port, args.unity_feedback_port}) != 4:
        parser.error("机械臂和 Unity 的四个 UDP 端口需各自独立")
    if args.http_port == args.ws_port:
        parser.error("HTTP 和 WebSocket 端口需不同")
    if args.robot_host.is_unspecified or args.robot_host.is_multicast or int(args.robot_host) == 0xFFFFFFFF:
        parser.error("机械臂地址需为固定 IPv4 单播地址")
    if any(address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF
           for address in (args.unity_bind, args.unity_host)):
        parser.error("Unity 端与网关监听地址需为固定 IPv4 单播地址")
    if args.unity_bind.is_loopback != args.unity_host.is_loopback:
        parser.error("头显跨机连接时，--unity-bind 需填写网关所在电脑的局域网 IPv4")
    try:
        package = arm_package(args.source)
    except ValueError as error:
        parser.error(str(error))

    os.environ.update(
        UI_SERVER_HOST=LOCAL, UI_SERVER_PORT=str(args.http_port), UDP_GATEWAY_HOST=LOCAL,
        UDP_WS_PORT=str(args.ws_port), ROBOT_COMMAND_HOST=str(args.robot_host),
        ROBOT_COMMAND_PORT=str(args.robot_command_port),
        ROBOT_FEEDBACK_BIND_HOST=LOCAL if args.robot_host.is_loopback else "0.0.0.0",
        ROBOT_FEEDBACK_PORT=str(args.robot_feedback_port), STATE_PUSH_HZ="0",
        HAPTIC_ENABLED="false", SIGMA7_ENABLED="false", OMNI_FORCE_ENABLED="false",
    )
    sys.path.insert(0, str(args.ui_root.resolve()))
    gateway = importlib.import_module("udp_gateway")
    ui = importlib.import_module("ui_server")
    gateway.feedback_source_allowed = lambda source_ip: source_ip == str(args.robot_host)
    link = UnityLink(gateway, args.unity_command_port, args.unity_feedback_port, str(args.unity_bind), str(args.unity_host))
    gateway.broadcast_state = link.on_state

    class MonitorWebSocket(gateway.GatewayWsHandler):
        def handle_command_text(self, _text):
            self.send_json({"ok": False, "error": "Unity 已接管控制，网页用于监视；请在 Unity 停用控制"})

    try:
        with serve_ui(ui, package, args.ws_port, link, args.three_module) as server:
            for label, target, parameters in (
                ("robot-feedback", gateway.feedback_loop, ()),
                ("display-websocket", gateway.serve_ws, (args.ws_port, MonitorWebSocket)),
                ("display-write-watchdog", gateway.ws_write_watchdog, ()),
                ("unity-input", link.serve, ()),
            ):
                threading.Thread(name=label, target=target, args=parameters, daemon=True).start()
            print(f"显控监视 http://{LOCAL}:{args.http_port}/ · WS {args.ws_port}/state", flush=True)
            print(f"Unity {args.unity_host} → 网关 {args.unity_bind}:{args.unity_command_port} → 机械臂 {args.robot_host}:{args.robot_command_port}", flush=True)
            print(f"机械臂 UDP {args.robot_feedback_port} → Unity {args.unity_host}:{args.unity_feedback_port} + 显控 /state", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        link.close()


if __name__ == "__main__":
    main()
