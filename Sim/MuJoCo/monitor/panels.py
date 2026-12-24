"""Chinese current telemetry. The only output is one transparent RGBA panel."""
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from wa100_monitor import LABELS, WINDOW

WHITE = (242, 246, 248)
SUB = (175, 190, 203)
ICE = (173, 217, 237)
DIVIDER = (147, 171, 192, 65)
WIDTH = 370


@lru_cache(maxsize=96)
def font(size, bold, numeric):
    names = (("msyh.ttc", "msyhbd.ttc"), ("segoeui.ttf", "seguisb.ttf"))
    return ImageFont.truetype(names[numeric][bold], size)


def scale_top(values):
    peak = max(values, default=0.)
    return next((top for top in (10, 20, 50, 100, 200, 500, 1000, 1500, 2000) if peak <= top),
                1000*np.ceil(peak/1000))


class Card:
    def __init__(self, height, scale, opacity):
        self.s = scale
        self.image = Image.new("RGBA", (round(WIDTH*scale), round(height*scale)))
        self.pen = ImageDraw.Draw(self.image)
        alpha = (125, 76, 190)[opacity]
        self.box(0, 0, WIDTH-1, height-1, (5, 11, 17, alpha), 16, (161, 184, 201, 72))

    def box(self, x, y, w, h, fill, r=4, outline=None):
        self.pen.rounded_rectangle(tuple(round(v*self.s) for v in (x, y, x+w, y+h)),
                                   round(self.s*r), fill, outline)

    def text(self, x, y, value, size=15, color=WHITE, right=False, bold=False, num=False):
        self.pen.text((round(x*self.s), round(y*self.s)), value, fill=color,
                      font=font(round(size*self.s), bold, num), anchor="rm" if right else "lm")

    def line(self, x, y, end, color=DIVIDER):
        self.pen.line((round(x*self.s), round(y*self.s), round(end*self.s), round(y*self.s)), color)

    def title(self, reading, no_data):
        # A small oscilloscope symbol.
        icon = Image.new("RGBA", (104, 100))
        pen = ImageDraw.Draw(icon)
        pen.line([(0, 55), (22, 55), (36, 15), (57, 86), (72, 40), (82, 55), (103, 55)],
                 ICE, 8, joint="curve")
        self.image.alpha_composite(icon.resize((round(26*self.s), round(25*self.s)), Image.Resampling.LANCZOS),
                                   (round(22*self.s), round(20*self.s)))
        self.text(58, 32, "仿真电流", 20, bold=True)
        self.text(346, 33, reading.status if reading else no_data, 14, ICE, right=True)
        self.text(23, 85, "六路合计", 16, SUB)
        value = f"{1000*sum(reading.amps):.1f}" if reading else "—"
        self.text(300, 79, value, 35, right=True, bold=True, num=True)
        self.text(346, 86, "毫安", 16, SUB, True)
        self.line(23, 113, 347)

    def channels(self, reading, focus):
        self.text(24, 137, "驱动关节", 14, SUB)
        self.text(157, 137, "当前角", 14, SUB, True)
        self.text(345, 137, "等效电流（毫安）", 14, SUB, True)
        values = reading.amps*1000 if reading else np.zeros(6)
        limit = scale_top(values)
        for i, name in enumerate(LABELS):
            y = 174+i*36
            color = ICE if i == focus and reading else WHITE
            if i == focus and reading:
                self.box(12, y-17, 346, 34, (68, 103, 125, 105), 6)
                self.box(12, y-10, 2, 20, ICE, 1)
            self.text(24, y, name, 15, color)
            angle = reading.angles[i] if reading else 0.
            self.text(157, y-1, f"{0 if abs(angle)<.05 else angle:.1f}°" if reading else "—",
                      16, SUB, True, num=True)
            self.box(177, y-2, 92, 4, (109, 133, 150, 88), 2)
            if values[i] >= .05:
                self.box(177, y-2, max(2, 92*values[i]/limit), 4, ICE if i == focus else SUB, 2)
            self.text(345, y-1, f"{values[i]:.1f}" if reading else "—", 18, color, True, True, True)
        self.line(23, 388, 347)

    def graph(self, series, focus):
        stamps, values = series
        self.text(24, 416, LABELS[focus]+"电流", 17, bold=True)
        self.text(346, 417, "毫安", 14, SUB, True)
        left, top, width, height = 65, 453, 274, 83
        limit = scale_top(values)
        for j in range(3):
            y = top+height*j/2
            self.line(left, y, left+width)
            self.text(54, y, f"{limit*(2-j)/2:g}", 13, SUB, True, num=True)
        if not len(values):
            self.text(121, 494, "等待有效电流数据", 14, SUB)
            return
        end = max(stamps[-1], .2)
        start = max(0., end-WINDOW)
        self.text(left, 555, f"{start:.1f} 秒", 13, SUB)
        self.text(left+width, 555, f"{end:.1f} 秒", 13, SUB, True)
        # Preserve short spikes when there are more physics samples than pixels.
        zoom = 3*self.s
        w, h = round(width*zoom), round(height*zoom)
        x = ((stamps-start)/(end-start)*w).round().astype(int).clip(0, w)
        y = (h*(1-values/limit)).round().astype(int).clip(0, h)
        if len(values) > w*2:
            first = np.r_[0, np.flatnonzero(np.diff(x))+1]
            y = np.column_stack((np.minimum.reduceat(y, first), np.maximum.reduceat(y, first))).ravel()
            x = np.repeat(x[first], 2)
        chart = Image.new("RGBA", (w+1, h+1))
        ink = ImageDraw.Draw(chart)
        points = list(zip(x.tolist(), y.tolist()))
        if len(points) > 1:
            ink.polygon([*points, (x[-1], h), (x[0], h)], fill=(90, 144, 172, 55))
            ink.line(points, ICE, max(2, round(1.8*zoom)), joint="curve")
        small = chart.resize((round(width*self.s), round(height*self.s)), Image.Resampling.LANCZOS)
        self.image.alpha_composite(small, (round(left*self.s), round(top*self.s)))
        self.box(left+x[-1]/zoom-3, top+height*(1-values[-1]/limit)-3, 6, 6, WHITE, 3)
        self.text(23, 588, "峰值", 14, SUB)
        self.text(153, 587, f"{max(values):.1f}", 20, WHITE, True, True, True)
        self.text(208, 588, "均值", 14, SUB)
        self.text(345, 587, f"{np.mean(values):.1f}", 20, WHITE, True, True, True)

    def details(self, kt_n, reading, focus):
        self.line(23, 616, 347)
        drive = reading.drive if reading.trial else focus
        self.text(23, 643, reading.trial or LABELS[drive]+"驱动", 16, bold=True)
        self.text(346, 644, f"{reading.seconds:.2f} 秒", 14, SUB, True)
        self.text(23, 678, "目标角", 14, SUB)
        self.text(153, 677, f"{reading.targets[drive]:.2f}°", 16, WHITE, True, num=True)
        self.text(206, 678, "实际角", 14, SUB)
        self.text(346, 677, f"{reading.angles[drive]:.2f}°", 16, WHITE, True, num=True)
        y = 710
        if reading.trial:
            self.text(23, y, "指端力", 14, SUB)
            self.text(153, y, f"{reading.force:.2f} 牛", 14, WHITE, True)
            self.text(206, y, "位置增益", 14, SUB)
            self.text(346, y-1, f"{reading.gain:g}", 16, WHITE, True, num=True)
            y += 32
        self.text(23, y, "驱动力矩", 14, SUB)
        self.text(346, y, f"{reading.torque[drive]:+.4f} 牛米", 14, WHITE, True)
        self.text(23, y+30, "转矩常数", 14, SUB)
        self.text(346, y+30, f"{kt_n:g} 牛米 / 安", 14, WHITE, True)

    def compact_details(self, kt_n, reading, focus):
        i = reading.drive if reading.trial else focus
        self.line(23, 612, 347)
        self.text(23, 632, reading.trial or LABELS[i]+"驱动", 15, bold=True)
        self.text(346, 632, f"{reading.seconds:.2f} 秒", 14, SUB, True)
        self.text(23, 660, f"目标 {reading.targets[i]:.1f}°", 14)
        self.text(346, 660, f"实际 {reading.angles[i]:.1f}°", 14, WHITE, True)
        self.text(23, 686, f"力矩 {reading.torque[i]:+.3f} 牛米", 14)
        self.text(346, 686, f"常数 {kt_n:g} 牛米/安", 14, WHITE, True)
        if reading.trial:
            self.text(23, 712, f"指端力 {reading.force:.1f} 牛", 14)
            self.text(346, 712, f"位置增益 {reading.gain:g}", 14, WHITE, True)


def render(series, kt_n, reading, focus, opacity, width, height, no_data):
    trial = reading is not None and bool(reading.trial)
    full = height >= 730 and width >= 995
    body = (797 if trial else 765) if full else (734 if trial else 708)
    if not reading:
        body = 614
    total = body+(71 if trial else 46)
    scale = min(1.28, (height-16)/total, height/(total+54), max(.67, width/1450), (width-12)/WIDTH)
    margin = min(round(27*scale), max(4, (height-round(scale*total))//2))
    card = Card(total, scale, opacity)
    card.title(reading, no_data)
    card.channels(reading, focus)
    card.graph(series, focus)
    if reading:
        if full:
            card.details(kt_n, reading, focus)
        else:
            card.compact_details(kt_n, reading, focus)
    card.line(23, body, 347)
    if trial:
        card.text(23, body+20, "1–5  切换试验       0  自动轮换       空格  暂停", 13, SUB)
    card.text(23, total-23, "F8  面板          F9  透明度          F10  切换通道", 13, SUB)
    return card.image, margin
