"""Record labelled, unmodified HandDriver angle packets for WA100 calibration."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import time
import tkinter as tk
from tkinter import ttk

from handdriver_packet import parse_packet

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
OPPOSITION_RANGE_POSES = (
    ("open", "五指自然张开，拇指放松。手腕放稳。"),
    ("opposition", "把拇指横过掌面到你的最大幅度。四指保持自然张开。"),
    ("thumb_flex", "拇指退回掌缘，只弯拇指指节。四指保持自然张开。"),
    ("index_pinch", "做一次拇指和食指指尖轻触，其余三指放松。"),
)
ISOLATED_FLEX_POSES = (
    ("open", "完全松开。拇指退回掌缘，五指自然张开，保持到下一条提示。"),
    ("thumb_flex", "拇指根留在掌缘。只弯拇指指节，四指自然张开。"),
)
WRISTS = (
    ("level", "把手腕摆到与桌面平行。本组全部保持这个角度。"),
    ("tilted", "现在只转一次，让手腕与桌面约成 30°。本组全部保持这个角度。"),
)
PAIRED_PHASES = (
    ("open", "拇指和食指自然张开。"),
    ("approach", "让拇指和食指慢慢靠近，留约 1 cm。"),
    ("reference", "保持约 1 cm 的距离。"),
    ("finish_approach", "再慢慢靠近。"),
    ("terminal", "保持。"),
    ("release", "慢慢张开。"),
)
PAIRED_STEP_SECONDS = 7.0
PAIRED_SAMPLE_PERIOD = 1.0 / 20


def paired_segments(repeats):
    for wrist, prompt in WRISTS:
        for take in range(1, repeats + 1):
            pair = ("index_pinch", "index_hover") if take % 2 else ("index_hover", "index_pinch")
            for pose in pair:
                yield take, pose, wrist, prompt


class Capture:
    def __init__(self, root, listener, output, side, repeats, protocol):
        self.root, self.listener, self.output = root, listener, output
        self.side, self.repeats = side, repeats
        self.protocol = protocol
        focused, paired = protocol == "focused", protocol == "paired"
        self.reach_check = protocol in ("opposition_range", "isolated_flex")
        poses = {
            "focused": FOCUSED_POSES, "opposition_range": OPPOSITION_RANGE_POSES,
            "isolated_flex": ISOLATED_FLEX_POSES,
        }.get(protocol, POSES)
        self.segments = list(paired_segments(repeats)) if paired else [
            (take, pose, None, prompt) for take in range(1, repeats + 1) for pose, prompt in poses
        ]
        self.setup_seconds = 0 if self.reach_check else PAIRED_STEP_SECONDS if paired else 3.0 if focused else SETUP_SECONDS
        self.sample_seconds = 7.0 if self.reach_check else 2.5 if focused else SAMPLE_SECONDS
        self.started = time.monotonic()
        self.sources = {}
        self.selected = None
        self.index = self.sequence = self.total = 0
        self.samples = []
        self.phase = "waiting"
        self.last_status = ()
        self.phase_started = self.started
        self.paired_phase = 0
        self.next_sample = self.started
        self.frames_path = output / "capture.jsonl"

        title = {"opposition_range": "WA100 对掌满幅短测", "isolated_flex": "WA100 只弯拇指复核",
                 "paired": "WA100 拇食指配对试采"}.get(protocol, "WA100 手套动作采集")
        root.title(title)
        root.geometry("755x400" if paired or self.reach_check else "645x340")
        root.minsize(540, 305)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        style = ttk.Style(root)
        style.configure("Prompt.TLabel", font=("Microsoft YaHei UI", 17))
        style.configure("Timer.TLabel", font=("Microsoft YaHei UI", 15))
        style.configure("Info.TLabel", font=("Microsoft YaHei UI", 10))
        frame = ttk.Frame(root, padding=18)
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)
        self.connection = tk.StringVar()
        self.prompt = tk.StringVar()
        self.detail = tk.StringVar()
        self.countdown = tk.StringVar()
        ttk.Label(frame, textvariable=self.connection, style="Info.TLabel").grid(row=0, sticky="w")
        self.picker = ttk.Combobox(frame, state="readonly", width=42)
        self.picker.grid(row=1, sticky="w", pady=(4, 12))
        wrap = 680 if paired or self.reach_check else 575
        ttk.Label(frame, textvariable=self.prompt, style="Prompt.TLabel", wraplength=wrap).grid(row=2, sticky="w")
        if paired or self.reach_check:
            ttk.Label(frame, textvariable=self.countdown, style="Timer.TLabel").grid(row=3, sticky="w", pady=(10, 0))
        ttk.Label(frame, textvariable=self.detail, style="Info.TLabel", wraplength=wrap).grid(row=4, sticky="w", pady=12)
        controls = ttk.Frame(frame)
        controls.grid(row=5, sticky="w")
        self.action = ttk.Button(controls, text="开始采集", command=self.start, state="disabled")
        self.action.pack(side="left")
        self.retry = ttk.Button(controls, text="重采本段", command=self.repeat_pose, state="disabled")
        self.retry.pack(side="left", padx=8)
        self.update()

    def start(self):
        if self.phase in ("paused", "wrist"):
            self.repeat_pose()
            return
        choices = tuple(self.sources)
        choice = self.picker.current()
        if not (0 <= choice < len(choices)):
            return
        self.selected = choices[choice]
        self.picker.configure(state="disabled")
        if self.protocol == "paired":
            self.confirm_wrist()
        else:
            self.repeat_pose()

    def confirm_wrist(self):
        self.phase = "wrist"
        self.action.configure(text="手腕已摆好，开始这一组")
        self.retry.configure(state="disabled")
        self.root.bell()

    def repeat_pose(self):
        self.phase, self.phase_started = "prepare", time.monotonic()
        self.paired_phase = 0
        self.next_sample = self.phase_started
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
                take, pose, wrist, _ = self.segments[self.index]
                if wrist is not None or self.reach_check:
                    if stamp < self.next_sample:
                        continue
                    if stamp - self.next_sample >= PAIRED_SAMPLE_PERIOD:
                        self.next_sample = stamp
                    self.next_sample += PAIRED_SAMPLE_PERIOD
                self.sequence += 1
                sample = {
                    "sequence": self.sequence, "t_s": round(stamp - self.started, 6),
                    "utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                    "role": role, "side": self.side,
                    "take": take, "pose": pose,
                    "raw": values,
                }
                if wrist is not None:
                    sample.update(segment=self.index + 1, wrist=wrist, wrist_target_deg=0 if wrist == "level" else 30,
                                  phase=PAIRED_PHASES[self.paired_phase][0], packet=json.loads(datagram))
                self.samples.append(sample)

    def advance(self, now, fresh):
        if self.phase in ("prepare", "sample") and not fresh:
            self.phase = "paused"
            self.action.configure(text="继续本段", state="disabled")
            return
        if self.phase == "prepare" and now - self.phase_started >= self.setup_seconds:
            self.phase, self.phase_started = "sample", now
            self.root.bell()
        if self.phase != "sample":
            return
        paired = self.protocol == "paired"
        duration = PAIRED_STEP_SECONDS if paired else self.sample_seconds
        if now - self.phase_started >= duration:
            if paired and self.paired_phase + 1 < len(PAIRED_PHASES):
                self.paired_phase += 1
                self.phase_started = now
                self.root.bell()
                return
            terminal_samples = [sample for sample in self.samples if sample.get("phase") == "terminal"]
            if len(terminal_samples if paired else self.samples) < MIN_SAMPLES:
                self.phase = "paused"
                self.action.configure(text="继续本段", state="normal")
                return
            with self.frames_path.open("a", encoding="utf-8") as output:
                for sample in self.samples:
                    output.write(json.dumps(sample, separators=(",", ":")) + "\n")
            self.total += len(self.samples)
            self.samples.clear()
            previous_wrist = self.segments[self.index][2]
            self.index += 1
            if self.index == len(self.segments):
                self.phase = "complete"
                self.listener.close()
                self.root.bell()
                self.retry.configure(state="disabled")
            elif paired and self.segments[self.index][2] != previous_wrist:
                self.confirm_wrist()
            else:
                self.repeat_pose()

    def save_status(self, fresh):
        detail = (self.phase, self.selected, self.index, self.total, fresh, tuple(self.sources), self.paired_phase)
        if detail == self.last_status:
            return
        segment = self.segments[self.index] if self.index < len(self.segments) else None
        status = {
            "state": self.phase, "fresh": fresh, "side": self.side,
            "protocol": self.protocol,
            "role": self.selected[0] if self.selected else None,
            "sources": [{"role": role, "address": list(address),
                         "channel_count": self.sources[(role, address)][1]} for role, address in self.sources],
            "pose": segment[1] if segment else None, "wrist": segment[2] if segment else None,
            "phase": PAIRED_PHASES[self.paired_phase][0] if self.protocol == "paired" and self.phase == "sample" else None,
            "completed_segments": self.index, "segments": len(self.segments),
            "samples": self.total, "capture": str(self.frames_path),
        }
        if self.protocol == "paired":
            status.update(step_seconds=PAIRED_STEP_SECONDS, sample_hz=1 / PAIRED_SAMPLE_PERIOD)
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
        self.countdown.set("")
        if self.phase in ("waiting", "paused", "wrist"):
            self.action.configure(state="normal" if fresh else "disabled")
        if self.phase == "waiting":
            self.prompt.set("戴好手套，五指自然张开。")
            if self.protocol == "paired" or self.reach_check:
                self.detail.set("请只按大字做动作。动作到位后保持到下一条提示。每段至少 7 秒。")
            else:
                self.detail.set(f"连接 HandDriver 后点开始。共 {self.repeats} 轮，"
                                f"每段准备 {self.setup_seconds:g} 秒、保持 {self.sample_seconds:g} 秒。")
        elif self.phase == "complete":
            self.prompt.set("采集完成，可以放松。")
            self.detail.set(f"已保存 {self.total} 帧。请在对话里回复“采好了”。")
        else:
            take, pose, wrist, prompt = self.segments[self.index]
            self.prompt.set(prompt)
            if self.phase == "paused":
                self.prompt.set("本段暂停。等手套连接恢复后，点「继续本段」。")
                self.detail.set(f"已完成 {self.index}/{len(self.segments)} 段")
            elif self.phase == "wrist":
                self.detail.set("这一页由你确认后才会开始计时。采集期间只照大字做。")
            elif wrist is not None:
                touch = pose == "index_pinch"
                goal = "拇指和食指指尖刚好碰到" if touch else "拇指和食指指尖留 1–3 mm"
                if self.phase == "prepare":
                    duration = self.setup_seconds
                    self.prompt.set(f"本段做{'轻触' if touch else '悬停'}。现在先张开拇指和食指。")
                else:
                    duration = PAIRED_STEP_SECONDS
                    phase, cue = PAIRED_PHASES[self.paired_phase]
                    self.prompt.set({"finish_approach": f"继续靠近，直到{goal}。",
                                     "terminal": f"保持{goal}。"}.get(phase, cue))
                remaining = max(0.0, duration - (now - self.phase_started))
                self.countdown.set(f"{remaining:.1f} 秒")
                wrist_label = "平放 0°" if wrist == "level" else "本组固定约 30°"
                self.detail.set(f"第 {self.index + 1}/{len(self.segments)} 段   ·   手腕 {wrist_label}")
            elif self.reach_check:
                self.countdown.set(f"{max(0, self.sample_seconds - (now - self.phase_started)):.1f} 秒")
                self.detail.set(f"第 {take}/{self.repeats} 轮   ·   第 {self.index + 1}/{len(self.segments)} 段")
            else:
                preparing = self.phase == "prepare"
                duration = self.setup_seconds if preparing else self.sample_seconds
                remaining = max(0.0, duration - (now - self.phase_started))
                message = "准备动作" if preparing else "保持姿态"
                self.detail.set(f"第 {take}/{self.repeats} 轮  "
                                f"动作 {self.index + 1}/{len(self.segments)}  ·  {message}  {remaining:.1f} 秒")
        self.save_status(fresh and self.phase != "complete")
        if self.phase != "complete":
            self.root.after(10 if self.protocol == "paired" or self.reach_check else 25, self.update)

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
    protocol = parser.add_mutually_exclusive_group()
    protocol.add_argument("--focused", dest="protocol", action="store_const", const="focused",
                          help="Collect partial thumb motions and paired index poses.")
    protocol.add_argument("--paired", dest="protocol", action="store_const", const="paired",
                          help="Record full thumb–index approach, touch/hover and release.")
    protocol.add_argument("--opposition-range", dest="protocol", action="store_const", const="opposition_range",
                          help="Record the current open, maximum opposition, isolated bend and pinch.")
    protocol.add_argument("--isolated-flex", dest="protocol", action="store_const", const="isolated_flex",
                          help="Record thumb bend after a separate open hold.")
    parser.set_defaults(protocol="full")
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
            capture = Capture(root, listener, args.output, args.side, args.repeats, args.protocol)
            root.mainloop()
    except (OSError, tk.TclError) as exc:
        (args.output / "error.txt").write_text(str(exc), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
