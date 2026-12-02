"""
System tray icon and icon asset generator for Speak V2.
Pure Win32 via ctypes, zero extra dependencies.
Generates crisp XWSpace Moonrise + acoustic pulse icon assets on first run.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import threading

import numpy as np
from PIL import Image, ImageDraw

from .paths import ASSETS_DIR, LRESULT, POINT, WNDCLASSEXW, WNDPROC, _kernel32, _user32, log

_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
TRAY_MESSAGE = WM_APP + 2
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80

CMD_DICTATION = 1
CMD_COMMAND = 2
CMD_MEETING = 3
CMD_ENGINE = 4
CMD_STUDIO = 5
CMD_QUIT = 6


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP),
    ]


_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
    wintypes.HINSTANCE, wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = LRESULT
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
_user32.RegisterWindowMessageW.restype = wintypes.UINT
_user32.LoadImageW.argtypes = [
    wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
_user32.LoadImageW.restype = wintypes.HANDLE
_user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
_user32.CreateIconIndirect.restype = wintypes.HICON
_user32.DestroyIcon.argtypes = [wintypes.HICON]
_user32.CreatePopupMenu.restype = wintypes.HMENU
_user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
_user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.LPVOID,
]
_user32.TrackPopupMenu.restype = wintypes.BOOL
_user32.DestroyMenu.argtypes = [wintypes.HMENU]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL
_gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
_gdi32.CreateBitmap.restype = wintypes.HBITMAP
_gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE


def ensure_app_icons():
    """Generate crisp XWSpace-styled Speak PNG and multi-size ICO assets if missing."""
    os.makedirs(ASSETS_DIR, exist_ok=True)
    ico_path = os.path.join(ASSETS_DIR, "speak.ico")
    png_path = os.path.join(ASSETS_DIR, "speak.png")
    if os.path.isfile(ico_path) and os.path.isfile(png_path):
        return ico_path

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Obsidian rounded square tile (#212A31) with hairline (#3D4A55)
    d.rounded_rectangle([8, 8, size - 8, size - 8], radius=44, fill=(33, 42, 49, 255), outline=(61, 74, 85, 255), width=6)
    # 5 crisp voice waveform bars in lunar light + central copper peak
    bar_specs = [
        (56, 76, (211, 217, 212, 255)),
        (92, 128, (211, 217, 212, 255)),
        (128, 168, (224, 160, 122, 255)),  # copper focal bar
        (164, 118, (211, 217, 212, 255)),
        (200, 68, (140, 195, 217, 255)),   # info teal bar
    ]
    bw = 18
    for cx, bh, col in bar_specs:
        y0 = (size - bh) // 2
        y1 = y0 + bh
        d.rounded_rectangle([cx - bw // 2, y0, cx + bw // 2, y1], radius=bw // 2, fill=col)

    img.save(png_path, format="PNG")
    img.save(ico_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico_path


STATES = {
    "idle": ("Speak - ready", None),
    "recording": ("Speak - listening", (122, 160, 224, 255)),   # BGRA copper #E0A07A
    "command": ("Speak - voice command", (217, 195, 140, 255)), # BGRA info #8CC3D9
    "working": ("Speak - transcribing", (176, 196, 124, 255)),  # BGRA aqua #7CC4B0
    "meeting": ("Speak - recording meeting", (154, 137, 240, 255)),  # BGRA rose #F0899A
}


def small_icon_size():
    try:
        set_ctx = _user32.SetThreadDpiAwarenessContext
        set_ctx.argtypes = [ctypes.c_void_p]
        set_ctx.restype = ctypes.c_void_p
        old = set_ctx(ctypes.c_void_p(-4))
        try:
            return _user32.GetSystemMetrics(49) or 16
        finally:
            if old:
                set_ctx(ctypes.c_void_p(old))
    except Exception:
        return _user32.GetSystemMetrics(49) or 16


def dot_pixels(size, bgra):
    y, x = np.mgrid[0:size, 0:size] + 0.5
    r = size / 2 - 1
    distance = np.hypot(x - size / 2, y - size / 2)
    alpha = np.clip(r + 0.5 - distance, 0.0, 1.0)
    out = np.zeros((size, size, 4), np.uint8)
    out[..., :3] = np.where(alpha[..., None] > 0, np.array(bgra[:3], np.uint8), 0)
    out[..., 3] = (bgra[3] * alpha).astype(np.uint8)
    return out


def _make_dot_icon(bgra, size=16):
    pixels = np.ascontiguousarray(dot_pixels(size, bgra))
    color = _gdi32.CreateBitmap(size, size, 1, 32, pixels.ctypes.data)
    stride = (size + 15) // 16 * 2
    mask = _gdi32.CreateBitmap(size, size, 1, 1, (ctypes.c_ubyte * (stride * size))())
    info = ICONINFO(True, 0, 0, mask, color)
    icon = _user32.CreateIconIndirect(ctypes.byref(info))
    _gdi32.DeleteObject(color)
    _gdi32.DeleteObject(mask)
    return icon


class TrayIcon:
    """Notification-area icon for Speak."""

    CLASS_NAME = "SpeakTrayWindow"

    def __init__(self, actions):
        self.actions = actions
        self.hwnd = None
        self.icons = {}
        self.state = "idle"
        self._wndproc = WNDPROC(self._window_proc)
        self._taskbar_created = 0
        self._lock = threading.Lock()
        self._instance = None

    def create(self):
        try:
            ico_path = ensure_app_icons()
            inst = self._instance = _kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = inst
            wc.lpszClassName = self.CLASS_NAME
            _user32.RegisterClassExW(ctypes.byref(wc))
            self.hwnd = _user32.CreateWindowExW(
                0, self.CLASS_NAME, "Speak", 0, 0, 0, 0, 0, None, None, inst, None
            )
            if not self.hwnd:
                raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
            self._taskbar_created = _user32.RegisterWindowMessageW("TaskbarCreated")
            size = small_icon_size()
            self.icons["idle"] = _user32.LoadImageW(None, ico_path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
            for name, (_, color) in STATES.items():
                if color is not None:
                    self.icons[name] = _make_dot_icon(color, size)
            self._notify(NIM_ADD)
            return True
        except Exception as e:
            log(f"[Tray] Could not create tray icon ({e}).", level="warning")
            self.destroy()
            return False

    def _data(self):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd, data.uID = self.hwnd, 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = TRAY_MESSAGE
        data.hIcon = self.icons.get(self.state) or self.icons.get("idle")
        data.szTip = STATES[self.state][0][:127]
        return data

    def _notify(self, action):
        if not self.hwnd:
            return False
        data = self._data()
        return bool(_shell32.Shell_NotifyIconW(action, ctypes.byref(data)))

    def set_state(self, state):
        with self._lock:
            if state in STATES and state != self.state:
                self.state = state
                self._notify(NIM_MODIFY)

    def remove(self):
        with self._lock:
            self._notify(NIM_DELETE)

    def destroy(self):
        if self.hwnd:
            self.remove()
            _user32.DestroyWindow(self.hwnd)
            self.hwnd = None
            _user32.UnregisterClassW(self.CLASS_NAME, self._instance)
        for icon in self.icons.values():
            if icon:
                _user32.DestroyIcon(icon)
        self.icons = {}

    def _window_proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == TRAY_MESSAGE:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    self._run("studio")
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._menu()
                return 0
            if msg == self._taskbar_created and self._taskbar_created:
                self._notify(NIM_ADD)
                return 0
        except Exception:
            pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self, name):
        fn = self.actions.get(name)
        if fn:
            fn()

    def menu_items(self):
        st = self.actions["status"]() if "status" in self.actions else {}
        rec = bool(st.get("recording"))
        meet = bool(st.get("meeting"))
        eng = st.get("engine", "parakeet")
        next_eng = "Switch to Faster-Whisper" if eng == "parakeet" else "Switch to Parakeet TDT v3"
        return [
            (CMD_DICTATION, "Stop dictation" if rec else "Start dictation"),
            (CMD_COMMAND, "Voice command (edit selection)"),
            (CMD_MEETING, "Stop meeting recording" if meet else "Record meeting"),
            None,
            (CMD_ENGINE, next_eng),
            (CMD_STUDIO, "Open Speak Studio"),
            None,
            (CMD_QUIT, "Quit Speak"),
        ]

    def _menu(self):
        menu = _user32.CreatePopupMenu()
        try:
            for item in self.menu_items():
                if item is None:
                    _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    _user32.AppendMenuW(menu, MF_STRING, item[0], item[1])
            pt = POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(self.hwnd)
            cmd = _user32.TrackPopupMenu(
                menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None
            )
            _user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(menu)
        mapping = {
            CMD_DICTATION: "dictation",
            CMD_COMMAND: "command",
            CMD_MEETING: "meeting",
            CMD_ENGINE: "toggle_engine",
            CMD_STUDIO: "studio",
            CMD_QUIT: "quit",
        }
        if cmd in mapping:
            self._run(mapping[cmd])
