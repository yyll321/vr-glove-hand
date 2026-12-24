"""在 MuJoCo 原生窗口查看 WA100 右手关节与六路仿真电流。"""
import argparse
import time

import glfw
import numpy as np

from sim_current import RUN_SECONDS
from monitor.panels import Panels, stroke
from monitor.scene import Scene, VIEWS
from monitor.state import CASES, GLOVE, MANUAL, POSITIONS, REPLAY, ROOT, TRIALS, Workbench

PREVIEW = ROOT / "Builds" / "Wa100Monitor" / "工作台预览.png"


class Monitor:
    def __init__(self, window, bench):
        self.window = window
        self.bench = bench
        self.scene = Scene(bench.model)
        self.panels = Panels()
        self.drag = self.previous = self.anchors = None
        self.until = 0.
        self.reset_clock = False
        glfw.set_cursor_pos_callback(window, self.move)
        glfw.set_mouse_button_callback(window, self.press)
        glfw.set_scroll_callback(window, self.wheel)
        glfw.set_key_callback(window, self.key)

    def point(self, x, y):
        width, height = glfw.get_window_size(self.window)
        fw, fh = glfw.get_framebuffer_size(self.window)
        return x*fw/max(width, 1)/self.panels.scale, y*fh/max(height, 1)/self.panels.scale

    def notify(self, message):
        self.panels.notice = message
        self.until = time.monotonic()+3

    def activate(self, area):
        b, ui = self.bench, self.panels
        kind, i = area.kind, area.index
        if kind == "hide":
            ui.visible = not ui.visible
        elif kind == "pause":
            b.toggle()
        elif kind == "marker":
            ui.marker = not ui.marker
        elif kind == "view":
            self.scene.set_view(i)
        elif kind in ("current", "angle"):
            b.selected = i
        elif kind == "shape":
            b.position(tuple(POSITIONS)[i])
        elif kind in ("trial", "mode"):
            if kind == "trial" or i != b.mode:
                self.reset_clock = True
                try:
                    if kind == "trial":
                        b.switch(REPLAY, i)
                    else:
                        b.switch(i)
                except (KeyError, ValueError, OSError) as err:
                    self.notify(str(err))
        elif kind == "export":
            try:
                path = b.export()
                print(f"已保存 {path}", flush=True)
                self.notify("数据已导出到工作台日志目录")
            except (ValueError, OSError) as err:
                self.notify(str(err))
        elif kind in ("opacity", "draw", "seek"):
            self.drag = area
            self.update_drag(*ui.mouse)

    def update_drag(self, x, y):
        b, ui = self.bench, self.panels
        if self.drag in ("orbit", "pan"):
            dx, dy = np.subtract((x, y), self.previous) / ui.h
            self.scene.orbit(dx, dy, self.drag == "pan")
        elif self.drag.kind == "opacity":
            ui.alpha = .94-.68*self.drag.fraction(x)
        elif self.drag.kind == "seek":
            b.seek(self.drag.fraction(x)*RUN_SECONDS)
        elif self.drag.kind == "draw":
            b.selected, values = stroke(b.target, self.drag, self.previous, (x, y))
            b.set_target(values)
        self.previous = (x, y)

    def move(self, window, x, y):
        self.panels.mouse = self.point(x, y)
        if self.drag is not None:
            self.update_drag(*self.panels.mouse)

    def press(self, window, button, action, mods):
        self.drag = self.previous = None
        if action != glfw.PRESS or self.anchors is None:
            return
        ui = self.panels
        x, y = ui.mouse = self.point(*glfw.get_cursor_pos(window))
        area = ui.hit(x, y)
        if area:
            if button == glfw.MOUSE_BUTTON_LEFT:
                self.activate(area)
            return
        if button == glfw.MOUSE_BUTTON_LEFT:
            distance = np.linalg.norm(self.anchors/ui.scale - (x, y), axis=1)
            if ui.visible and distance.min() < 17:
                self.bench.selected = int(distance.argmin())
                ui.marker = True
                return
            self.drag = "orbit"
        elif button == glfw.MOUSE_BUTTON_RIGHT:
            self.drag = "pan"
        self.previous = (x, y)

    def wheel(self, window, dx, dy):
        ui, b = self.panels, self.bench
        area = ui.hit(*self.point(*glfw.get_cursor_pos(window)))
        if not area:
            self.scene.zoom(dy)
        elif area.kind == "angle" and b.mode == MANUAL:
            b.selected = area.index
            values = np.rad2deg(b.target)
            values[area.index] += 5*np.sign(dy)
            b.set_target(values)

    def key(self, window, key, scancode, action, mods):
        if action != glfw.PRESS:
            return
        if key == glfw.KEY_ESCAPE:
            glfw.set_window_should_close(window, True)
        elif key == glfw.KEY_TAB:
            self.panels.visible = not self.panels.visible
        elif key == glfw.KEY_SPACE:
            self.bench.toggle()
        elif key == glfw.KEY_HOME:
            self.scene.set_view(0)
        elif glfw.KEY_1 <= key < glfw.KEY_1+len(VIEWS):
            self.scene.set_view(key-glfw.KEY_1)

    def paint(self):
        width, height = glfw.get_framebuffer_size(self.window)
        self.scene.render(self.bench.frame.qpos, width, height)
        self.anchors = self.scene.anchors(width, height)
        if time.monotonic() > self.until:
            self.panels.notice = ""
        layer = self.panels.draw(self.bench, width, height, self.anchors, self.scene.index)
        self.scene.overlay.paint(layer)

    def run(self):
        last = time.monotonic()
        while not glfw.window_should_close(self.window):
            glfw.poll_events()
            if glfw.get_window_attrib(self.window, glfw.ICONIFIED) or min(glfw.get_framebuffer_size(self.window)) < 1:
                glfw.wait_events_timeout(.1)
                last = time.monotonic()
                continue
            now = time.monotonic()
            self.bench.advance(0 if self.reset_clock else now-last, now)
            last, self.reset_clock = now, False
            self.paint()
            glfw.swap_buffers(self.window)
            remain = 1/60-(time.monotonic()-now)
            if remain > .001:
                glfw.wait_events_timeout(remain)


def create_window(hidden):
    glfw.window_hint(glfw.SAMPLES, 4)
    glfw.window_hint(glfw.VISIBLE, glfw.FALSE)
    x, y, w, h = glfw.get_monitor_workarea(glfw.get_primary_monitor())
    width, height = (1600, 960) if hidden else (min(1920, round(w*.94)), min(1120, round(h*.89)))
    window = glfw.create_window(width, height, "灵巧手工作台  ·  WA100 右手  |  MuJoCo", None, None)
    if not window:
        raise RuntimeError("无法创建原生三维窗口，请检查显卡驱动")
    glfw.set_window_size_limits(window, min(width, 1080), min(height, 680), glfw.DONT_CARE, glfw.DONT_CARE)
    glfw.set_window_pos(window, x+(w-width)//2, y+(h-height)//2)
    glfw.make_context_current(window)
    glfw.swap_interval(1)
    return window


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--glove-port", type=int, default=5555, help="本机右手套输入端口")
    parser.add_argument("--trial", choices=tuple(CASES), help="直接打开指定负载记录")
    parser.add_argument("--preview", action="store_true", help="保存原生窗口预览并退出")
    args = parser.parse_args()
    if not 1 <= args.glove_port <= 65535:
        parser.error("手套端口超出范围")
    bench = Workbench(args.glove_port)
    if args.trial:
        bench.switch(REPLAY, next(i for i, trial in enumerate(TRIALS) if trial.name == args.trial))
    if not glfw.init():
        raise RuntimeError("无法初始化窗口系统")
    monitor = None
    try:
        window = create_window(args.preview)
        monitor = Monitor(window, bench)
        if args.preview:
            if args.trial:
                bench.seek(3.5)
            else:
                for _ in range(20):
                    bench.advance(.1, 0.)
            monitor.paint()
            monitor.scene.screenshot(PREVIEW, *glfw.get_framebuffer_size(window))
            print(f"已保存 {PREVIEW}  {PREVIEW.stat().st_size:,} 字节")
        else:
            monitor.paint()
            glfw.swap_buffers(window)
            glfw.show_window(window)
            monitor.run()
    finally:
        if monitor:
            monitor.scene.close()
        bench.close()
        glfw.terminate()


if __name__ == "__main__":
    main()
