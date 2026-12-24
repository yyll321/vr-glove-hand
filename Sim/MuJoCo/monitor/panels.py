"""Chinese HUD, drawn in logical screen coordinates directly over the MuJoCo scene."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sim_current import RUN_SECONDS
from .scene import VIEWS
from .state import CASES, GLOVE, LABELS, MANUAL, MODES, POSITIONS, REPLAY, TRIALS

TEXT = (242, 245, 247)
MUTED = (178, 187, 197)
DIM = (148, 160, 172)
ICE = (180, 217, 233)
INK = (26, 35, 41)
PANEL_W, PANEL_H = 344, 706
ROW_TOP, ROW_DY = 137, 46
SHORT = ("对掌", "屈曲", "食指", "中指", "无名", "小指")


@lru_cache(maxsize=128)
def font(size, bold=False, number=False):
    files = (("msyh.ttc", "msyhbd.ttc"), ("segoeui.ttf", "seguisb.ttf"))
    name = files[number][bold]
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        for path in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                     "/System/Library/Fonts/PingFang.ttc"):
            if Path(path).is_file():
                return ImageFont.truetype(path, size)
        raise RuntimeError("请安装微软雅黑字体") from None


@dataclass(frozen=True)
class Area:
    kind: str
    index: int
    x: float
    y: float
    w: float
    h: float

    def contains(self, x, y):
        return self.x <= x <= self.x+self.w and self.y <= y <= self.y+self.h

    def fraction(self, x):
        return float(np.clip((x-self.x)/self.w, 0, 1))


def scale_limit(peak):
    for limit in (10, 20, 50, 100, 200, 500, 1000, 1500, 2000):
        if peak <= limit:
            return limit
    return 1000 * int(np.ceil(peak / 1000))


def stroke(target, area, last, point):
    """Linearly interpolate any drive columns crossed between two mouse events."""
    values = np.rad2deg(target)
    x, y = point
    start_x, start_y = last or point
    index = round(5 * area.fraction(x))
    for i in range(6):
        cx = area.x + i * area.w / 5
        if (start_x-cx)*(x-cx) <= 0 and start_x != x:
            cy = start_y + (y-start_y)*(cx-start_x)/(x-start_x)
            values[i] = 90 * np.clip(1-(cy-area.y)/area.h, 0, 1)
    values[index] = 90 * np.clip(1-(y-area.y)/area.h, 0, 1)
    return index, values


class Panels:
    def __init__(self):
        self.alpha = .53
        self.visible = True
        self.marker = True
        self.scale = 1.
        self.areas = []
        self.mouse = (-1, -1)
        self.notice = ""
        self.view = 0

    def hit(self, x, y):
        for area in reversed(self.areas):
            if area.contains(x, y):
                return area
            if area.kind == "draw" and (area.x-10 <= x <= area.x+area.w+10 and
                                        area.y-10 <= y <= area.y+area.h+10):
                return area
        return None

    def rect(self, x, y, w, h, fill, radius=8, edge=None):
        s = self.scale
        self.pen.rounded_rectangle(tuple(round(t*s) for t in (x, y, x+w, y+h)),
                                   max(0, round(radius*s)), fill, edge, width=max(1, round(s*.8)))

    def line(self, points, color, width=1):
        if len(points) == 2 and (points[0][0] == points[1][0] or points[0][1] == points[1][1]):
            self.pen.line([(round(x*self.scale), round(y*self.scale)) for x, y in points],
                          color, max(1, round(width*self.scale)))
            return
        # Antialias the curves and callouts only, without oversampling the whole HUD.
        xy = np.array(points)*self.scale
        left, top = np.floor(xy.min(axis=0)).astype(int)-4
        w, h = np.ceil(xy.max(axis=0)).astype(int) - (left, top) + 5
        mask = Image.new("L", (w*3, h*3))
        pen = ImageDraw.Draw(mask)
        pen.line([tuple(p) for p in ((xy-(left, top))*3).round().astype(int)],
                 255, round(width*self.scale*3), joint="curve")
        self.canvas.paste(color, (left, top, left+w, top+h),
                          mask.resize((w, h), Image.Resampling.BILINEAR))

    def dot(self, x, y, r, color, edge=None, width=1):
        self.pen.ellipse(tuple(round(t*self.scale) for t in (x-r, y-r, x+r, y+r)),
                         color, edge, width=max(1, round(width*self.scale)))

    def text(self, x, y, value, size=16, color=TEXT, align="l", bold=False, number=False):
        self.pen.text((round(x*self.scale), round(y*self.scale)), str(value), fill=color,
                      font=font(round(size*self.scale), bold, number), anchor=align+"m")

    def area(self, kind, x, y, w, h, index=0):
        region = Area(kind, index, x, y, w, h)
        self.areas.append(region)
        return region.contains(*self.mouse)

    def glass(self, x, y, w, h, radius=16):
        self.rect(x, y, w, h, (14, 18, 23, round(255*self.alpha)), radius,
                  (145, 156, 165, round(137*self.alpha)))

    def button(self, kind, idx, label, x, y, w, h, active=False, plain=False, size=15):
        hover = self.area(kind, x, y, w, h, idx)
        if active:
            self.rect(x, y, w, h, (217, 226, 232, 248), 8)
        elif hover or not plain:
            self.rect(x, y, w, h, (79, 90, 100, 218) if hover else (48, 56, 64, 213), 8,
                      (124, 139, 150, 110))
        self.text(x+w/2, y+h/2-.5, label, size, INK if active else TEXT if hover else MUTED,
                  "m", active)

    def header(self, b):
        x, mid = self.margin, self.w/2
        # Wireframe cube.
        self.line([(x, 38), (x+16, 29), (x+32, 38), (x+32, 57), (x+16, 66),
                   (x, 57), (x, 38), (x+16, 47), (x+32, 38)], ICE, 2)
        self.line([(x+16, 47), (x+16, 66)], ICE, 2)
        self.line([(x+8, 34), (x+24, 43), (x+24, 52)], ICE, 1.5)
        self.text(x+49, 36, "灵巧手工作台", 23, bold=True)
        self.text(x+50, 65, "WA100  右手", 14, MUTED)
        self.dot(x+155, 66, 3, ICE)
        self.text(x+166, 65, b.status, 14, ICE)
        self.glass(mid-189, 25, 378, 52, 13)
        for i, label in enumerate(MODES):
            self.button("mode", i, label, mid-183+i*123, 31, 120, 40,
                        b.mode == i, plain=True, size=16)
        end = self.w - x
        self.text(end-321, 50, "透明度", 14, MUTED)
        start = end-261
        self.area("opacity", start, 34, 91, 34)
        self.rect(start, 49, 91, 4, (95, 104, 111, 175), 2)
        length = 91*(.94-self.alpha)/.68
        self.rect(start, 49, length, 4, ICE, 2)
        self.dot(start+length, 51, 6, TEXT)
        if b.mode != GLOVE:
            self.button("pause", 0, "重播" if b.mode == REPLAY and b.frame is b.frames[-1]
                        else "继续" if b.paused else "暂停", end-148, 31, 66, 40)
        self.button("hide", 0, "隐藏", end-72, 31, 72, 40)

    def row(self, x, y, b, i, kind):
        hover = self.area(kind, x+12, y-21, PANEL_W-24, 42, i)
        if b.selected == i or hover:
            self.rect(x+12, y-20, PANEL_W-24, 40, (58, 74, 85, 180) if b.selected == i
                      else (61, 69, 75, 165), 7)
            if b.selected == i:
                self.rect(x+12, y-11, 3, 22, ICE, 1)
        return ICE if b.selected == i else TEXT

    def divider(self, x, y):
        self.line([(x+23, y), (x+PANEL_W-23, y)], (96, 108, 119, 137))

    def angles(self, x, top, b):
        self.text(x+24, top+36, "关节状态", 20, bold=True)
        self.button("marker", 0, "隐藏标注" if self.marker else "显示标注",
                    x+230, top+19, 91, 34, plain=False, size=14)
        self.text(x+27, top+85, "驱动通道", 14, DIM)
        self.text(x+216, top+85, "当前角", 14, DIM, "r")
        self.text(x+315, top+85, "驱动角", 14, DIM, "r")
        self.divider(x, top+108)
        actual = b.actual
        missing = b.waiting and b.glove.raw is None
        for i, label in enumerate(LABELS):
            y = top+ROW_TOP+ROW_DY*i
            color = self.row(x, y, b, i, "angle")
            self.text(x+26, y, f"{i+1:02}", 14, DIM, number=True)
            self.text(x+58, y, label, 16, color)
            value = 0. if abs(actual[i]) < .05 else actual[i]
            self.text(x+216, y-1, "—" if missing else f"{value:.1f}°", 20, color, "r", True, True)
            self.text(x+315, y-1, "—" if missing else f"{b.frame.drive[i]:.1f}°", 18,
                      MUTED, "r", number=True)
        self.divider(x, top+402)
        if b.mode == REPLAY:
            self.trials(x, top, b)
        elif b.mode == GLOVE:
            self.glove(x, top, b)
        else:
            self.editor(x, top, b)

    def editor(self, x, top, b):
        self.text(x+24, top+438, "手型调节", 18, bold=True)
        self.text(x+320, top+439, "拖动曲线设置目标角", 14, MUTED, "r")
        left, y, dx, h = x+60, top+483, 49, 108
        goal = np.rad2deg(b.target)
        points = [(left+i*dx, y+h*(1-angle/90)) for i, angle in enumerate(goal)]
        for j, label in enumerate(("90°", "45°", "0°")):
            py = y+j*h/2
            self.line([(left-7, py), (left+5*dx+7, py)], (83, 96, 104, 160))
            self.text(left-17, py, label, 13, DIM, "r", number=True)
        for i, (cx, cy) in enumerate(points):
            self.line([(cx, y), (cx, y+h)], (74, 85, 94, 149))
            self.text(cx, y+h+24, SHORT[i], 13, ICE if i == b.selected else MUTED, "m")
        self.line(points, ICE, 2)
        for i, (cx, cy) in enumerate(points):
            if i == b.selected:
                self.dot(cx, cy, 9, (52, 74, 88), ICE)
                dy = -23 if cy > y+23 else 23
                self.text(cx, cy+dy, f"{goal[i]:.1f}°", 14, ICE, "m", True, True)
            self.dot(cx, cy, 5, TEXT, INK)
        self.areas.append(Area("draw", 0, left, y, 5*dx, h))
        for i, (key, label) in enumerate(POSITIONS.items()):
            selected = not b.hand.holding and np.allclose(b.target, np.minimum(b.model.key(key).ctrl, b.hand.high))
            self.button("shape", i, label, x+24+i*94, top+643, 86 if i < 2 else 108, 40, selected)

    def trials(self, x, top, b):
        self.text(x+24, top+438, "负载记录", 18, bold=True)
        self.text(x+320, top+439, b.source, 14, MUTED, "r")
        for i, trial in enumerate(TRIALS):
            self.button("trial", i, CASES[trial.name], x+24, top+468+i*44, 296, 37,
                        b.trial_index == i, plain=True)

    def glove(self, x, top, b):
        self.text(x+24, top+438, "右手套输入", 18, bold=True)
        self.text(x+24, top+493, b.status, 21, ICE, bold=True)
        self.text(x+24, top+542, f"本机端口   {b.port}", 15, MUTED)
        self.text(x+24, top+579, "输入通道   24 路", 15, MUTED)
        self.text(x+24, top+625, "只接收本机手套数据。", 15, MUTED)
        self.text(x+24, top+657, "失联时保留最后一次有效读数。", 15, MUTED)

    def currents(self, x, top, b):
        self.text(x+24, top+36, "仿真等效电流", 20, bold=True)
        self.button("export", 0, "导出数据", x+230, top+19, 91, 34, size=14)
        missing = b.waiting and b.glove.raw is None
        self.text(x+25, top+84, "六路合计", 14, MUTED)
        self.text(x+274, top+79, "—" if missing else f"{sum(b.frame.current):.1f}",
                  30, TEXT, "r", True, True)
        self.text(x+318, top+84, "毫安", 15, MUTED, "r")
        self.divider(x, top+108)
        limit = scale_limit(max(b.frame.current))
        for i, label in enumerate(LABELS):
            y = top+ROW_TOP+ROW_DY*i
            color = self.row(x, y, b, i, "current")
            self.text(x+26, y, label, 15, color)
            self.rect(x+103, y-3, 137, 6, (79, 91, 100, 170), 3)
            value = b.frame.current[i]
            if value > .05 and not missing:
                self.rect(x+103, y-3, max(2, 137*value/limit), 6, ICE if b.selected == i
                          else (166, 180, 191), 3)
            self.text(x+317, y-1, "—" if missing else f"{value:.1f}", 19, color, "r", True, True)
        self.divider(x, top+402)
        self.text(x+24, top+438, "电流曲线", 18, bold=True)
        self.text(x+319, top+439, LABELS[b.selected]+"  ·  毫安", 15, ICE, "r")
        samples = [] if missing else b.samples()
        series = [f.current[b.selected] for f in samples]
        peak = max(series, default=0.)
        limit = scale_limit(peak)
        left, y, w, h = x+64, top+483, 250, 108
        end = RUN_SECONDS if b.mode == REPLAY else max(.2, b.frame.time)
        start = 0. if b.mode == REPLAY else max(end-8., samples[0].time if samples else 0.)
        end = max(end, start+.2)
        for j in range(5):
            py = y+h*j/4
            self.line([(left, py), (left+w, py)], (82, 96, 106, 143))
            if j % 2 == 0:
                self.text(left-12, py, f"{int(limit*(4-j)/4)}", 13, DIM, "r", number=True)
        for j in range(5):
            px = left+w*j/4
            self.line([(px, y), (px, y+h)], (72, 83, 93, 149))
            if j % 2 == 0:
                self.text(px, y+h+24, f"{start+(end-start)*j/4:.1f} 秒", 13, DIM, "m")
        if series:
            points = [(left+w*max(0., f.time-start)/(end-start), y+h*(1-cur/limit))
                      for f, cur in zip(samples, series)]
            if len(points) > 1:
                self.line(points, ICE, 2)
            px, py = points[-1]
            self.dot(px, py, 4, TEXT, ICE)
        if b.mode == REPLAY:
            self.area("seek", left, y, w, h)
        for offset, label, value in ((25, "峰值", peak), (182, "均值", np.mean(series) if series else 0)):
            self.text(x+offset, top+663, label, 14, MUTED)
            self.text(x+offset+131, top+661, f"{value:.1f}" if series else "—",
                      22, TEXT, "r", True, True)
        self.line([(x+168, top+650), (x+168, top+677)], (86, 102, 112, 163))

    def annotation(self, b, anchors):
        i = b.selected
        if not self.marker or (b.waiting and b.glove.raw is None):
            return
        xmin = self.margin+PANEL_W+15
        xmax = self.w-xmin
        ax, ay = anchors[i] / self.scale
        if not (xmin < ax < xmax and 112 < ay < self.h-125):
            return
        # Attach to the live joint pivot. Keep the label outside the palm when possible.
        right = ax > self.w/2
        edge = xmax-141 if right else xmin+141
        cy = np.clip(ay-80, 142, self.h-160)
        step = 1 if right else -1
        if (edge-ax)*step > 34:
            self.line([(ax, ay), (edge-step*28, cy), (edge, cy)], (201, 217, 226, 200), 1.4)
            x = edge if right else edge-141
            self.glass(x, cy-34, 141, 68, 10)
            self.text(x+13, cy-12, LABELS[i], 14, TEXT, bold=True)
            value = 0. if abs(b.actual[i]) < .05 else b.actual[i]
            self.text(x+128, cy-12, f"{value:.1f}°", 15, ICE, "r", True, True)
            self.text(x+13, cy+13, f"{b.frame.current[i]:.1f} 毫安", 14, MUTED)
        self.dot(ax, ay, 9, (35, 52, 62, 167), TEXT, 1.5)
        self.dot(ax, ay, 3.5, ICE)

    def footer(self, b):
        mid, y = self.w/2, self.h-89
        if b.mode == REPLAY:
            y -= 72
            self.glass(mid-234, y+67, 468, 56, 13)
            self.text(mid-216, y+94, f"{b.frame.time:.2f} 秒", 15)
            self.text(mid+215, y+94, f"载荷 {b.frame.force:.1f} 牛", 15, MUTED, "r")
            self.area("seek", mid-139, y+74, 236, 42)
            self.rect(mid-139, y+93, 236, 4, (98, 112, 123), 2)
            offset = 236*b.frame.time/b.frames[-1].time
            self.rect(mid-139, y+93, offset, 4, ICE, 2)
            self.dot(mid-139+offset, y+95, 6, TEXT)
        self.glass(mid-192, y, 384, 49, 12)
        for i, name in enumerate(VIEWS):
            self.button("view", i, name, mid-186+i*75, y+6, 72, 37, i == self.view, plain=True)
        if b.mode != REPLAY:
            self.text(mid+1, y+70, "左键旋转    ·    右键平移    ·    滚轮缩放", 14,
                      (13, 19, 23, 210), "m")
            self.text(mid, y+69, "左键旋转    ·    右键平移    ·    滚轮缩放", 14,
                      TEXT, "m")
        message = self.notice
        if not message and b.mode != REPLAY and b.hand.holding:
            digits = {"Index": "食指", "Thumb": "拇指", "Ring": "无名指",
                      "Middle": "中指", "Little": "小指", "base": "手掌"}
            names = [digits.get(geom.split("_")[0], "关节") for geom in b.hand.guard_pair]
            message = "与".join(names)+"接触，已停止。请减小目标角。"
        if message:
            width = max(300, min(540, len(message)*17+36))
            self.glass(mid-width/2, y-64, width, 46, 10)
            self.text(mid, y-41, message, 15, TEXT, "m")

    def draw(self, b, width, height, anchors, view):
        self.scale = min(width/1440, height/900)
        self.w, self.h = width/self.scale, height/self.scale
        self.margin = min(68, self.w*.024)
        self.view = view
        self.areas.clear()
        self.canvas = canvas = Image.new("RGBA", (width, height))
        self.pen = ImageDraw.Draw(canvas)
        if not self.visible:
            self.button("hide", 0, "显示面板", self.w-135, 30, 99, 40)
            return canvas
        self.header(b)
        self.annotation(b, anchors)
        top = (self.h-PANEL_H)/2+14
        for x, func in ((self.margin, self.angles), (self.w-self.margin-PANEL_W, self.currents)):
            self.area("panel", x, top, PANEL_W, PANEL_H)
            self.glass(x, top, PANEL_W, PANEL_H, 18)
            func(x, top, b)
        self.footer(b)
        return canvas
