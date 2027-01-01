"""Desktop backends.

WindowsBackend  : real screen + input control using ctypes (user32) and Pillow ImageGrab.
HeadlessBackend : deterministic virtual screen used on non-Windows hosts and in tests.

Only the Windows backend performs real actions. The headless backend exists so that
argument handling, cropping, pixel logic and safety checks can be tested anywhere.
"""
from __future__ import annotations

import io
import time
from dataclasses import dataclass

try:  # ctypes exists on every CPython build; keep import soft for exotic environments
    import ctypes
except Exception:  # pragma: no cover
    ctypes = None  # type: ignore


@dataclass
class Shot:
    png: bytes
    width: int
    height: int
    bbox: tuple[int, int, int, int]
    monitor: int | None = None


# --------------------------------------------------------------------------- #
# Windows backend
# --------------------------------------------------------------------------- #
class WindowsBackend:
    name = "windows"

    def __init__(self):
        import ctypes
        from ctypes import wintypes  # noqa: F401
        self.ctypes = ctypes
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32
        self._pos = (0, 0)
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        self._ensure_pillow()

    @staticmethod
    def _ensure_pillow():
        try:
            from PIL import ImageGrab  # noqa: F401
        except Exception as exc:
            from .errors import ToolError
            raise ToolError("pillow_missing", f"Pillow gerekli: {exc}", "pip install pillow")

    # ---- screen ---------------------------------------------------------
    def screens(self) -> list[dict]:
        ctypes = self.ctypes
        monitors = []

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        MONITORINFOF_PRIMARY = 0x1
        user32 = self.user32
        buf = ctypes.create_string_buffer(40)  # MONITORINFOEXW is larger; use MONITORINFO (40 bytes)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", ctypes.c_ulong)]

        def cb(hmon, hdc, lprect, lparam):
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                monitors.append({
                    "index": len(monitors),
                    "x": mi.rcMonitor.left, "y": mi.rcMonitor.top,
                    "width": mi.rcMonitor.right - mi.rcMonitor.left,
                    "height": mi.rcMonitor.bottom - mi.rcMonitor.top,
                    "work_x": mi.rcWork.left, "work_y": mi.rcWork.top,
                    "work_width": mi.rcWork.right - mi.rcWork.left,
                    "work_height": mi.rcWork.bottom - mi.rcWork.top,
                    "primary": bool(mi.dwFlags & MONITORINFOF_PRIMARY),
                })
            return True

        MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
                                             ctypes.POINTER(RECT), ctypes.c_long)
        user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(cb), 0)
        # DPI scale per monitor (GetDpiForMonitor when available, else system DPI)
        try:
            shcore = ctypes.windll.shcore
            for m in monitors:
                dx = ctypes.c_uint(96); dy = ctypes.c_uint(96)
                hmon = user32.MonitorFromPoint(ctypes.wintypes.POINT(m["x"] + 1, m["y"] + 1), 2) if hasattr(user32, "MonitorFromPoint") else None
                if hmon and shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                    m["dpi"] = dx.value
                    m["scale"] = round(dx.value / 96.0, 2)
        except Exception:
            pass
        if any("scale" not in m for m in monitors):
            try:
                dpi = int(ctypes.windll.user32.GetDpiForSystem()) if hasattr(ctypes.windll.user32, "GetDpiForSystem") else 96
                for m in monitors:
                    m.setdefault("dpi", dpi)
                    m.setdefault("scale", round(dpi / 96.0, 2))
            except Exception:
                for m in monitors:
                    m.setdefault("scale", 1.0)
        return monitors

    def input_desktop(self) -> dict:
        """Is the interactive desktop reachable, or are we looking at the lock screen /
        UAC secure desktop / a disconnected session? Used to fail honestly instead of
        silently capturing a black image."""
        try:
            user32 = self.user32
            h = user32.OpenInputDesktop(0, False, 0x0001 | 0x0100)
            if not h:
                return {"available": False, "locked": True,
                        "reason": "OpenInputDesktop başarısız (kilitli ekran, UAC güvenli masaüstü ya da bağlantısı kesilmiş oturum)."}
            buf = ctypes.create_unicode_buffer(256)
            needed = ctypes.c_uint(0)
            ok = user32.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed))
            name = buf.value if ok else None
            user32.CloseDesktop(h)
            locked = bool(name and name.lower() in ("winlogon", "screen-saver", "screensaver"))
            return {"available": True, "name": name, "locked": locked,
                    "reason": ("Giriş/kilitleme masaüstü etkin." if locked else None)}
        except Exception as exc:
            return {"available": False, "locked": None, "reason": f"{type(exc).__name__}: {exc}"}

    def virtual_screen(self) -> tuple[int, int, int, int]:
        ctypes = self.ctypes
        return (ctypes.windll.user32.GetSystemMetrics(76), ctypes.windll.user32.GetSystemMetrics(77),
                ctypes.windll.user32.GetSystemMetrics(78), ctypes.windll.user32.GetSystemMetrics(79))

    def screenshot(self, bbox: tuple[int, int, int, int] | None = None) -> Shot:
        from PIL import ImageGrab
        if bbox is None:
            img = ImageGrab.grab(all_screens=True)
            vx, vy, vw, vh = self.virtual_screen()
            bbox = (vx, vy, vx + vw, vy + vh)
        else:
            img = ImageGrab.grab(bbox=bbox)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG", optimize=False)
        return Shot(buf.getvalue(), img.width, img.height, tuple(bbox))

    # ---- mouse ----------------------------------------------------------
    def mouse_position(self) -> tuple[int, int]:
        from ctypes import wintypes
        pt = wintypes.POINT()
        self.user32.GetCursorPos(self.ctypes.byref(pt))
        return pt.x, pt.y

    def mouse_move(self, x: int, y: int, duration_s: float = 0.0) -> None:  # noqa: D401
        self._pos = (int(x), int(y))
        if duration_s and duration_s > 0:
            sx, sy = self.mouse_position()
            steps = max(2, int(duration_s * 60))
            for i in range(1, steps + 1):
                t = i / steps
                self.user32.SetCursorPos(int(sx + (x - sx) * t), int(sy + (y - sy) * t))
                time.sleep(duration_s / steps)
        else:
            self.user32.SetCursorPos(int(x), int(y))

    BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}

    def mouse_click(self, x: int, y: int, button: str = "left", clicks: int = 1, interval_s: float = 0.05) -> None:
        self.mouse_move(x, y)
        down, up = self.BUTTONS.get(button.lower(), self.BUTTONS["left"])
        for i in range(max(1, clicks)):
            self.user32.mouse_event(down, 0, 0, 0, 0)
            time.sleep(0.01)
            self.user32.mouse_event(up, 0, 0, 0, 0)
            if i < clicks - 1:
                time.sleep(max(0.0, interval_s))

    def mouse_drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration_s: float = 0.3) -> None:
        down, up = self.BUTTONS.get(button.lower(), self.BUTTONS["left"])
        self.mouse_move(x1, y1)
        time.sleep(0.05)
        self.user32.mouse_event(down, 0, 0, 0, 0)
        steps = max(4, int(max(0.0, duration_s) * 60))
        for i in range(1, steps + 1):
            t = i / steps
            self.user32.SetCursorPos(int(x1 + (x2 - x1) * t), int(y1 + (y2 - y1) * t))
            time.sleep(duration_s / steps)
        self.user32.mouse_event(up, 0, 0, 0, 0)
        self._pos = (x2, y2)

    def key_down(self, vk: int) -> None:
        self.user32.keybd_event(int(vk), 0, 0, 0)

    def key_up(self, vk: int) -> None:
        self.user32.keybd_event(int(vk), 0, self.KEYEVENTF_KEYUP, 0)

    def mouse_scroll(self, dy: int, dx: int = 0, x: int | None = None, y: int | None = None) -> None:
        if x is not None and y is not None:
            self.mouse_move(x, y)
        self.user32.mouse_event(0x0800, 0, 0, int(dy), 0)
        if dx:
            self.user32.mouse_event(0x01000, 0, 0, int(dx), 0)

    # ---- keyboard -------------------------------------------------------
    VK = {
        "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11,
        "control": 0x11, "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B,
        "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25,
        "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E, "win": 0x5B,
        "lwin": 0x5B, "rwin": 0x5C, "app": 0x5D, "numpad0": 0x60, "numpad1": 0x61, "numpad2": 0x62,
        "numpad3": 0x63, "numpad4": 0x64, "numpad5": 0x65, "numpad6": 0x66, "numpad7": 0x67,
        "numpad8": 0x68, "numpad9": 0x69, "multiply": 0x6A, "add": 0x6B, "subtract": 0x6D,
        "decimal": 0x6E, "divide": 0x6F, "numlock": 0x90, "scrolllock": 0x91, "printscreen": 0x2C,
        "caps_lock": 0x14, "prtsc": 0x2C, "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
        "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "browserhome": 0xAC,
        "launchmail": 0xB4, "sleep": 0x5F,
    }
    for _i in range(1, 25):
        VK[f"f{_i}"] = 0x6F + _i  # F1=0x70

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_SCANCODE = 0x0008

    def _vk_for(self, name: str) -> int:
        n = name.strip().lower()
        if n in self.VK:
            return self.VK[n]
        if len(n) == 1:
            res = self.user32.VkKeyScanW(ord(n))
            if res != -1:
                return res & 0xFF
            return ord(n.upper())
        raise ValueError(f"Bilinmeyen tuş adı: {name}")

    def key_tap(self, vk: int, hold_s: float = 0.01) -> None:
        self.user32.keybd_event(vk, 0, 0, 0)
        time.sleep(hold_s)
        self.user32.keybd_event(vk, 0, self.KEYEVENTF_KEYUP, 0)

    def key_combo(self, combo: str) -> None:
        """combo e.g. 'ctrl+shift+s' or 'alt+f4' or 'enter'."""
        parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
        if not parts:
            raise ValueError("Boş tuş birleşimi")
        vks = [self._vk_for(p) for p in parts]
        for vk in vks[:-1]:
            self.user32.keybd_event(vk, 0, 0, 0)
            time.sleep(0.01)
        self.key_tap(vks[-1])
        for vk in reversed(vks[:-1]):
            self.user32.keybd_event(vk, 0, self.KEYEVENTF_KEYUP, 0)
            time.sleep(0.01)

    def type_text(self, text: str, per_char_s: float = 0.0) -> int:
        """Unicode typing through SendInput (KEYEVENTF_UNICODE): layout independent."""
        import ctypes
        from ctypes import wintypes

        ULONG_PTR = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class INPUTUNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

        sent = 0
        for ch in text:
            if ch == "\n":
                self.key_combo("enter")
                sent += 1
                if per_char_s:
                    time.sleep(per_char_s)
                continue
            if ch == "\t":
                self.key_combo("tab")
                sent += 1
                continue
            for flags in (self.KEYEVENTF_UNICODE, self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP):
                inp = INPUT()
                inp.type = 1  # INPUT_KEYBOARD
                inp.u.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
                self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            sent += 1
            if per_char_s:
                time.sleep(per_char_s)
        return sent

    # ---- clipboard ------------------------------------------------------
    def clipboard_get(self) -> str:
        import ctypes
        k32, u32 = self.kernel32, self.user32
        u32.OpenClipboard(0)
        try:
            if not u32.IsClipboardFormatAvailable(13):  # CF_UNICODETEXT
                return ""
            h = k32.GetClipboardData(13)
            if not h:
                return ""
            k32.GlobalLock.restype = ctypes.c_void_p
            ptr = k32.GlobalLock(h)
            try:
                return ctypes.wstring_at(ptr)
            finally:
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()

    def clipboard_set(self, text: str) -> None:
        import ctypes
        k32, u32 = self.kernel32, self.user32
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.restype = ctypes.c_void_p
        h = k32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, ctypes.addressof(data), size)
        k32.GlobalUnlock(h)
        for _ in range(10):
            if u32.OpenClipboard(0):
                break
            time.sleep(0.05)
        try:
            u32.EmptyClipboard()
            u32.SetClipboardData(13, ctypes.c_void_p(h))
        finally:
            u32.CloseClipboard()

    # ---- windows --------------------------------------------------------
    def windows_list(self, visible_only: bool = True, with_title: bool = True) -> list[dict]:
        import ctypes
        from ctypes import wintypes
        user32 = self.user32
        out: list[dict] = []

        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, lparam):
            if visible_only and not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 2)
            user32.GetWindowTextW(hwnd, buf, length + 2)
            title = buf.value
            if with_title and not title:
                return True
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            out.append({
                "hwnd": int(hwnd),
                "title": title,
                "class": cls.value,
                "pid": int(pid.value),
                "x": rect.left, "y": rect.top,
                "width": rect.right - rect.left, "height": rect.bottom - rect.top,
                "minimized": bool(user32.IsIconic(hwnd)),
                "maximized": bool(user32.IsZoomed(hwnd)),
                "foreground": hwnd == user32.GetForegroundWindow(),
            })
            return True

        user32.EnumWindows(EnumWindowsProc(cb), 0)
        return out

    def window_get(self, hwnd: int) -> dict:
        for w in self.windows_list(visible_only=False):
            if w["hwnd"] == int(hwnd):
                return w
        from .errors import not_found
        raise not_found(f"Pencere bulunamadı: hwnd={hwnd}", "window_list ile geçerli hwnd al.")

    def window_focus(self, hwnd: int) -> bool:
        import ctypes
        user32 = self.user32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ok = bool(user32.SetForegroundWindow(hwnd))
        if not ok:
            # Alt-key trick and AttachThreadInput fallback
            try:
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                ok = bool(user32.SetForegroundWindow(hwnd))
            except Exception:
                pass
        return ok

    def window_state(self, hwnd: int, state: str) -> bool:
        user32 = self.user32
        states = {"minimize": 6, "min": 6, "maximize": 3, "max": 3, "restore": 9, "normal": 9, "hide": 0, "show": 5}
        cmd = states.get(state.strip().lower())
        if cmd is None:
            raise ValueError(f"Geçersiz pencere durumu: {state}")
        return bool(user32.ShowWindow(hwnd, cmd))

    def window_move_resize(self, hwnd: int, x: int, y: int, width: int, height: int) -> bool:
        return bool(self.user32.MoveWindow(hwnd, int(x), int(y), int(width), int(height), True))

    def close(self) -> None:
        return None


# --------------------------------------------------------------------------- #
# Headless backend (test / non-Windows)
# --------------------------------------------------------------------------- #
class HeadlessBackend:
    """Deterministic virtual 1920x1080 screen. Real input calls raise a ToolError
    unless the host was started with AGENT_MOCK_DESKTOP=1 (mock mode for dry runs)."""

    name = "headless"
    BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
    KEYEVENTF_KEYUP = 0x0002

    def __init__(self, allow_actions: bool = False):
        self.allow_actions = allow_actions
        self._pos = (0, 0)
        self._clipboard = ""
        self.events: list[dict] = []

    def _deny(self, what: str):
        if not self.allow_actions:
            from .errors import unsupported_platform
            raise unsupported_platform(what, "Windows gerekli. Mock deneme için AGENT_MOCK_DESKTOP=1 ile başlat.")

    def screens(self) -> list[dict]:
        return [{"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "work_x": 0, "work_y": 0,
                 "work_width": 1920, "work_height": 1040, "primary": True, "scale": 1.0, "mock": True}]

    def screenshot(self, bbox=None) -> Shot:
        from PIL import Image, ImageDraw
        x0, y0, x1, y1 = bbox if bbox else (0, 0, 1920, 1080)
        w, h = max(1, x1 - x0), max(1, y1 - y0)
        img = Image.new("RGB", (w, h), (24, 26, 32))
        d = ImageDraw.Draw(img)
        for i in range(0, w, 240):
            d.line([(i, 0), (i, h)], fill=(40, 44, 54))
        for j in range(0, h, 180):
            d.line([(0, j), (w, j)], fill=(40, 44, 54))
        d.rectangle([10, 10, 200, 40], fill=(60, 70, 90))
        d.text((18, 18), "pc-agent mock screen", fill=(220, 230, 240))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Shot(buf.getvalue(), w, h, (x0, y0, x1, y1))

    def mouse_position(self): return self._pos

    def mouse_move(self, x, y, duration_s=0.0):
        self._deny("mouse_move")
        self.events.append({"ev": "move", "x": x, "y": y})
        self._pos = (x, y)

    def mouse_click(self, x, y, button="left", clicks=1, interval_s=0.05):
        self._deny("mouse_click")
        self.events.append({"ev": "click", "x": x, "y": y, "button": button, "clicks": clicks})
        self._pos = (x, y)

    def mouse_scroll(self, dy, dx=0, x=None, y=None):
        self._deny("mouse_scroll")
        self.events.append({"ev": "scroll", "dy": dy, "dx": dx})

    def mouse_drag(self, x1, y1, x2, y2, button="left", duration_s=0.3):
        self._deny("mouse_drag")
        self.events.append({"ev": "drag", "from": [x1, y1], "to": [x2, y2], "button": button})
        self._pos = (x2, y2)

    def _vk_for(self, name: str) -> int:
        """Headless: modifier names map to pseudo key codes (only used for event logging)."""
        known = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
        n = str(name).strip().lower()
        if n in known:
            return known[n]
        if len(n) == 1:
            return ord(n.upper())
        raise ValueError(f"Bilinmeyen tuş adı: {name}")

    def key_down(self, vk: int) -> None:
        self._deny("key_down")
        self.events.append({"ev": "key_down", "vk": int(vk)})

    def key_up(self, vk: int) -> None:
        self._deny("key_up")
        self.events.append({"ev": "key_up", "vk": int(vk)})

    def key_combo(self, combo): self._deny("key_press"); self.events.append({"ev": "combo", "keys": combo})

    def type_text(self, text, per_char_s=0.0):
        self._deny("type_text"); self.events.append({"ev": "type", "text": text}); return len(text)

    def clipboard_get(self): return self._clipboard

    def clipboard_set(self, text):
        self._deny("clipboard_set")
        self._clipboard = text
        self.events.append({"ev": "clip", "text": text})

    def windows_list(self, visible_only=True, with_title=True):
        return [{"hwnd": 1001, "title": "Mock Notepad", "class": "Notepad", "pid": 4242, "x": 100, "y": 100,
                 "width": 800, "height": 600, "minimized": False, "maximized": False, "foreground": True, "mock": True}]

    def window_get(self, hwnd):
        wins = self.windows_list()
        for w in wins:
            if w["hwnd"] == int(hwnd):
                return w
        from .errors import not_found
        raise not_found(f"Pencere bulunamadı (mock): {hwnd}")

    def window_focus(self, hwnd): self._deny("window_focus"); return True
    def window_state(self, hwnd, state): self._deny("window_state"); return True
    def window_move_resize(self, hwnd, x, y, w, h): self._deny("window_resize"); return True

    def input_desktop(self):
        return {"available": True, "name": "MockDesktop", "locked": False, "reason": None, "mock": True}

    def close(self): return None


def create_backend(ctx):
    import os
    if ctx.platform.is_windows:
        return WindowsBackend()
    allow = os.environ.get("AGENT_MOCK_DESKTOP", "").lower() in ("1", "true", "yes")
    return HeadlessBackend(allow_actions=allow)
