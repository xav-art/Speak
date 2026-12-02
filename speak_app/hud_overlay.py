"""
Native Win32 floating Wispr-Flow-style HUD capsule overlay for Speak V2.
- Pure ctypes + Pillow UpdateLayeredWindow with per-pixel alpha and 2x supersampling.
- WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED:
  NEVER steals keyboard focus from Outlook, Word, Teams, VS Code, Chrome, or terminals.
- Multi-monitor & per-monitor DPI aware: follows the active foreground monitor.
- XWSpace dark cosmic tokens: #161C21 obsidian fill, #3D4A55 hairline border,
  #E0A07A lunar copper recording accent, #124E66 teal processing accent,
  #7CC4B0 aqua success, #F0899A rose error, #EEF1EE crisp text.
"""

import ctypes
import ctypes.wintypes as wintypes
import functools
import math
import os
import threading
import time

from PIL import Image, ImageDraw, ImageFont

from .paths import LRESULT, POINT, WNDCLASSEXW, WNDPROC, _kernel32, _user32, log

_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOACTIVATE = 0x0010
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040

WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_MOUSEMOVE = 0x0200
WM_MOUSELEAVE = 0x02A3
WM_SETCURSOR = 0x0020
WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
HTCLIENT = 1
IDC_HAND = 32649
IDC_ARROW = 32512
TME_LEAVE = 0x00000002

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
MONITOR_DEFAULTTONEAREST = 2


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte), ("AlphaFormat", ctypes.c_byte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD),
    ]


_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = LRESULT
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
_user32.UpdateLayeredWindow.restype = wintypes.BOOL
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
_user32.LoadCursorW.restype = wintypes.HANDLE
_user32.SetCursor.argtypes = [wintypes.HANDLE]
_user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
_user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

# XWSpace dark cosmic palette (RGBA)
COL_BG = (22, 28, 33, 242)          # --canvas-surface #161C21
COL_RAISED = (46, 57, 68, 245)      # --palette-slate #2E3944
COL_BORDER = (61, 74, 85, 255)      # --line-hairline #3D4A55
COL_COPPER = (224, 160, 122, 255)   # --palette-copper #E0A07A
COL_TEAL = (24, 96, 128, 255)       # --palette-teal-light #186080
COL_INFO = (140, 195, 217, 255)     # --status-info #8CC3D9
COL_SUCCESS = (124, 196, 176, 255)  # --status-success #7CC4B0
COL_DANGER = (240, 137, 154, 255)   # --status-danger #F0899A
COL_TEXT = (238, 241, 238, 255)     # --text-primary #EEF1EE
COL_MUTED = (154, 175, 179, 255)    # --text-muted #9AAFB3


@functools.lru_cache(maxsize=32)
def _load_font(size, bold=False, mono=False):
    candidates = []
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if mono:
        candidates = ["consola.ttf", "lucon.ttf", "cour.ttf"]
    elif bold:
        candidates = ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"]
    else:
        candidates = ["segoeui.ttf", "arial.ttf"]
    for fn in candidates:
        p = os.path.join(win_fonts, fn)
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_hud_image(state, bars, elapsed_s=0.0, label="", sublabel="", hovered=False, phase=0.0, scale=1.0):
    """Render an anti-aliased RGBA Pillow image of the floating HUD capsule.
    Pure function (unit testable without creating a window)."""
    ss = 2  # 2x supersampling for crisp curves and waveform bars
    s = scale * ss

    if state == "idle":
        # Wispr-style whisper-thin resting capsule; expands subtly on hover
        w_log = 132 if hovered else 66
        h_log = 28 if hovered else 10
        W, H = int(w_log * s), int(h_log * s)
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = int(1.5 * s)
        r = (H - 2 * pad) // 2
        fill = (22, 28, 33, 230) if hovered else (22, 28, 33, 185)
        border = COL_COPPER if hovered else (116, 141, 146, 175)
        d.rounded_rectangle([pad, pad, W - pad, H - pad], radius=r, fill=fill, outline=border, width=max(1, int(1.2 * s)))
        if hovered:
            # Small copper indicator + "Speak"
            dot_r = int(3.5 * s)
            cx = int(16 * s)
            cy = H // 2
            d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=COL_COPPER)
            font = _load_font(int(11 * s), bold=True)
            text = label or "Tap to speak"
            d.text((int(27 * s), H // 2), text, fill=COL_TEXT, font=font, anchor="lm")
        return img.resize((int(w_log * scale), int(h_log * scale)), Image.Resampling.LANCZOS)

    if state in ("recording", "command"):
        w_log, h_log = 288, 48
        W, H = int(w_log * s), int(h_log * s)
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = int(2 * s)
        r = (H - 2 * pad) // 2
        accent = COL_INFO if state == "command" else COL_COPPER
        d.rounded_rectangle([pad, pad, W - pad, H - pad], radius=r, fill=COL_BG, outline=accent, width=max(1, int(1.4 * s)))

        # Pulsing live indicator dot
        pulse = 0.72 + 0.28 * math.sin(phase * 5.0)
        dot_col = (accent[0], accent[1], accent[2], int(255 * pulse))
        dot_r = int(4.2 * s)
        cx, cy = int(22 * s), H // 2
        d.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=dot_col)

        # 18-bar smooth live audio spectrum
        n_bars = 18
        bar_w = int(3.0 * s)
        gap = int(3.2 * s)
        start_x = int(38 * s)
        max_h = int(24 * s)
        min_h = int(3.5 * s)
        vals = list(bars[:n_bars]) if bars else [0.08] * n_bars
        while len(vals) < n_bars:
            vals.append(0.08)
        for i, v in enumerate(vals):
            # Subtle idle floor wave so capsule feels alive even between words
            floor = 0.08 + 0.05 * math.sin(phase * 4.0 + i * 0.45)
            amp = max(floor, min(1.0, float(v)))
            bh = int(min_h + (max_h - min_h) * amp)
            bx = start_x + i * (bar_w + gap)
            by0 = cy - bh // 2
            by1 = cy + bh // 2
            col = accent if amp > 0.32 else COL_TEXT
            d.rounded_rectangle([bx, by0, bx + bar_w, by1], radius=max(1, bar_w // 2), fill=col)

        # Elapsed timer (mono tabular)
        mins = int(elapsed_s) // 60
        secs = int(elapsed_s) % 60
        timer_str = f"{mins}:{secs:02d}"
        font_mono = _load_font(int(12 * s), mono=True)
        d.text((int(164 * s), cy), timer_str, fill=COL_TEXT, font=font_mono, anchor="lm")

        # Mode / style tag pill
        badge_text = (label or ("CMD" if state == "command" else "REC"))[:9]
        font_tag = _load_font(int(10 * s), bold=True)
        d.rounded_rectangle([int(204 * s), int(13 * s), int(252 * s), int(35 * s)], radius=int(11 * s), fill=COL_RAISED)
        d.text((int(228 * s), cy), badge_text, fill=COL_MUTED, font=font_tag, anchor="mm")

        # Cancel X circle on the right edge
        x_cx = int(268 * s)
        x_r = int(10 * s)
        d.ellipse([x_cx - x_r, cy - x_r, x_cx + x_r, cy + x_r], fill=COL_RAISED)
        arm = int(3.5 * s)
        lw = max(1, int(1.5 * s))
        d.line([(x_cx - arm, cy - arm), (x_cx + arm, cy + arm)], fill=COL_MUTED, width=lw)
        d.line([(x_cx - arm, cy + arm), (x_cx + arm, cy - arm)], fill=COL_MUTED, width=lw)

        return img.resize((int(w_log * scale), int(h_log * scale)), Image.Resampling.LANCZOS)

    if state == "processing":
        w_log, h_log = 224, 42
        W, H = int(w_log * s), int(h_log * s)
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = int(2 * s)
        r = (H - 2 * pad) // 2
        d.rounded_rectangle([pad, pad, W - pad, H - pad], radius=r, fill=COL_BG, outline=COL_TEAL, width=max(1, int(1.4 * s)))
        cy = H // 2
        # Three travelling orbital dots
        for i in range(3):
            a = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(phase * 6.5 - i * 1.1))
            col = (COL_INFO[0], COL_INFO[1], COL_INFO[2], int(255 * a))
            dx = int((24 + i * 11) * s)
            dr = int(3.2 * s)
            d.ellipse([dx - dr, cy - dr, dx + dr, cy + dr], fill=col)
        font = _load_font(int(12 * s), bold=True)
        d.text((int(62 * s), cy), label or "Transcribing", fill=COL_TEXT, font=font, anchor="lm")
        return img.resize((int(w_log * scale), int(h_log * scale)), Image.Resampling.LANCZOS)

    # Toast states: success / error / info
    text = label or "Done"
    w_log = max(176, min(360, 56 + len(text) * 7 + (len(sublabel) * 6 if sublabel else 0)))
    h_log = 40
    W, H = int(w_log * s), int(h_log * s)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(2 * s)
    r = (H - 2 * pad) // 2
    tone = COL_SUCCESS if state == "success" else (COL_DANGER if state == "error" else COL_INFO)
    d.rounded_rectangle([pad, pad, W - pad, H - pad], radius=r, fill=COL_BG, outline=tone, width=max(1, int(1.3 * s)))
    cy = H // 2
    dot_r = int(4 * s)
    d.ellipse([int(18 * s) - dot_r, cy - dot_r, int(18 * s) + dot_r, cy + dot_r], fill=tone)
    font = _load_font(int(12 * s), bold=True)
    d.text((int(30 * s), cy), text, fill=COL_TEXT, font=font, anchor="lm")
    if sublabel:
        font_m = _load_font(int(11 * s), mono=True)
        d.text((W - int(16 * s), cy), sublabel, fill=COL_MUTED, font=font_m, anchor="rm")
    return img.resize((int(w_log * scale), int(h_log * scale)), Image.Resampling.LANCZOS)


class FloatingHUD:
    """Thread-safe native Win32 floating HUD capsule running on its own UI thread."""

    CLASS_NAME = "SpeakV2FloatingHUD"

    def __init__(self, config, on_click_toggle=None, on_click_cancel=None, on_right_click=None):
        self.config = config
        self.on_click_toggle = on_click_toggle
        self.on_click_cancel = on_click_cancel
        self.on_right_click = on_right_click

        self._lock = threading.Lock()
        self._state = "idle"
        self._bars = [0.05] * 18
        self._elapsed_s = 0.0
        self._label = ""
        self._sublabel = ""
        self._toast_until = 0.0
        self._hovered = False
        self._tracking_mouse = False
        self._visible = False
        self._last_size = (0, 0)
        self._running = False
        self._hwnd = None
        self._instance = None
        self._wndproc = WNDPROC(self._window_proc)
        self._thread = None
        self._dirty = True

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="speakv2-hud", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def set_state(self, state, label="", sublabel="", toast_seconds=0.0):
        with self._lock:
            self._state = state
            self._label = label
            self._sublabel = sublabel
            self._toast_until = (time.monotonic() + toast_seconds) if toast_seconds > 0 else 0.0
            if state == "idle":
                self._bars = [0.05] * 18
                self._elapsed_s = 0.0
            self._dirty = True

    def update_levels(self, bars, elapsed_s):
        with self._lock:
            self._bars = list(bars)
            self._elapsed_s = float(elapsed_s)
            self._dirty = True

    def _active_monitor_work_area(self):
        fg = _user32.GetForegroundWindow()
        hmon = _user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if hmon and _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return mi.rcWork
        return RECT(0, 0, 1920, 1040)

    def _window_proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_NCHITTEST:
                return HTCLIENT
            if msg == WM_SETCURSOR:
                _user32.SetCursor(_user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND)))
                return 1
            if msg == WM_MOUSEMOVE:
                if not self._tracking_mouse:
                    tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                    _user32.TrackMouseEvent(ctypes.byref(tme))
                    self._tracking_mouse = True
                with self._lock:
                    if not self._hovered:
                        self._hovered = True
                        self._dirty = True
                return 0
            if msg == WM_MOUSELEAVE:
                self._tracking_mouse = False
                with self._lock:
                    if self._hovered:
                        self._hovered = False
                        self._dirty = True
                return 0
            if msg == WM_LBUTTONUP:
                x = ctypes.c_short(lparam & 0xFFFF).value
                with self._lock:
                    st = self._state
                    w = self._last_size[0]
                if st in ("recording", "command"):
                    # Right 36px is the cancel X button; elsewhere stops and inserts
                    if w > 0 and x >= w - 40:
                        if self.on_click_cancel:
                            threading.Thread(target=self.on_click_cancel, daemon=True).start()
                    elif self.on_click_toggle:
                        threading.Thread(target=self.on_click_toggle, daemon=True).start()
                elif st == "idle":
                    if self.on_click_toggle:
                        threading.Thread(target=self.on_click_toggle, daemon=True).start()
                return 0
            if msg == WM_RBUTTONUP:
                if self.on_right_click:
                    threading.Thread(target=self.on_right_click, daemon=True).start()
                return 0
        except Exception:
            pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _push_image(self, img):
        if not self._hwnd:
            return
        w, h = img.size
        # Premultiply alpha + convert RGBA -> BGRA for Windows UpdateLayeredWindow
        rgba = img.convert("RGBA")
        r, g, b, a = rgba.split()
        raw_bgra = Image.merge("RGBA", (b, g, r, a)).tobytes()
        # Premultiply bytes quickly via numpy
        import numpy as np
        arr = np.frombuffer(raw_bgra, dtype=np.uint8).reshape((h, w, 4)).copy()
        alpha = arr[..., 3:4].astype(np.uint16)
        arr[..., :3] = ((arr[..., :3].astype(np.uint16) * alpha + 127) // 255).astype(np.uint8)
        # Flip vertically for bottom-up DIB (or use negative height for top-down DIB)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        hdc_screen = _user32.GetDC(None)
        hdc_mem = _gdi32.CreateCompatibleDC(hdc_screen)
        bits_ptr = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        if not hbmp:
            _gdi32.DeleteDC(hdc_mem)
            _user32.ReleaseDC(None, hdc_screen)
            return
        try:
            ctypes.memmove(bits_ptr.value, arr.ctypes.data, w * h * 4)
            old_bmp = _gdi32.SelectObject(hdc_mem, hbmp)
            work = self._active_monitor_work_area()
            pos_x = work.left + (work.right - work.left - w) // 2
            if self.config.get("hud_position", "bottom") == "top":
                pos_y = work.top + 16
            else:
                pos_y = work.bottom - h - 14
            pt_dst = POINT(pos_x, pos_y)
            pt_src = POINT(0, 0)
            sz = SIZE(w, h)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            _user32.UpdateLayeredWindow(
                self._hwnd, hdc_screen, ctypes.byref(pt_dst), ctypes.byref(sz),
                hdc_mem, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA,
            )
            _gdi32.SelectObject(hdc_mem, old_bmp)
            self._last_size = (w, h)
            if not self._visible:
                _user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
                _user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                self._visible = True
        finally:
            _gdi32.DeleteObject(hbmp)
            _gdi32.DeleteDC(hdc_mem)
            _user32.ReleaseDC(None, hdc_screen)

    def _hide(self):
        if self._hwnd and self._visible:
            _user32.ShowWindow(self._hwnd, SW_HIDE)
            self._visible = False

    def _run_loop(self):
        try:
            # Per-monitor DPI awareness on the HUD thread
            try:
                set_ctx = _user32.SetThreadDpiAwarenessContext
                set_ctx.argtypes = [ctypes.c_void_p]
                set_ctx.restype = ctypes.c_void_p
                set_ctx(ctypes.c_void_p(-4))
            except Exception:
                pass

            inst = self._instance = _kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = inst
            wc.lpszClassName = self.CLASS_NAME
            _user32.RegisterClassExW(ctypes.byref(wc))

            ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            self._hwnd = _user32.CreateWindowExW(
                ex_style, self.CLASS_NAME, "Speak V2 HUD", WS_POPUP,
                0, 0, 10, 10, None, None, inst, None,
            )
            if not self._hwnd:
                log("[HUD] Could not create floating overlay window.", level="warning")
                return

            msg = wintypes.MSG()
            t0 = time.monotonic()
            last_draw = 0.0
            while self._running:
                while _user32.PeekMessageW(ctypes.byref(msg), self._hwnd, 0, 0, 1):
                    _user32.TranslateMessage(ctypes.byref(msg))
                    _user32.DispatchMessageW(ctypes.byref(msg))

                now = time.monotonic()
                with self._lock:
                    if self._toast_until and now >= self._toast_until:
                        self._state = "idle"
                        self._label = ""
                        self._sublabel = ""
                        self._toast_until = 0.0
                        self._dirty = True
                    st = self._state
                    bars = list(self._bars)
                    elapsed_s = self._elapsed_s
                    label = self._label
                    sublabel = self._sublabel
                    hovered = self._hovered
                    dirty = self._dirty
                    self._dirty = False

                enabled = bool(self.config.get("hud_enabled", True))
                show_idle = bool(self.config.get("hud_idle_bar", True))
                if not enabled or (st == "idle" and not show_idle):
                    self._hide()
                    time.sleep(0.05)
                    continue

                animate = st in ("recording", "command", "processing")
                interval = 0.028 if animate else 0.14
                if dirty or (animate and (now - last_draw) >= interval):
                    phase = now - t0
                    img = render_hud_image(
                        st, bars, elapsed_s=elapsed_s, label=label,
                        sublabel=sublabel, hovered=hovered, phase=phase, scale=1.0,
                    )
                    self._push_image(img)
                    last_draw = now
                # Sleep longer when completely idle (~16 Hz vs 62 Hz) for near-zero background CPU
                time.sleep(0.020 if animate else 0.060)
        except Exception as e:
            log(f"[HUD] Overlay stopped: {e}", level="warning")
        finally:
            if self._hwnd:
                try:
                    _user32.DestroyWindow(self._hwnd)
                    _user32.UnregisterClassW(self.CLASS_NAME, self._instance)
                except Exception:
                    pass
                self._hwnd = None
