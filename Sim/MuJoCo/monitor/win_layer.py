"""A click-through per-pixel alpha child of our existing MuJoCo GLFW window."""
import ctypes as c
from ctypes import wintypes as w
import os
import threading

user = c.WinDLL("user32", use_last_error=True)
gdi = c.WinDLL("gdi32", use_last_error=True)
ENUM = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def bind(dll, name, result, *args):
    func = getattr(dll, name)
    func.restype = result
    func.argtypes = args
    return func


enum_windows = bind(user, "EnumWindows", w.BOOL, ENUM, w.LPARAM)
window_pid = bind(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
class_name = bind(user, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
is_visible = bind(user, "IsWindowVisible", w.BOOL, w.HWND)
is_window = bind(user, "IsWindow", w.BOOL, w.HWND)
is_minimized = bind(user, "IsIconic", w.BOOL, w.HWND)
client_rect = bind(user, "GetClientRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
create = bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
              c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
destroy = bind(user, "DestroyWindow", w.BOOL, w.HWND)
show = bind(user, "ShowWindow", w.BOOL, w.HWND, c.c_int)
update = bind(user, "UpdateLayeredWindow", w.BOOL, w.HWND, w.HDC, c.POINTER(w.POINT),
              c.POINTER(w.SIZE), w.HDC, c.POINTER(w.POINT), w.DWORD, c.c_void_p, w.DWORD)
get_message = bind(user, "GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
post_thread = bind(user, "PostThreadMessageW", w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
dispatch = bind(user, "DispatchMessageW", c.c_ssize_t, c.POINTER(w.MSG))
new_dc = bind(gdi, "CreateCompatibleDC", w.HDC, w.HDC)
delete_dc = bind(gdi, "DeleteDC", w.BOOL, w.HDC)
new_bitmap = bind(gdi, "CreateDIBSection", w.HBITMAP, w.HDC, c.c_void_p, w.UINT,
                  c.POINTER(c.c_void_p), w.HANDLE, w.DWORD)
select = bind(gdi, "SelectObject", w.HANDLE, w.HDC, w.HANDLE)
delete = bind(gdi, "DeleteObject", w.BOOL, w.HANDLE)


def viewer_windows():
    """Consider only GLFW windows belonging to this Python process."""
    matches = []
    pid = w.DWORD()
    name = c.create_unicode_buffer(64)

    @ENUM
    def visit(hwnd, _):
        window_pid(hwnd, c.byref(pid))
        if pid.value == os.getpid() and is_visible(hwnd):
            class_name(hwnd, name, len(name))
            if name.value.startswith("GLFW"):
                matches.append(hwnd)
        return True
    enum_windows(visit, 0)
    return matches


class Layer:
    def __init__(self, parent):
        self.parent = parent
        self.ready = threading.Event()
        self.pump = threading.Thread(target=self._messages, name="WA100 current panel", daemon=True)
        self.pump.start()
        self.ready.wait()
        if not self.hwnd:
            raise c.WinError(self.error)
        self.dc = new_dc(None)
        self.bitmap = self.original = None
        self.bits = c.c_void_p()
        self.size = None
        self.shown = False

    def _messages(self):
        # Destroying a parent synchronously dispatches messages to its child.
        # Stay in GetMessageW independently of the Python simulation loop, including
        # while MuJoCo closes the parent and holds Python's interpreter lock.
        # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE. WS_CHILD keeps
        # position, clipping, focus and lifetime bound to the existing viewer.
        self.hwnd = create(0x08080020, "STATIC", "", 0x48000000, 0, 0, 1, 1,
                           self.parent, None, None, None)
        self.error = c.get_last_error()
        self.ready.set()
        if not self.hwnd:
            return
        msg = w.MSG()
        while get_message(c.byref(msg), None, 0, 0) > 0:
            dispatch(c.byref(msg))
        if is_window(self.hwnd):
            destroy(self.hwnd)

    def bounds(self):
        r = w.RECT()
        if not client_rect(self.parent, c.byref(r)) or is_minimized(self.parent):
            return 0, 0
        return r.right, r.bottom

    def paint(self, image, left, top):
        if image.size != self.size:
            width, height = image.size
            # BITMAPINFOHEADER, negative height for a top-down 32-bit DIB.
            header = (c.c_int32*10)(40, width, -height, (32 << 16) | 1)
            bitmap = new_bitmap(self.dc, header, 0, c.byref(self.bits), None, 0)
            if not bitmap:
                raise c.WinError(c.get_last_error())
            old = select(self.dc, bitmap)
            if self.bitmap:
                delete(self.bitmap)
            else:
                self.original = old
            self.bitmap, self.size = bitmap, image.size
        pixels = image.convert("RGBa").tobytes("raw", "BGRa")
        c.memmove(self.bits, pixels, len(pixels))
        # AC_SRC_OVER, 100% constant opacity, AC_SRC_ALPHA.
        blend = (c.c_ubyte*4)(0, 0, 255, 1)
        if not update(self.hwnd, None, w.POINT(left, top), w.SIZE(*self.size), self.dc,
                      w.POINT(0, 0), 0, blend, 2):
            raise c.WinError(c.get_last_error())
        if not self.shown:
            show(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self.shown = True

    def hide(self):
        if self.shown and is_window(self.hwnd):
            show(self.hwnd, 0)
        self.shown = False

    def close(self):
        if self.bitmap:
            select(self.dc, self.original)
            delete(self.bitmap)
        delete_dc(self.dc)
        if self.pump.is_alive():
            post_thread(self.pump.native_id, 0x0012, 0, 0)  # WM_QUIT
            self.pump.join(timeout=1)
