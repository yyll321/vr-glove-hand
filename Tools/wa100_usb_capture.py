"""Time-aligned USB + HandDriver A/B/C recordings, or angles-only challenge D."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import socket
import threading
import time
import tkinter as tk

from handdriver_packet import parse_packet

OUT = Path(__file__).resolve().parents[1] / "Logs/MuJoCo/GloveVision"
KEYS = [f"r{i}" for i in range(24)]
CUES = dict(
    open="自然张开，掌心斜向镜头",
    oppose="四指伸直，拇指向掌心对掌",
    bend="四指伸直，只弯拇指指节，根部靠掌边",
    both="四指伸直，拇指对掌并弯曲",
    hover="拇食指尖相对，留约 1 厘米",
    touch="拇食指尖轻触，别用力",
    index="只弯食指，其他手指尽量伸直",
    middle="只弯中指，其他手指尽量伸直",
    ring="只弯无名指，不要勉强",
    little="只弯小指，其他手指尽量伸直",
    fist="自然握拳，拇指在外",
    cap="左手固定瓶身，右手松开、抓盖、拧动",
    passpen="右手五指慢慢传笔，从拇食指到小指再返回",
    ready="放松张手，准备开始")
PLANS = dict(
    A="open oppose bend both hover touch index middle ring little fist open hover touch".split(),
    B="open middle oppose index both little hover touch open ring bend fist touch hover".split(),
    C="open hover touch cap open cap open passpen open passpen open".split(),
    D=("open oppose both open bend open hover touch hover open fist touch open "
       "fist hover open oppose both oppose bend open").split())


def us():
    return time.perf_counter_ns() // 1000


def bounds(frame, crop):
    h,w = frame.shape[:2]
    return (int(.20*w),int(.10*h),int(.84*w),int(.94*h)) if crop else (0,0,w,h)


def angles(data, role):
    for who, raw in parse_packet(data):
        if who == role and all(k in raw and abs(raw[k]) <= 360 for k in KEYS):
            return [raw[k] for k in KEYS]


class Recorder:
    def __init__(self, root, args):
        self.root = root
        self.role = args.role
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.video = None
        self.frame_us = self.raw_us = self.last_saved = self.turn = 0
        self.path = None
        self.frames = self.packets = 0
        self.files = []
        self.sender = None
        self.plan = tk.StringVar(value=args.plan)
        self.glove_only = args.plan == "D"
        self.crop = tk.BooleanVar(value=True)
        self.save_crop = True
        self.enhance = tk.BooleanVar(value=False)
        if not self.glove_only:
            import cv2
            self.clahe = cv2.createCLAHE(clipLimit=3., tileGridSize=(8,8))
        self.step = -1
        self.note = ""
        self.last_status = 0
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1048576)
        self.socket.bind(("127.0.0.1", 5555))
        self.socket.settimeout(.2)
        OUT.mkdir(parents=True, exist_ok=True)
        if self.glove_only:
            # Separate window, no camera worker or switching between recording types.
            root.title("WA100   |   D 组纯手套验收")
            root.geometry("840x310")
            root.protocol("WM_DELETE_WINDOW", self.close)
            self.title = tk.Label(root, font=("Microsoft YaHei", 19, "bold"))
            self.title.pack(pady=22)
            self.hint = tk.Label(root, font=("Microsoft YaHei", 12))
            self.hint.pack()
            self.info = tk.Label(root, font=("Microsoft YaHei", 11))
            self.info.pack(pady=12)
            self.buttons = []
            self.go = tk.Button(root, text="开始纯手套验收", command=self.action,
                                font=("Microsoft YaHei", 12, "bold"), bg="#b4e7cf")
            self.go.pack()
            threading.Thread(target=self.listen, daemon=True).start()
            self.update()
            return
        root.title("WA100   |   USB 相机与右手套同步采集")
        root.geometry("930x710+30+20")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.title = tk.Label(root, text="正在连接", font=("Microsoft YaHei", 19, "bold"), fg="#1653a4")
        self.title.pack(pady=7)
        self.hint = tk.Label(root, font=("Microsoft YaHei", 12))
        self.hint.pack()
        self.canvas = tk.Label(root, bg="#152330")
        self.canvas.pack(fill="both", expand=True, padx=12, pady=7)
        self.info = tk.Label(root, font=("Microsoft YaHei", 11))
        self.info.pack()
        controls = tk.Frame(root)
        controls.pack(pady=6)
        self.buttons = []
        for k, caption in zip(("A", "B", "C"), ("A 训练", "B 独立测试", "C 瓶和笔")):
            btn = tk.Radiobutton(controls, text=caption, variable=self.plan, value=k, font=("Microsoft YaHei",11))
            btn.pack(side="left")
            self.buttons.append(btn)
        btn = tk.Button(controls, text="旋转画面 90°", command=self.rotate)
        btn.pack(side="left", padx=8)
        self.buttons.append(btn)
        tk.Checkbutton(controls, text="增强预览", variable=self.enhance).pack(side="left")
        btn = tk.Checkbutton(controls, text="仅存绿框", variable=self.crop)
        btn.pack(side="left")
        self.buttons.append(btn)
        self.go = tk.Button(controls, text="确认只拍手和桌面，开始", command=self.action,
                            font=("Microsoft YaHei",11,"bold"), bg="#b4e7cf")
        self.go.pack(side="left", padx=5)
        threading.Thread(target=self.listen, daemon=True).start()
        threading.Thread(target=self.camera, args=(args.camera,), daemon=True).start()
        self.update()

    def rotate(self):
        self.turn = (self.turn + 1) % 4

    def listen(self):
        while not self.stop.is_set():
            try:
                data, addr = self.socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            t = us()
            values = angles(data, self.role)
            if values is None:
                continue
            with self.lock:
                if self.sender and self.sender != addr and (self.path or t-self.raw_us < 500000):
                    continue
                self.sender = addr
                self.raw_us = t
                if self.path and t >= self.start:
                    self.glove.writerow([t, self.role, *values])
                    self.packets += 1

    def camera(self, index):
        import cv2
        for api in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
            cap = cv2.VideoCapture(index, api)
            try:
                while cap.isOpened() and not self.stop.is_set():
                    ok, frame = cap.read()
                    t = us()
                    if not ok:
                        break
                    turn = self.turn
                    if turn:
                        frame = cv2.rotate(frame, (None, 0, 1, 2)[turn])
                    h, w = frame.shape[:2]
                    if max(h,w) > 640:
                        frame = cv2.resize(frame, (round(w*640/max(w,h)),round(h*640/max(w,h))))
                    if turn != self.turn:
                        continue
                    self.video = (t, frame, turn)
                    self.frame_us = t
                    directory = self.path
                    if not directory or t < self.start or t-self.last_saved < 110000:
                        continue
                    name = f"{t}.jpg"
                    x,y,right,bottom = bounds(frame,self.save_crop)
                    encoded = cv2.imencode(".jpg", frame[y:bottom,x:right], [cv2.IMWRITE_JPEG_QUALITY, 72])[1]
                    with self.lock:
                        if directory == self.path:
                            (directory / name).write_bytes(encoded.tobytes())
                            self.images.writerow([t, name])
                            self.frames += 1
                            self.last_saved = t
            finally:
                cap.release()

    def table(self, name, header):
        stream = (self.path / name).open("w", newline="", encoding="utf-8")
        self.files.append(stream)
        writer = csv.writer(stream)
        writer.writerow(header)
        return writer

    def action(self):
        if self.path:
            self.finish(False)
            return
        self.group = self.plan.get()
        self.save_crop = self.crop.get()
        self.sequence = ["ready"] + PLANS[self.group]
        with self.lock:
            self.start = us()
            self.frames = self.packets = 0
            self.path = OUT / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + self.group)
            self.path.mkdir()
            self.glove = self.table("glove.csv", ["us","role",*KEYS])
            if not self.glove_only:
                self.images = self.table("camera.csv", ["us","image"])
            self.events = self.table("events.csv", ["step","label","start","end"])
            self.step = 0
            self.since = us()
        for button in self.buttons:
            button.config(state="disabled")
        self.go.config(text="中止并保存")
        self.note = ""

    def finish(self, complete):
        with self.lock:
            folder = self.path
            self.path = None
            for f in self.files:
                f.close()
            self.files.clear()
        (folder/"session.json").write_text(json.dumps(dict(complete=complete, group=self.group,
            role=self.role, frames=self.frames, packets=self.packets, rotation=self.turn, crop=self.save_crop,
            clock="perf_counter_us, UDP reception" if self.glove_only else
                  "perf_counter_us, USB read completion and UDP reception"), indent=2))
        self.note = ("已完成 " if complete else "已中止 ") + self.group + "  已保存，等下一步提示"
        if complete and self.group == "A":
            self.plan.set("B")
        self.step = -1
        for button in self.buttons:
            button.config(state="normal")
        self.go.config(text="开始纯手套验收" if self.glove_only else "确认只拍手和桌面，开始")

    def update(self):
        now = us()
        vid = self.video
        if vid is not None:
            import cv2
            from PIL import Image, ImageTk
            bgr = vid[1].copy()
            if self.enhance.get():
                y = self.clahe.apply(cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY))
                bgr = cv2.cvtColor(y,cv2.COLOR_GRAY2BGR)
            x,y,right,bottom = bounds(bgr,self.crop.get())
            kept = bgr[y:bottom,x:right].copy()
            bgr //= 4
            bgr[y:bottom,x:right] = kept
            cv2.rectangle(bgr,(x,y),(right-1,bottom-1),(60,212,120),2)
            im = Image.fromarray(cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB))
            im.thumbnail((730,500))
            self.photo = ImageTk.PhotoImage(im)
            self.canvas.config(image=self.photo)
        glove = now-self.raw_us < 200000
        cam = vid is not None and vid[2]==self.turn and now-vid[0] < 350000
        if self.path:
            label = self.sequence[self.step]
            duration = 4 if label == "ready" else 12 if label in ("cap","passpen") else 7
            left = duration - (now-self.since)/1e6
            if left <= 0:
                self.events.writerow([self.step, label, self.since, now])
                for f in self.files:
                    f.flush()
                self.step += 1
                self.since = now
                if self.step == len(self.sequence):
                    self.finish(True)
                self.root.after(1,self.update)
                return
            cue = "自然张开，手腕保持平稳" if self.glove_only and label == "open" else CUES[label]
            if self.glove_only and label == "bend":
                cue = "拇指根退回掌缘，只弯拇指指节，四指伸直"
            self.title.config(text=f"{cue}    {left:.1f} 秒", fg="#b14517" if self.step%2 else "#1653a4")
            self.hint.config(text=f"{self.group}    {self.step}/{len(self.sequence)-1}    看大字，保持到倒计时结束，手腕尽量稳定")
        elif self.glove_only:
            self.title.config(text=self.note or "D 组 · 右手角度采集 · 无相机")
            self.hint.config(text="21 步，每步 7 秒，共约 151 秒。请按提示区分轻触与留缝。")
            self.go.config(state="normal" if glove else "disabled")
        else:
            self.title.config(text=self.note or "请确认画面里只有右手和桌面")
            self.hint.config(text="仅保存绿框内的原色画面。请把五指和手腕放进框内，避开人脸和屏幕。"
                             if self.crop.get() else "当前保存整幅画面，请确认没有人脸和屏幕。增强只改变预览。")
            self.go.config(state="normal" if glove and cam else "disabled")
        msg = f"USB {'在线' if cam else '等待'}   右手 {self.role} {'在线' if glove else '等待'}    已记录 {self.frames} 张画面，{self.packets} 帧角度"
        if self.glove_only:
            msg = f"右手 {self.role} {'在线' if glove else '等待'}    已记录 {self.packets} 帧角度"
        self.info.config(text=msg, fg="#147449" if (cam or self.glove_only) and glove else "#ae2525")
        if now-self.last_status > 1000000:
            status = "challenge-status.txt" if self.glove_only else "status.txt"
            (OUT/status).write_text(f"{self.path} {self.step} {msg} {self.note}", encoding="utf-8")
            self.last_status = now
        self.root.after(45,self.update)

    def close(self):
        if self.path:
            self.finish(False)
        self.stop.set()
        self.socket.close()
        self.root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--camera",type=int,default=0)
    parser.add_argument("--role",default="35")
    parser.add_argument("--plan",choices=PLANS,default="A")
    root = tk.Tk()
    app = Recorder(root, parser.parse_args())
    root.mainloop()
