"""Local hold-to-run UDP panel for the Shenhao arm sandbox."""

import argparse
import math
import socket
import struct
import time
import tkinter as tk
from tkinter import ttk

from protocol import ARM_ID, COMMAND_PORT, FEEDBACK_PACKET, FEEDBACK_PORT, pack_command


MODES = {
    "关节速度": (
        1,
        ("Joint 1 (°/s)", "Joint 2 (°/s)", "Joint 3 (°/s)", "腕部 (°/s)", "夹爪 (°/s)"),
        "每项为对应关节的速度指令。",
    ),
    "末端速度": (
        2,
        ("VX (m/s)", "VY (m/s)", "VZ (m/s)", "腕部输入 (°)", "夹爪增量 (°/包)"),
        "腕部保留原规划器的角度增量规则。夹爪增量以当前反馈角为基准。",
    ),
}


class ControlPanel:
    def __init__(self, root, endpoint, feedback_bind, feedback_port):
        self.root = root
        self.endpoint = endpoint
        self.feedback_port = feedback_port
        self._held = None
        self._pointer = None
        self._send_timer = None
        self._last_feedback = None
        self._mode = tk.StringVar(value=next(iter(MODES)))
        self._hint = tk.StringVar()
        self._action_status = tk.StringVar(value="待操作")
        self._link_status = tk.StringVar(value=f"等待 UDP {feedback_port} 反馈")
        self._values = [tk.StringVar(value="0") for _ in range(5)]
        self._angles = [tk.StringVar(value="—") for _ in range(5)]
        self._currents = [tk.StringVar(value="—") for _ in range(5)]

        self._build()
        self._sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sender.setblocking(False)
            self._receiver.bind((feedback_bind, feedback_port))
            self._receiver.setblocking(False)
        except OSError:
            self._sender.close()
            self._receiver.close()
            raise

        root.bind("<ButtonRelease-1>", self._stop, add=True)
        root.bind("<Escape>", self._stop)
        root.bind("<FocusOut>", self._focus_out, add=True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._poll_feedback()

    def _build(self):
        self.root.title("Shenhao 机械臂 · UDP 沙箱")
        self.root.minsize(540, 430)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        frame = ttk.Frame(self.root, padding=20)
        frame.grid(sticky="nsew")
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text="Shenhao 机械臂", font=("Microsoft YaHei UI", 16, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(frame, text=f"指令目标 {self.endpoint[0]}:{self.endpoint[1]}").grid(
            row=1, column=0, sticky="w", pady=(3, 16)
        )

        commands = ttk.LabelFrame(frame, text="遥操作指令", padding=12)
        commands.grid(row=2, column=0, sticky="ew")
        for column in range(5):
            commands.columnconfigure(column, weight=1, uniform="command")
        self._selector = ttk.Combobox(
            commands, values=tuple(MODES), textvariable=self._mode, state="readonly", width=14
        )
        self._selector.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        self._selector.bind("<<ComboboxSelected>>", self._change_mode)
        self._field_labels = []
        self._entries = []
        for column, value in enumerate(self._values):
            label = ttk.Label(commands)
            label.grid(row=1, column=column, sticky="w", padx=(0, 4))
            entry = ttk.Entry(commands, textvariable=value, width=8)
            entry.grid(row=2, column=column, sticky="ew", padx=(0, 4))
            self._field_labels.append(label)
            self._entries.append(entry)
        ttk.Label(commands, textvariable=self._hint, wraplength=450).grid(
            row=3, column=0, columnspan=5, sticky="w", pady=(8, 8)
        )
        button = ttk.Button(commands, text="按住发送 · 松开停止")
        button.grid(row=4, column=0, columnspan=2, sticky="ew", padx=(0, 6))
        button.bind("<ButtonPress-1>", self._start)
        button.bind("<ButtonRelease-1>", self._stop)
        button.bind("<KeyPress-space>", self._start)
        button.bind("<KeyRelease-space>", self._stop)
        ttk.Label(commands, textvariable=self._action_status, wraplength=280).grid(
            row=4, column=2, columnspan=3, sticky="w"
        )
        self._change_mode()

        readings = ttk.LabelFrame(frame, text="关节反馈", padding=12)
        readings.grid(row=3, column=0, sticky="ew", pady=(14, 0))
        for column in range(1, 6):
            readings.columnconfigure(column, weight=1, uniform="feedback")
            ttk.Label(readings, text=f"J{column}", anchor="e").grid(row=0, column=column, sticky="ew")
        for row, (title, values) in enumerate((("位置 (°)", self._angles), ("电流 (mA)", self._currents)), 1):
            ttk.Label(readings, text=title).grid(row=row, column=0, sticky="w", pady=2)
            for column, value in enumerate(values, 1):
                ttk.Label(readings, textvariable=value, anchor="e").grid(row=row, column=column, sticky="ew")
        ttk.Label(frame, textvariable=self._link_status).grid(row=4, column=0, sticky="w", pady=(8, 0))

    def _change_mode(self, _event=None):
        _, labels, hint = MODES[self._mode.get()]
        for field, label in zip(self._field_labels, labels):
            field.configure(text=label)
        for value in self._values:
            value.set("0")
        self._hint.set(hint)

    def _start(self, event):
        if self._held is not None:
            return "break"
        mode = MODES[self._mode.get()][0]
        try:
            values = tuple(float(value.get()) for value in self._values)
            if not all(math.isfinite(value) for value in values):
                raise ValueError
            self._held = pack_command(mode, values), pack_command(mode, (0.0,) * 5)
        except (ValueError, OverflowError, struct.error):
            self._action_status.set("请输入有限数字。")
            return "break"
        event.widget.focus_set()
        if event.type == tk.EventType.ButtonPress:
            event.widget.grab_set()
            self._pointer = event.widget
        self._selector.state(["disabled"])
        for entry in self._entries:
            entry.state(["disabled"])
        self._action_status.set("正以约 30 Hz 发送")
        self._send_motion()
        return "break"

    def _send_motion(self):
        self._send_timer = None
        if self._held is None:
            return
        try:
            self._sender.sendto(self._held[0], self.endpoint)
        except OSError as error:
            self._stop()
            self._action_status.set(f"发送失败 {error}")
            return
        self._send_timer = self.root.after(33, self._send_motion)

    def _stop(self, _event=None):
        if self._held is None:
            return
        _, stop_frame = self._held
        self._held = None
        if self._pointer is not None:
            self._pointer.grab_release()
            self._pointer = None
        if self._send_timer is not None:
            self.root.after_cancel(self._send_timer)
            self._send_timer = None
        self._selector.state(["!disabled"])
        for entry in self._entries:
            entry.state(["!disabled"])
        try:
            self._sender.sendto(stop_frame, self.endpoint)
            self._action_status.set("已发送全零停止指令")
        except OSError as error:
            self._action_status.set(f"停止指令发送失败 {error}")

    def _focus_out(self, _event):
        if self._held is not None:
            self.root.after_idle(self._stop_if_focus_left)

    def _stop_if_focus_left(self):
        if self.root.focus_get() is None:
            self._stop()

    def _poll_feedback(self):
        latest = None
        for _ in range(128):
            try:
                packet, source = self._receiver.recvfrom(65535)
            except BlockingIOError:
                break
            if source[0] != self.endpoint[0] or len(packet) != FEEDBACK_PACKET.size:
                continue
            frame = FEEDBACK_PACKET.unpack(packet)
            if frame[0] == ARM_ID:
                latest = frame

        now = time.monotonic()
        if latest is not None:
            self._last_feedback = now
            self._link_status.set("UDP 反馈在线")
            for variable, reading in zip(self._angles + self._currents, latest[1:11]):
                variable.set(f"{reading:.2f}" if math.isfinite(reading) else "—")
        elif self._last_feedback is not None and now - self._last_feedback > 1.0:
            self._last_feedback = None
            self._link_status.set(f"反馈超时 · UDP {self.feedback_port}")
            for variable in self._angles + self._currents:
                variable.set("—")
        self.root.after(33, self._poll_feedback)

    def close(self):
        self._stop()
        self._sender.close()
        self._receiver.close()
        self.root.destroy()


def port(value):
    try:
        integer = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a UDP port from 1 to 65535") from error
    if not 1 <= integer <= 65535:
        raise argparse.ArgumentTypeError("expected a UDP port from 1 to 65535")
    return integer


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="sandbox command host")
    parser.add_argument("--command-port", default=COMMAND_PORT, type=port)
    parser.add_argument("--feedback-port", default=FEEDBACK_PORT, type=port)
    parser.add_argument("--feedback-bind", help="local IPv4 feedback address")
    args = parser.parse_args(argv)
    try:
        host = socket.gethostbyname(args.host)
        feedback_bind = args.feedback_bind or ("127.0.0.1" if host.startswith("127.") else "0.0.0.0")
        root = tk.Tk()
        ControlPanel(root, (host, args.command_port), feedback_bind, args.feedback_port)
    except (OSError, tk.TclError) as error:
        parser.exit(1, f"Cannot start control panel: {error}\n")
    root.mainloop()


if __name__ == "__main__":
    main()
