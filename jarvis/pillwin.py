"""The wake pill, drawn natively.

A layered Win32 window with per-pixel alpha: the pill is a picture with soft, anti-aliased
edges and a faint shadow, and everything around it is truly transparent. No browser, no
window frame, no background rectangle. It never takes keyboard focus.

    PillModel   what to show and how big it should be (pure Python + Pillow, tested anywhere)
    NativePill  the window on Windows: its own thread, message loop and 30 fps animation
"""
from __future__ import annotations

import logging
import math
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

log = logging.getLogger("jarvis.pill")

ACTIVE = ("listening", "thinking", "speaking", "dictating")
BAR_COLOR = {"listening": (255, 255, 255), "thinking": (246, 181, 69), "speaking": (110, 231, 193),
             "dictating": (185, 165, 255), "flash": (255, 255, 255)}
FILL = (10, 10, 11, 255)
EDGE = (44, 46, 52, 255)
MARGIN = 14              # room around the pill for its shadow (logical px)
N_BARS = 11
SHAPE = [0.45 + 0.55 * math.sin(math.pi * (i + 0.5) / N_BARS) for i in range(N_BARS)]


def _font(size: float, bold: bool = False):
    names = (["seguisb.ttf", "segoeuib.ttf"] if bold else []) + ["segoeui.ttf", "DejaVuSans.ttf"]
    folders = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/dejavu")]
    for name in names:
        for folder in folders:
            if (folder / name).exists():
                return ImageFont.truetype(str(folder / name), max(8, int(round(size))))
    return ImageFont.load_default()


class PillModel:
    """State and drawing. All sizes are logical pixels times `scale` (the display's DPI factor)."""

    IDLE = (46, 9)
    IDLE_HOVER = (60, 12)
    BARS_ONLY = (112, 44)
    MAX_W = 560
    LINE_1, LINE_2 = 44, 64

    def __init__(self, scale: float = 1.0) -> None:
        self.scale = scale
        self.font = _font(13.5 * scale)
        self.state = "asleep"
        self.text = ""
        self.dim = False
        self.level = 0.0
        self.shown_level = 0.0
        self.idle_visible = True
        self.hover = False
        self.flash_until = 0.0
        self.settle_at = 0.0               # when to collapse back to idle after going quiet
        self.bars = [0.1] * N_BARS
        self.w, self.h = [v * scale for v in self.IDLE]
        self.alpha = 0.0
        self.lock = threading.Lock()

    # ---- inputs (any thread)
    def set_state(self, state: str) -> None:
        with self.lock:
            was_awake = self.awake
            self.state = state
            if state in ACTIVE:
                self.settle_at = 0.0
                self.flash_until = 0.0
                if not was_awake and state == "listening":
                    self.text = ""             # a new turn starts clean
                if state == "dictating":
                    self.text, self.dim = "Dictating. Say \u201cstop dictation\u201d to finish.", True
            elif was_awake:
                self.settle_at = time.monotonic() + 1.8     # leave the last words readable for a moment

    def set_text(self, text: str, dim: bool = False) -> None:
        with self.lock:
            self.text = " ".join((text or "").split())
            self.dim = dim

    def flash(self, text: str, seconds: float = 3.0) -> None:
        with self.lock:
            self.text, self.dim = " ".join(text.split()), False
            self.flash_until = time.monotonic() + seconds

    # ---- derived
    @property
    def awake(self) -> bool:
        return self.state in ACTIVE or time.monotonic() < self.flash_until or \
            (self.settle_at and time.monotonic() < self.settle_at)

    def _lines(self, max_text_w: float) -> list[str]:
        """Wrap the text into at most two lines that fit, with an ellipsis if it is longer."""
        words, lines, current = self.text.split(), [], ""
        for word in words:
            trial = (current + " " + word).strip()
            if self.font.getlength(trial) <= max_text_w or not current:
                current = trial
            else:
                lines.append(current)
                current = word
                if len(lines) == 2:
                    break
        if current and len(lines) < 2:
            lines.append(current)
        if len(lines) == 2 and " ".join(lines) != " ".join(words):
            last = lines[1]
            while last and self.font.getlength(last + "\u2026") > max_text_w:
                last = last[:-1]
            lines[1] = last.rstrip() + "\u2026"
        for n, line in enumerate(lines):            # a single over-long word
            while self.font.getlength(line) > max_text_w and len(line) > 1:
                line = line[:-2] + "\u2026"
            lines[n] = line
        return lines

    def _layout(self):
        s = self.scale
        bars_w = (N_BARS * 3 + (N_BARS - 1) * 3) * s
        pad_l, gap, pad_r = 16 * s, 12 * s, 18 * s
        if not self.awake:
            size = self.IDLE_HOVER if self.hover else self.IDLE
            return size[0] * s, size[1] * s, [], bars_w, pad_l, gap
        if not self.text:
            return self.BARS_ONLY[0] * s, self.BARS_ONLY[1] * s, [], bars_w, pad_l, gap
        max_text = self.MAX_W * s - pad_l - bars_w - gap - pad_r
        lines = self._lines(max_text)
        text_w = max(self.font.getlength(line) for line in lines)
        w = pad_l + bars_w + gap + text_w + pad_r
        h = (self.LINE_2 if len(lines) > 1 else self.LINE_1) * s
        return w, h, lines, bars_w, pad_l, gap

    def target(self) -> tuple[float, float]:
        w, h, *_ = self._layout()
        return w, h

    def visible(self) -> bool:
        return self.awake or self.idle_visible

    # ---- one animation frame
    def frame(self, t: float) -> Image.Image:
        """Advance the animation and return the full window image (pill plus shadow margin)."""
        with self.lock:
            if self.settle_at and time.monotonic() >= self.settle_at and self.state not in ACTIVE:
                self.settle_at = 0.0
                self.text = ""
            w_target, h_target, lines, bars_w, pad_l, gap = self._layout()
            self.w += (w_target - self.w) * 0.32
            self.h += (h_target - self.h) * 0.32
            if abs(self.w - w_target) < 0.6:
                self.w = w_target
            if abs(self.h - h_target) < 0.6:
                self.h = h_target
            want_alpha = 1.0 if self.awake else (0.72 if self.idle_visible else 0.0)
            self.alpha += (want_alpha - self.alpha) * 0.25
            if abs(self.alpha - want_alpha) < 0.02:
                self.alpha = want_alpha
            self.shown_level += (self.level - self.shown_level) * 0.35
            state = self.state if self.state in ACTIVE else ("flash" if self.awake else "asleep")
            text, dim = list(lines), self.dim

        s = self.scale
        m = int(MARGIN * s)
        W, H = int(round(self.w)) + 2 * m, int(round(self.h)) + 2 * m
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        pw, ph = int(round(self.w)), int(round(self.h))
        box = (m, m, m + pw - 1, m + ph - 1)
        radius = min(ph / 2, 22 * s)

        if self.awake or self.alpha > 0.5:          # soft shadow under the awake pill
            shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(shadow).rounded_rectangle((box[0], box[1] + 3 * s, box[2], box[3] + 3 * s),
                                                     radius=radius, fill=(0, 0, 0, 110))
            img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(6 * s)))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle(box, radius=radius, fill=FILL, outline=EDGE, width=max(1, int(s)))

        if not self.awake:                          # idle: a small dash in the middle
            dash_w, dash_h = (22 if self.hover else 16) * s, max(2, 2 * s)
            cx, cy = m + pw / 2, m + ph / 2
            draw.rounded_rectangle((cx - dash_w / 2, cy - dash_h / 2, cx + dash_w / 2, cy + dash_h / 2),
                                   radius=dash_h / 2, fill=(125, 127, 133, 255))
            return img

        # bars
        level = min(1.0, self.shown_level * 2.6)
        for i in range(N_BARS):
            if state in ("listening", "dictating"):
                wobble = 0.55 + 0.45 * math.sin(t * 11 + i * 1.9) * math.sin(t * 7.3 + i)
                want = 0.1 + level * SHAPE[i] * wobble
            elif state == "thinking":
                want = 0.16 + 0.62 * max(0.0, math.sin(t * 5.2 - i * 0.62)) ** 2
            elif state == "speaking":
                want = 0.2 + 0.6 * SHAPE[i] * abs(math.sin(t * 6.4 + i * 0.8))
            else:
                want = 0.12 + 0.1 * SHAPE[i]
            self.bars[i] += (want - self.bars[i]) * 0.4
        color = BAR_COLOR.get(state, (255, 255, 255))
        bar_h_max = min(26 * s, ph - 14 * s)
        x0 = m + pad_l if text else m + (pw - bars_w) / 2
        cy = m + ph / 2
        for i, v in enumerate(self.bars):
            bh = max(3 * s, 3 * s + v * (bar_h_max - 3 * s))
            x = x0 + i * 6 * s
            draw.rounded_rectangle((x, cy - bh / 2, x + 3 * s - 1, cy + bh / 2), radius=1.5 * s, fill=color + (255,))

        # text
        if text:
            tx = x0 + bars_w + gap
            line_h = 17.5 * s
            top = cy - line_h * len(text) / 2
            fill = (165, 168, 176, 255) if dim else (255, 255, 255, 255)
            for n, line in enumerate(text):
                draw.text((tx, top + n * line_h + line_h / 2), line, font=self.font, fill=fill, anchor="lm")
        return img


# ------------------------------------------------------------------- Windows
class NativePill:
    """Runs the pill window on its own thread. All public methods are safe to call from anywhere."""

    def __init__(self, on_click=None) -> None:
        if sys.platform != "win32":
            raise OSError("the native pill needs Windows")
        self.on_click = on_click or (lambda: None)
        self.model: PillModel | None = None
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._hwnd = None
        self._thread = threading.Thread(target=self._run, name="pill", daemon=True)

    def start(self, timeout: float = 5.0) -> "NativePill":
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("the pill window did not start")
        if self._error is not None:
            raise self._error
        return self

    # ---- inputs
    def set_state(self, state: str) -> None:
        self.model.set_state(state)

    def set_text(self, text: str, dim: bool = False) -> None:
        self.model.set_text(text, dim)

    def set_level(self, level: float) -> None:
        self.model.level = max(0.0, min(1.0, float(level)))

    def flash(self, text: str, seconds: float = 3.0) -> None:
        self.model.flash(text, seconds)

    def set_idle_visible(self, visible: bool) -> None:
        self.model.idle_visible = bool(visible)

    def close(self) -> None:
        if self._hwnd:
            import ctypes
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(self._hwnd), 0x0010, 0, 0)   # WM_CLOSE

    # ---- window thread
    def _run(self) -> None:
        try:
            self._create()
        except Exception as e:
            log.exception("could not create the pill window")
            self._error = e
            self._ready.set()
            return
        self._ready.set()
        import ctypes
        from ctypes import wintypes
        msg = wintypes.MSG()
        user32 = ctypes.windll.user32
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _create(self) -> None:
        import ctypes
        from ctypes import wintypes
        user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                        ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
                        ("hIconSm", ctypes.c_void_p)]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                        ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                        ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                        ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

        class TRACKMOUSEEVENT(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
                        ("hwndTrack", ctypes.c_void_p), ("dwHoverTime", ctypes.c_uint32)]

        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = LRESULT
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                               ctypes.c_uint32]
        user32.TrackMouseEvent.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        try:
            scale = user32.GetDpiForSystem() / 96.0
        except Exception:
            scale = 1.0
        self.model = PillModel(scale)
        self._t0 = time.monotonic()
        self._shown = False
        self._tracking = False
        self._drawn_key = None

        def place(img: Image.Image, alpha: float) -> None:
            import numpy as np
            area = wintypes.RECT()
            user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)        # work area (above the taskbar)
            w, h = img.size
            x = area.left + (area.right - area.left - w) // 2
            y = area.bottom - h - int(2 * scale)
            data = np.asarray(img, dtype=np.uint16)
            a = data[..., 3:4]
            rgb = (data[..., :3] * a // 255).astype(np.uint8)                     # premultiplied alpha
            bgra = np.concatenate([rgb[..., ::-1], data[..., 3:4].astype(np.uint8)], axis=2)
            raw = np.ascontiguousarray(bgra).tobytes()
            header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            screen = user32.GetDC(None)
            mem = gdi32.CreateCompatibleDC(screen)
            bits = ctypes.c_void_p()
            bitmap = gdi32.CreateDIBSection(mem, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
            try:
                ctypes.memmove(bits, raw, len(raw))
                old = gdi32.SelectObject(mem, bitmap)
                blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha * 255))), 1)          # AC_SRC_ALPHA
                user32.UpdateLayeredWindow(self._hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                           ctypes.byref(wintypes.SIZE(w, h)), mem,
                                           ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), 2)
                gdi32.SelectObject(mem, old)
            finally:
                gdi32.DeleteObject(bitmap)
                gdi32.DeleteDC(mem)
                user32.ReleaseDC(None, screen)

        def tick() -> None:
            model = self.model
            if not model.visible() and model.alpha <= 0.01:
                if self._shown:
                    user32.ShowWindow(self._hwnd, 0)                                # SW_HIDE
                    self._shown = False
                return
            moving = model.awake or abs(model.w - model.target()[0]) > 0.5 or abs(model.h - model.target()[1]) > 0.5 \
                or abs(model.alpha - (1.0 if model.awake else 0.72 if model.idle_visible else 0.0)) > 0.02
            key = (round(model.w), round(model.h), round(model.alpha, 2), model.hover)
            if not moving and key == self._drawn_key and self._shown:
                return                                                              # idle and unchanged: nothing to do
            img = model.frame(time.monotonic() - self._t0)
            place(img, model.alpha)
            self._drawn_key = key
            if not self._shown:
                user32.ShowWindow(self._hwnd, 4)                                    # SW_SHOWNOACTIVATE
                self._shown = True

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == 0x0113:                                                   # WM_TIMER
                    tick()
                    return 0
                if msg == 0x0021:                                                   # WM_MOUSEACTIVATE
                    return 3                                                        # MA_NOACTIVATE
                if msg == 0x0202:                                                   # WM_LBUTTONUP
                    threading.Thread(target=self.on_click, daemon=True).start()
                    return 0
                if msg == 0x0200:                                                   # WM_MOUSEMOVE
                    if not self._tracking:
                        tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), 0x2, hwnd, 0)   # TME_LEAVE
                        user32.TrackMouseEvent(ctypes.byref(tme))
                        self._tracking = True
                        self.model.hover = True
                    return 0
                if msg == 0x02A3:                                                   # WM_MOUSELEAVE
                    self._tracking = False
                    self.model.hover = False
                    return 0
                if msg == 0x0002:                                                   # WM_DESTROY
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                log.exception("pill window error")
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(wndproc)                                            # keep a reference
        hinstance = kernel32.GetModuleHandleW(None)
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        hand = user32.LoadCursorW(None, ctypes.c_void_p(32649))                    # IDC_HAND
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._wndproc, 0, 0, hinstance, None, hand,
                          None, None, "JarvisPill", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        ex_style = 0x00080000 | 0x00000008 | 0x00000080 | 0x08000000   # LAYERED | TOPMOST | TOOLWINDOW | NOACTIVATE
        self._hwnd = user32.CreateWindowExW(ex_style, "JarvisPill", "Jarvis pill", 0x80000000,      # WS_POPUP
                                            0, 0, 10, 10, None, None, hinstance, None)
        if not self._hwnd:
            raise OSError(f"CreateWindowEx failed ({ctypes.get_last_error() or kernel32.GetLastError()})")
        user32.SetTimer(self._hwnd, 1, 33, None)                                    # about 30 frames a second
