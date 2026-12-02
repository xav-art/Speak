"""
Shared paths, model discovery, logging, and typed Win32 handles for Speak.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import shutil
import threading
import time

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(PACKAGE_DIR)
DATA_DIR = os.path.join(BASE_DIR, "data")
MODELS_DIR = os.path.join(BASE_DIR, "models")
ASR_MODELS_DIR = os.path.join(MODELS_DIR, "asr")
LOCAL_LLM_DIR = os.path.join(MODELS_DIR, "llm")
SPEAKERS_DIR = os.path.join(MODELS_DIR, "speakers")
RECORDINGS_DIR = os.path.join(BASE_DIR, "recordings")
UI_DIR = os.path.join(BASE_DIR, "ui")
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
WEBVIEW_PROFILE_DIR = os.path.join(DATA_DIR, "webview_profile")

CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
DICTIONARY_PATH = os.path.join(DATA_DIR, "dictionary.json")
VOICE_PROFILE_PATH = os.path.join(DATA_DIR, "voice.json")
DB_PATH = os.path.join(DATA_DIR, "speak.db")
LEGACY_V2_DB_PATH = os.path.join(DATA_DIR, "speak_v2.db")
LOG_PATH = os.path.join(DATA_DIR, "speak.log")

ALLOWED_LANGUAGES = {
    "en": "English",
    "da": "Danish",
    "de": "German",
    "fr": "French",
}

QUIET = False
_LOG_LOCK = threading.Lock()
_LOG_LISTENERS = []


def ensure_dirs():
    for d in (DATA_DIR, MODELS_DIR, ASR_MODELS_DIR, LOCAL_LLM_DIR, SPEAKERS_DIR, RECORDINGS_DIR, ASSETS_DIR):
        os.makedirs(d, exist_ok=True)


def migrate_legacy_user_data():
    """One-time upgrade helper: migrate legacy v1 root JSON files or speak_v2.db into data/."""
    ensure_dirs()
    pairs = (
        (os.path.join(BASE_DIR, "speak_dictionary.json"), DICTIONARY_PATH),
        (os.path.join(BASE_DIR, "speak_voice.json"), VOICE_PROFILE_PATH),
        (LEGACY_V2_DB_PATH, DB_PATH),
    )
    for src, dst in pairs:
        if not os.path.exists(dst) and os.path.isfile(src):
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass


def find_existing_llm_file(filename):
    """Return existing GGUF path inside models/llm if installed."""
    local = os.path.join(LOCAL_LLM_DIR, filename)
    if os.path.isfile(local):
        return local
    return None


def find_existing_speaker_file(filename):
    local = os.path.join(SPEAKERS_DIR, filename)
    if os.path.isfile(local):
        return local
    return None


def find_whisper_root(model_dir_name):
    """Return the models root containing faster-whisper model caches."""
    return MODELS_DIR


def default_meeting_folder():
    """Local %USERPROFILE%\\Documents\\Speak Meetings (never OneDrive-redirected)."""
    home = os.path.expanduser("~")
    return os.path.join(home, "Documents", "Speak Meetings")


def add_log_listener(callback):
    with _LOG_LOCK:
        _LOG_LISTENERS.append(callback)


def remove_log_listener(callback):
    with _LOG_LOCK:
        if callback in _LOG_LISTENERS:
            _LOG_LISTENERS.remove(callback)


def log(msg="", level="info"):
    text = str(msg)
    ts = time.strftime("%H:%M:%S")
    if not QUIET:
        try:
            print(text, flush=True)
        except Exception:
            pass
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with _LOG_LOCK:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {text}\n")
            listeners = list(_LOG_LISTENERS)
        for fn in listeners:
            try:
                fn({"time": ts, "level": level, "message": text})
            except Exception:
                pass
    except Exception:
        pass


# Typed Win32 handles (64-bit safe, preserves thread last-error)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.SetPriorityClass.restype = wintypes.BOOL

_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
_user32.CountClipboardFormats.restype = ctypes.c_int
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
]
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.TranslateMessage.restype = wintypes.BOOL
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.restype = ctypes.c_ssize_t
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short

# Shared Win32 window structs so hud_overlay.py and tray.py never clash on argtypes
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
