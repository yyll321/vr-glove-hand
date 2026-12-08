"""Record labelled, unmodified HandDriver angle packets for WA100 calibration."""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import socket
import time
import tkinter as tk
from tkinter import ttk

SETUP_SECONDS = 4.0
SAMPLE_SECONDS = 3.0
MIN_SAMPLES = 12
FRESH_SECONDS = 0.5
POSES = (
    ("open", "五指放松，自然张开。"),
    ("opposition", "四指保持张开。拇指横移到掌心，指节保持伸直。"),
    ("thumb_flex", "四指保持张开。拇指根留在掌缘，只弯拇指指节。"),
    ("thumb_both", "四指保持张开。拇指横过掌面，同时弯曲拇指指节。"),
    ("four_close", "只弯曲食指至小指。拇指放松，留在掌缘。"),
    ("fist", "自然握拳，拇指随拳头合拢。"),
    ("index_hover", "拇指与食指相对，指尖留约 1 cm，另外三指自然伸展。"),
    ("index_pinch", "拇指和食指指尖轻触，另外三指自然伸展。"),
    ("middle_hover", "拇指与中指相对，指尖留约 1 cm，其他手指自然伸展。"),
    ("middle_pinch", "拇指和中指指尖轻触，其他手指自然伸展。"),
)
FOCUSED_POSES = (
    ("open", "五指重新放松，自然张开。"),
    ("opposition", "四指张开。拇指保持伸直，从掌缘横移半程，留在掌心前。"),
    ("thumb_flex", "先将拇指退回掌缘。根部留在原处，只把指节弯到半程。"),
    ("thumb_both", "拇指横移约半程，再轻弯指节。两种动作都留出余量。"),
    ("four_close", "只弯食指至小指，拇指放松留在掌缘。"),
    ("index_hover", "拇食指尖对着，留约 1 cm。其余三指伸展，手腕放稳。"),
    ("index_pinch", "顺着上一姿态轻轻靠拢，让拇食指尖刚好接触。手腕保持原位。"),
)
ANGLE_CHANNEL = re.compile(r"[rl]\d{1,3}")


def parse_packet(datagram):
    """Take each role from one packet, including fields that may be absent next time."""
    try:
        roles = json.loads(datagram)
    except (ValueError, UnicodeError):
        return
    if not isinstance(roles, dict):
        return
    for role, packet in roles.items():
        if not isinstance(packet, dict) or not isinstance(packet.get("Parameter"), list):
            continue
        values = {}
        for entry in packet["Parameter"]:
            if not isinstance(entry, dict):
                continue
            name, raw = entry.get("Name"), entry.get("Value")
            if not isinstance(name, str) or not ANGLE_CHANNEL.fullmatch(name) or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value):
                values[name] = value
        if values:
            yield role, values


class Capture:
    def __init__(self, root, listener, output, side, repeats, focused):
        self.root, self.listener, self.output = root, listener, output
        self.side, self.repeats = side, repeats
        self.poses = FOCUSED_POSES if focused else POSES
        self.setup_seconds = 3.0 if focused else SETUP_SECONDS
        self.sample_seconds = 2.5 if focused else SAMPLE_SECONDS
        self.focused = focused
        self.started = time.monotonic()
        self.sources = {}
        self.selected = None
        self.index = self.sequence = self.total = 0
        self.samples = []
        self.phase = "waiting"
        self.last_status = ()
        self.phase_started = self.started
        self.frames_path = output / "capture.jsonl"

        root.title("WA100 手套动作采集")
        root.geometry("645x340")
        root.minsize(540, 305)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        style = ttk.Style(root)
        style.configure("Prompt.TLabel", font=("Microsoft YaHei UI", 17))
        style.configure("Info.TLabel", font=("Microsoft YaHei UI", 10))
        frame = ttk.Frame(root, padding=18)
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)
        self.connection = tk.StringVar()
        self.prompt = tk.StringVar()
        self.detail = tk.StringVar()
        ttk.Label(frame, textvariable=self.connection, style="Info.TLabel").grid(row=0, sticky="w")
        self.picker = ttk.Combobox(frame, state="readonly", width=42)
        self.picker.grid(row=1, sticky="w", pady=(4, 12))
        ttk.Label(frame, textvariable=self.prompt, style="Prompt.TLabel", wraplength=575).grid(row=2, sticky="w")
        ttk.Label(frame, textvariable=self.detail, style="Info.TLabel", wraplength=575).grid(row=3, sticky="w", pady=12)
        controls = ttk.Frame(frame)
        controls.grid(row=4, sticky="w")
        self.action = ttk.Button(controls, text="开始采集", command=self.start, state="disabled")
        self.action.pack(side="left")
        self.retry = ttk.Button(controls, text="重采本段", command=self.repeat_pose, state="disabled")
        self.retry.pack(side="left", padx=8)
        self.update()

    def start(self):
        if self.phase == "paused":
            self.repeat_pose()
            return
        choices = tuple(self.sources)
        choice = self.picker.current()
        if not (0 <= choice < len(choices)):
            return
        self.selected = choices[choice]
        self.picker.configure(state="disabled")
        self.repeat_pose()

    def repeat_pose(self):
        self.phase, self.phase_started = "prepare", time.monotonic()
        self.samples.clear()
        self.root.bell()
        self.action.configure(state="disabled")
        self.retry.configure(state="normal")

    def receive(self):
        for _ in range(256):
            try:
                datagram, address = self.listener.recvfrom(65535)
            except BlockingIOError:
                return
            stamp = time.monotonic()
            for role, values in parse_packet(datagram):
                count = sum(channel.startswith(self.side) for channel in values)
                if count < 2:
                    continue
                source = (role, address)
                self.sources[source] = stamp, count
                if self.phase != "sample" or source != self.selected:
                    continue
                self.sequence += 1
                self.samples.append({
                    "sequence": self.sequence, "t_s": round(stamp - self.started, 6),
                    "utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "role": role, "side": self.side,
                    "take": 1 + self.index // len(self.poses), "pose": self.poses[self.index % len(self.poses)][0],
                    "raw": values,
                })

    def advance(self, now, fresh):
        if self.phase in ("prepare", "sample") and not fresh:
            self.phase = "paused"
            self.action.configure(text="继续本段", state="disabled")
            return
        if self.phase == "prepare" and now - self.phase_started >= self.setup_seconds:
            self.phase, self.phase_started = "sample", now
            self.root.bell()
        if self.phase == "sample" and now - self.phase_started >= self.sample_seconds:
            if len(self.samples) < MIN_SAMPLES:
                self.phase = "paused"
                self.action.configure(text="继续本段", state="normal")
                return
            with self.frames_path.open("a", encoding="utf-8") as output:
                for sample in self.samples:
                    output.write(json.dumps(sample, separators=(",", ":")) + "\n")
            self.total += len(self.samples)
            self.samples.clear()
            self.index += 1
            if self.index == len(self.poses) * self.repeats:
                self.phase = "complete"
                self.listener.close()
                self.root.bell()
                self.retry.configure(state="disabled")
            else:
                self.repeat_pose()

    def save_status(self, fresh):
        detail = (self.phase, self.selected, self.index, self.total, fresh, tuple(self.sources))
        if detail == self.last_status:
            return
        pose = self.poses[self.index % len(self.poses)][0] if self.index < len(self.poses) * self.repeats else None
        status = {
            "state": self.phase, "fresh": fresh, "side": self.side,
            "protocol": "focused" if self.focused else "full",
            "role": self.selected[0] if self.selected else None,
            "sources": [{"role": role, "address": list(address),
                         "channel_count": self.sources[(role, address)][1]} for role, address in self.sources],
            "pose": pose, "completed_segments": self.index, "segments": self.repeats * len(self.poses),
            "samples": self.total, "capture": str(self.frames_path),
        }
        (self.output / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        self.last_status = detail

    def update(self):
        self.receive()
        now = time.monotonic()
        side = "右手" if self.side == "r" else "左手"
        if self.phase == "waiting":
            existing = self.picker.current()
            self.picker["values"] = [f"角色 {role}  ·  {address[0]}:{address[1]}"
                                     for role, address in self.sources]
            if self.sources and existing < 0:
                self.picker.current(0)
            choices = tuple(self.sources)
            choice = self.picker.current()
            current = choices[choice] if 0 <= choice < len(choices) else None
        else:
            current = self.selected
        last, count = self.sources.get(current, (float("-inf"), 0))
        fresh = now - last < FRESH_SECONDS
        self.connection.set(f"{side}  ·  已收到 {count} 个通道" if fresh else f"{side}  ·  等待手套 UDP 数据")
        self.advance(now, fresh)
        if self.phase in ("waiting", "paused"):
            self.action.configure(state="normal" if fresh else "disabled")
        if self.phase == "waiting":
            self.prompt.set("戴好手套，五指自然张开。")
            self.detail.set(f"连接 HandDriver 后点开始。共 {self.repeats} 轮，"
                            f"每段准备 {self.setup_seconds:g} 秒、保持 {self.sample_seconds:g} 秒。")
        elif self.phase == "complete":
            self.prompt.set("采集完成，可以放松。")
            self.detail.set(f"已保存 {self.total} 帧。请在对话里回复“采好了”。")
        else:
            _, prompt = self.poses[self.index % len(self.poses)]
            self.prompt.set(prompt)
            if self.phase == "paused":
                self.detail.set("当前段有效帧不足。连接稳定后点继续本段。")
            else:
                preparing = self.phase == "prepare"
                duration = self.setup_seconds if preparing else self.sample_seconds
                remaining = max(0.0, duration - (now - self.phase_started))
                message = "准备动作" if preparing else "保持姿态"
                self.detail.set(f"第 {1 + self.index // len(self.poses)}/{self.repeats} 轮  "
                                f"动作 {1 + self.index % len(self.poses)}/{len(self.poses)}  "
                                f"·  {message}  {remaining:.1f} 秒")
        self.save_status(fresh and self.phase != "complete")
        if self.phase != "complete":
            self.root.after(25, self.update)

    def close(self):
        if self.phase != "complete":
            self.phase = "closed"
            self.save_status(False)
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=5555, type=int)
    parser.add_argument("--side", default="r", choices=("r", "l"))
    parser.add_argument("--repeats", default=3, type=int, choices=(2, 3))
    parser.add_argument("--focused", action="store_true", help="Collect partial thumb motions and paired index poses.")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "capture.jsonl").exists():
        parser.error("That directory already contains a capture. Choose a new --output path.")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((args.host, args.port))
            listener.setblocking(False)
            root = tk.Tk()
            capture = Capture(root, listener, args.output, args.side, args.repeats, args.focused)
            root.mainloop()
    except (OSError, tk.TclError) as exc:
        (args.output / "error.txt").write_text(str(exc), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
