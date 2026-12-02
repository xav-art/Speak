"""
Universal Windows text insertion, clipboard save/restore, foreground window detection,
and safe selection grabbing (for Auto-Learn and Voice Command rewrite mode).
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import struct
import threading
import time

import win32clipboard

from .paths import _kernel32, _user32, log

PM_REMOVE = 0x0001
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D
VK_C = 0x43
VK_V = 0x56
VK_INSERT = 0x2D
VK_LWIN = 0x5B
VK_RWIN = 0x5C
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
EXTENDED_KEYS = {VK_INSERT, 0x2E, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUT_UNION)]


_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT
_user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
_user32.MapVirtualKeyW.restype = wintypes.UINT


def build_key_inputs(steps):
    events = (INPUT * len(steps))()
    for event, (vk, key_up) in zip(events, steps):
        flags = (KEYEVENTF_KEYUP if key_up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0)
        event.type = INPUT_KEYBOARD
        event.u.ki = KEYBDINPUT(vk, _user32.MapVirtualKeyW(vk, 0) & 0xFF, flags, 0, 0)
    return events


def send_keys(steps):
    events = build_key_inputs(steps)
    return _user32.SendInput(len(events), events, ctypes.sizeof(INPUT)) == len(events)


def chord(*vks):
    return [(vk, False) for vk in vks] + [(vk, True) for vk in reversed(vks)]


def get_foreground_info():
    """Return (class_name, window_title, exe_basename, hwnd) of the active window."""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return "", "", "", 0
    length = _user32.GetWindowTextLengthW(hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buff, length + 1)
    title = buff.value

    class_buff = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, class_buff, 256)
    cls = class_buff.value

    exe = ""
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        h_proc = _kernel32.OpenProcess(0x1000, False, pid.value)
        if h_proc:
            try:
                exe_buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if _kernel32.QueryFullProcessImageNameW(h_proc, 0, exe_buf, ctypes.byref(size)):
                    exe = os.path.basename(exe_buf.value)
            finally:
                _kernel32.CloseHandle(h_proc)
    return cls, title, exe, int(hwnd)


class TextInserter:
    """Thread-safe clipboard-preserving text inserter and selection reader."""

    TYPE_CHUNK = 32
    CLIPBOARD_RESTORE_DELAY = 0.75
    MODIFIER_KEYS = (VK_SHIFT, VK_CONTROL, VK_MENU)
    TERMINAL_EXES = {
        "windowsterminal.exe", "wt.exe", "powershell.exe", "pwsh.exe",
        "cmd.exe", "mintty.exe", "conhost.exe", "alacritty.exe",
        "wezterm-gui.exe", "kitty.exe", "warp.exe",
    }
    TERMINAL_CLASSES = {"consolewindowclass", "cascadia_code_window_class", "mintty"}

    def __init__(self, config):
        self.config = config
        self.clipboard_lock = threading.Lock()
        self._pending_restore = None
        self._pending_restore_timer = None

    def _open_clipboard(self, attempts=6):
        for _ in range(attempts):
            try:
                win32clipboard.OpenClipboard()
                return True
            except Exception:
                time.sleep(0.03)
        return False

    def _clipboard_snapshot(self):
        if not self.config.get("restore_clipboard", True):
            return None
        if not self._open_clipboard():
            return None
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                return {"kind": "text", "text": win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)}
            return {"kind": "empty"} if _user32.CountClipboardFormats() == 0 else {"kind": "other"}
        except Exception:
            return None
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def _set_clipboard_text(self, text):
        if not self._open_clipboard():
            return False
        try:
            win32clipboard.EmptyClipboard()
            if text is not None:
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            return True
        except Exception:
            return False
        finally:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass

    def _restore_clipboard(self, token, delay=None):
        if not token:
            return
        snapshot, our_seq, t_used = token
        if not snapshot or snapshot["kind"] == "other":
            return
        wait = (self.CLIPBOARD_RESTORE_DELAY if delay is None else delay) - (time.time() - t_used)
        if wait > 0:
            time.sleep(wait)
        if _user32.GetClipboardSequenceNumber() != our_seq:
            return
        self._set_clipboard_text(snapshot.get("text") if snapshot["kind"] == "text" else None)

    def _schedule_restore(self, token):
        if not token:
            return
        delay = max(0.0, self.CLIPBOARD_RESTORE_DELAY - (time.time() - token[2]))
        timer = threading.Timer(delay, self._run_scheduled_restore, args=(token,))
        timer.daemon = True
        self._pending_restore, self._pending_restore_timer = token, timer
        timer.start()

    def _run_scheduled_restore(self, token):
        with self.clipboard_lock:
            if self._pending_restore is not token:
                return
            self._pending_restore = self._pending_restore_timer = None
            self._restore_clipboard(token, delay=0)

    def _take_pending_restore(self):
        token, timer = self._pending_restore, self._pending_restore_timer
        if not token:
            return None
        wait = self.CLIPBOARD_RESTORE_DELAY - (time.time() - token[2])
        if wait > 0:
            time.sleep(wait)
        self._pending_restore = self._pending_restore_timer = None
        if timer:
            timer.cancel()
        return token if _user32.GetClipboardSequenceNumber() == token[1] else None

    def flush_clipboard_restore(self):
        with self.clipboard_lock:
            token, timer = self._pending_restore, self._pending_restore_timer
            self._pending_restore = self._pending_restore_timer = None
            if timer:
                timer.cancel()
            if token:
                self._restore_clipboard(token, delay=0)

    def _release_modifiers(self, timeout=0.35):
        deadline = time.time() + timeout
        while True:
            held = [vk for vk in self.MODIFIER_KEYS + (VK_LWIN, VK_RWIN) if _user32.GetAsyncKeyState(vk) & 0x8000]
            if not held:
                return True
            if time.time() >= deadline:
                break
            time.sleep(0.01)
        release = [(vk, True) for vk in held if vk in self.MODIFIER_KEYS]
        if release:
            send_keys(release)
            time.sleep(0.025)
        return False

    def type_unicode_text(self, text):
        events = []
        for ch in text:
            if ch == "\r":
                continue
            if ch == "\n":
                down, up = INPUT(), INPUT()
                down.type = up.type = INPUT_KEYBOARD
                down.u.ki = KEYBDINPUT(VK_RETURN, 0, 0, 0, 0)
                up.u.ki = KEYBDINPUT(VK_RETURN, 0, KEYEVENTF_KEYUP, 0, 0)
                events.extend((down, up))
            else:
                raw_bytes = ch.encode("utf-16-le")
                for code in struct.unpack(f"<{len(raw_bytes) // 2}H", raw_bytes):
                    d, u = INPUT(), INPUT()
                    d.type = u.type = INPUT_KEYBOARD
                    d.u.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0)
                    u.u.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
                    events.extend((d, u))
        for i in range(0, len(events), self.TYPE_CHUNK * 2):
            batch = events[i:i + self.TYPE_CHUNK * 2]
            arr = (INPUT * len(batch))(*batch)
            _user32.SendInput(len(batch), arr, ctypes.sizeof(INPUT))
            time.sleep(0.002)

    def insert_text(self, text):
        """Insert text into whichever window has keyboard focus."""
        with self.clipboard_lock:
            self._release_modifiers(timeout=0.3)
            cls, title, exe, _ = get_foreground_info()
            cls_l, title_l, exe_l = cls.lower(), title.lower(), exe.lower()
            is_terminal = (
                exe_l in self.TERMINAL_EXES
                or any(tc in cls_l for tc in self.TERMINAL_CLASSES)
                or any(t in title_l for t in ("powershell", "cmd.exe", "wsl"))
            )
            paste_mode = str(self.config.get("paste_mode", "auto")).lower()
            target_desc = exe or cls or title or "unknown"
            if paste_mode == "typing" or (paste_mode == "auto" and is_terminal and len(text) < 400):
                log(f"[Insert] Typing {len(text)} chars into {target_desc}")
                self.type_unicode_text(text)
                return True

            inherited = self._take_pending_restore()
            snapshot = inherited[0] if inherited else self._clipboard_snapshot()
            if not self._set_clipboard_text(text):
                log(f"[Insert] Clipboard busy; typing {len(text)} chars into {target_desc}", level="warning")
                self.type_unicode_text(text)
                if inherited is not None:
                    self._schedule_restore((snapshot, inherited[1], time.time()))
                return True

            our_seq = _user32.GetClipboardSequenceNumber()
            time.sleep(0.05)
            if is_terminal and "consolewindowclass" in cls_l:
                sent = send_keys(chord(VK_SHIFT, VK_INSERT))
            else:
                sent = send_keys(chord(VK_CONTROL, VK_V))
            if not sent:
                log(f"[Insert] Paste keystroke blocked for {target_desc}; text remains on clipboard.", level="warning")
                return False
            log(f"[Insert] Pasted {len(text)} chars into {target_desc}")
            if snapshot:
                self._schedule_restore((snapshot, our_seq, time.time()))
            return True

    def copy_to_clipboard(self, text):
        with self.clipboard_lock:
            self._take_pending_restore()
            return self._set_clipboard_text(text)

    def capture_selection(self):
        """Borrow Ctrl+C to read selected text from the focused app, then restore clipboard."""
        with self.clipboard_lock:
            self._release_modifiers(timeout=0.55)
            inherited = self._take_pending_restore()
            snapshot = inherited[0] if inherited else self._clipboard_snapshot()
            seq_before = _user32.GetClipboardSequenceNumber()
            send_keys(chord(VK_CONTROL, VK_C))

            deadline = time.time() + 0.55
            time.sleep(0.12)
            while _user32.GetClipboardSequenceNumber() == seq_before and time.time() < deadline:
                time.sleep(0.025)
            copied = _user32.GetClipboardSequenceNumber() != seq_before
            selected = None
            if copied:
                time.sleep(0.03)
                if self._open_clipboard():
                    try:
                        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                            selected = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                    except Exception:
                        selected = None
                    finally:
                        try:
                            win32clipboard.CloseClipboard()
                        except Exception:
                            pass
            if copied or inherited is not None:
                self._restore_clipboard((snapshot, _user32.GetClipboardSequenceNumber(), time.time()), delay=0)
            return selected
