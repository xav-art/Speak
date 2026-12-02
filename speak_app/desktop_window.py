"""
Native Windows 11 desktop window host for Speak V2 Studio.
- Primary mode (when `pywebview` is installed): true frameless Win11 WebView2
  window with custom integrated 40 px titlebar, DWM rounded corners & border,
  instant hide-to-tray on close (0 ms restore), native file picker, and disabled
  browser context menus / zoom / accelerator keys.
- Fallback mode: applies Win11 DWM immersive dark mode, #161C21 obsidian caption,
  and #3D4A55 hairline border to the Edge --app window.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import threading
import time

from .paths import ASSETS_DIR, BASE_DIR, WEBVIEW_PROFILE_DIR, _user32, log

WM_APP_SHOW = 0x8001
WM_APP_QUIT = 0x8002
NATIVE_EXE_PATH = os.path.join(BASE_DIR, "Speak.exe")

_dwmapi = None
try:
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except Exception:
    _dwmapi = None

_shell32 = None
try:
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
except Exception:
    _shell32 = None

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWCP_ROUND = 2

# Win32 COLORREF is 0x00BBGGRR
COLORREF_OBSIDIAN = 0x00211C16   # #161C21 (--canvas-surface)
COLORREF_BORDER = 0x00554A3D     # #3D4A55 (--line-hairline dark)
COLORREF_LIGHT_BG = 0x00D4D9D3   # #D3D9D4 (--palette-lunar)
COLORREF_LIGHT_BD = 0x00B8C2BD   # light border

SW_RESTORE = 9
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010


def has_native_exe():
    return os.path.isfile(NATIVE_EXE_PATH)


def has_pywebview():
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


class CompiledExeHost:
    """Manages the compiled 64-bit native Win11 WebView2 Speak.exe window."""

    def __init__(self, url, open_on_launch=True):
        self.url = url + ("&frame=native" if "?" in url else "?frame=native")
        self.open_on_launch = bool(open_on_launch)
        self._proc = None
        self._lock = threading.Lock()

    def _find_hwnd(self):
        try:
            fn = _user32.FindWindowW
            fn.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            fn.restype = wintypes.HWND
            return int(fn(None, "Speak") or 0)
        except Exception:
            return 0

    def _post(self, hwnd, msg):
        try:
            fn = _user32.PostMessageW
            fn.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            fn.restype = wintypes.BOOL
            return bool(fn(wintypes.HWND(hwnd), msg, 0, 0))
        except Exception:
            return False

    def start(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            import subprocess
            os.makedirs(WEBVIEW_PROFILE_DIR, exist_ok=True)
            cmd = [
                NATIVE_EXE_PATH,
                "--url", self.url,
                "--data-dir", WEBVIEW_PROFILE_DIR,
                "--parent-pid", str(os.getpid()),
            ]
            if not self.open_on_launch:
                cmd.append("--hidden")
            try:
                self._proc = subprocess.Popen(cmd, cwd=BASE_DIR)
                log("[Window] Launched compiled native Speak.exe WebView2 host.")
                return True
            except Exception as e:
                log(f"[Window] Failed to start Speak.exe ({e}).", level="warning")
                self._proc = None
                return False

    def show_or_focus(self):
        hwnd = self._find_hwnd()
        if hwnd:
            self._post(hwnd, WM_APP_SHOW)
            force_foreground(hwnd)
            return True
        self.open_on_launch = True
        return self.start()

    def close_for_quit(self):
        hwnd = self._find_hwnd()
        if hwnd:
            self._post(hwnd, WM_APP_QUIT)
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass


def apply_app_user_model_id(app_id="XWSpace.Speak"):
    """Pin Speak cleanly under its own Windows taskbar icon group."""
    if _shell32 is None:
        return False
    try:
        fn = _shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [wintypes.LPCWSTR]
        fn.restype = ctypes.c_long
        fn(app_id)
        return True
    except Exception:
        return False


def apply_dwm_chrome(hwnd, dark=True):
    """Apply Windows 11 DWM rounded corners, dark mode, obsidian caption, and hairline border."""
    if not hwnd or _dwmapi is None:
        return False
    try:
        set_attr = _dwmapi.DwmSetWindowAttribute
        set_attr.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        set_attr.restype = ctypes.c_long

        def _set(attr, val):
            v = wintypes.DWORD(val)
            set_attr(wintypes.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))

        _set(DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)
        _set(DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
        _set(DWMWA_CAPTION_COLOR, COLORREF_OBSIDIAN if dark else COLORREF_LIGHT_BG)
        _set(DWMWA_BORDER_COLOR, COLORREF_BORDER if dark else COLORREF_LIGHT_BD)
        return True
    except Exception:
        return False


def apply_window_icon(hwnd):
    """Apply the generated Moonrise Speak .ico to a Win32 window."""
    ico = os.path.join(ASSETS_DIR, "speak.ico")
    if not hwnd or not os.path.isfile(ico):
        return False
    try:
        load_img = _user32.LoadImageW
        load_img.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        load_img.restype = wintypes.HANDLE
        send_msg = _user32.SendMessageW
        send_msg.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        send_msg.restype = ctypes.c_ssize_t

        h_small = load_img(None, ico, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = load_img(None, ico, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        if h_small:
            send_msg(hwnd, WM_SETICON, ICON_SMALL, h_small)
        if h_big:
            send_msg(hwnd, WM_SETICON, ICON_BIG, h_big)
        return True
    except Exception:
        return False


def find_studio_hwnd(title_hint="Speak"):
    found = []
    ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        if _user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            _user32.GetWindowTextW(hwnd, buf, 256)
            title = buf.value.strip()
            if title == title_hint or "Speak Studio" in title or title.startswith("Speak -"):
                found.append(int(hwnd))
                return False
        return True

    try:
        _user32.EnumWindows(ENUM_PROC(visit), 0)
    except Exception:
        pass
    return found[0] if found else 0


def force_foreground(hwnd):
    """Reliably focus a Windows desktop window even from a background tray thread."""
    if not hwnd:
        return False
    try:
        _user32.ShowWindow(hwnd, SW_RESTORE)
        fg = _user32.GetForegroundWindow()
        cur_tid = _user32.GetWindowThreadProcessId(hwnd, None)
        fg_tid = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(_user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            _user32.BringWindowToTop(hwnd)
            _user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                _user32.AttachThreadInput(fg_tid, cur_tid, False)
        return True
    except Exception:
        return False


def style_edge_window_async(dark=True, timeout_s=6.0):
    """Background helper to apply dark Win11 DWM chrome & icon to an Edge --app window."""
    def _run():
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            hwnd = find_studio_hwnd("Speak")
            if hwnd:
                apply_dwm_chrome(hwnd, dark=dark)
                apply_window_icon(hwnd)
                return
            time.sleep(0.15)
    threading.Thread(target=_run, name="speak-dwm", daemon=True).start()


class NativeStudioWindow:
    """Frameless native Windows 11 WebView2 host via pywebview."""

    def __init__(self, url, controller, open_on_launch=True):
        self.url = url + ("&frame=native" if "?" in url else "?frame=native")
        self.ctrl = controller
        self.open_on_launch = bool(open_on_launch)
        self.window = None
        self._quitting = False
        self._maximized = False
        self._hwnd = 0

    def _build_api(self):
        host = self

        class _Bridge:
            def is_native_frame(self):
                return True

            def minimize(self):
                if host.window:
                    host.window.minimize()
                return True

            def toggle_maximize(self):
                if not host.window:
                    return False
                if host._maximized:
                    host.window.restore()
                    host._maximized = False
                else:
                    host.window.maximize()
                    host._maximized = True
                return host._maximized

            def hide_to_tray(self):
                if host.window:
                    host.window.hide()
                return True

            def quit_app(self):
                host.destroy_for_quit()
                return True

            def set_theme(self, theme):
                dark = str(theme).lower() != "light"
                hwnd = host._hwnd or find_studio_hwnd("Speak")
                if hwnd:
                    apply_dwm_chrome(hwnd, dark=dark)
                return True

            def pick_audio_file(self):
                if not host.window:
                    return ""
                import webview
                result = host.window.create_file_dialog(
                    webview.OPEN_DIALOG,
                    allow_multiple=False,
                    file_types=("Audio files (*.wav;*.mp3;*.m4a;*.flac;*.ogg)", "All files (*.*)"),
                )
                if result and len(result) > 0:
                    return str(result[0])
                return ""

        return _Bridge()

    def _on_closing(self):
        if self._quitting:
            return True
        if self.window:
            self.window.hide()
        return False

    def _on_loaded(self):
        dark = str(self.ctrl.config.get("theme", "dark")).lower() != "light"
        hwnd = find_studio_hwnd("Speak")
        if hwnd:
            self._hwnd = hwnd
            apply_dwm_chrome(hwnd, dark=dark)
            apply_window_icon(hwnd)
        # Harden CoreWebView2 settings when available on EdgeChromium backend
        try:
            native = getattr(self.window, "native", None)
            wv = getattr(native, "webview", None) if native else None
            core = getattr(wv, "CoreWebView2", None) if wv else None
            settings = getattr(core, "Settings", None) if core else None
            if settings is not None:
                settings.AreDefaultContextMenusEnabled = False
                settings.AreBrowserAcceleratorKeysEnabled = False
                settings.IsZoomControlEnabled = False
                settings.IsStatusBarEnabled = False
                settings.IsBuiltInErrorPageEnabled = False
        except Exception:
            pass

    def show_or_focus(self):
        if not self.window:
            return False
        try:
            self.window.show()
            self.window.restore()
            hwnd = self._hwnd or find_studio_hwnd("Speak")
            if hwnd:
                self._hwnd = hwnd
                force_foreground(hwnd)
            return True
        except Exception as e:
            log(f"[Window] Could not focus native window: {e}", level="warning")
            return False

    def destroy_for_quit(self):
        self._quitting = True
        self.ctrl.running = False
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass

    def run_blocking(self):
        """Create and run the native Win11 WebView2 event loop on the main thread."""
        import webview
        os.makedirs(WEBVIEW_PROFILE_DIR, exist_ok=True)
        dark = str(self.ctrl.config.get("theme", "dark")).lower() != "light"
        bg = "#161C21" if dark else "#D3D9D4"

        self.window = webview.create_window(
            title="Speak",
            url=self.url,
            js_api=self._build_api(),
            width=1280,
            height=820,
            min_size=(960, 620),
            resizable=True,
            frameless=True,
            easy_drag=False,
            hidden=not self.open_on_launch,
            background_color=bg,
        )
        self.window.events.closing += self._on_closing
        self.window.events.loaded += self._on_loaded
        log("[Window] Starting native Win11 frameless WebView2 Studio host.")
        webview.start(
            gui="edgechromium",
            private_mode=False,
            storage_path=WEBVIEW_PROFILE_DIR,
            debug=False,
        )
