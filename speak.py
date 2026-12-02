"""
Speak - Private voice dictation and meeting studio for Windows.
Run via Speak.vbs / speak.pyw for a zero-console desktop experience,
or via `python -X utf8 speak.py` for CLI flags.
"""

import argparse
import ctypes
import logging
import os
import signal
import sys
import time
import warnings

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "0"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
warnings.filterwarnings("ignore", category=UserWarning, module="huggingface_hub")
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from speak_app import config as cfg_mod
from speak_app.app import SpeakController
from speak_app.desktop_window import (
    NATIVE_EXE_PATH,
    CompiledExeHost,
    NativeStudioWindow,
    apply_app_user_model_id,
    has_native_exe,
    has_pywebview,
)
from speak_app.llm_engine import download_llm
from speak_app.paths import BASE_DIR as PKG_BASE_DIR, _kernel32, ensure_dirs, log
from speak_app.server import StudioServer, launch_studio_window, signal_running_instance
from speak_app.stt_engine import download_parakeet
from speak_app.tray import ensure_app_icons


def create_windows_shortcuts():
    """Create Desktop and Start Menu shortcuts for Speak (user space, zero admin rights)."""
    ico_path = ensure_app_icons()
    use_exe = has_native_exe()
    target_path = NATIVE_EXE_PATH if use_exe else "wscript.exe"
    target_args = "" if use_exe else f'"{os.path.join(PKG_BASE_DIR, "Speak.vbs")}"'
    import subprocess
    ps = f'''
$ws = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = [Environment]::GetFolderPath("Programs")
foreach ($stale in @(
    (Join-Path $desktop "Speak V2.lnk"),
    (Join-Path $programs "Speak V2.lnk")
)) {{
    if (Test-Path -LiteralPath $stale) {{ Remove-Item -LiteralPath $stale -Force -ErrorAction SilentlyContinue }}
}}
$targets = @(
    (Join-Path $desktop "Speak.lnk"),
    (Join-Path $programs "Speak.lnk")
)
foreach ($t in $targets) {{
    $sc = $ws.CreateShortcut($t)
    $sc.TargetPath = "{target_path}"
    $sc.Arguments = '{target_args}'
    $sc.WorkingDirectory = "{PKG_BASE_DIR}"
    $sc.IconLocation = "{ico_path},0"
    $sc.Description = "Speak - Private Voice Dictation & Meeting Studio"
    $sc.Save()
}}
'''
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], check=True)
    log(f"[Shortcuts] Created Desktop and Start Menu shortcuts targeting {target_path}.")


def download_default_models(cfg):
    """Download default offline STT (Parakeet TDT 0.6B v3) and Local AI model (Gemma 4 E2B)."""
    ensure_dirs()
    ensure_app_icons()
    ok_stt = download_parakeet()
    ok_llm = True
    if cfg.get("ai_mode", "local") != "off":
        ok_llm = bool(download_llm(cfg.get("local_model", "gemma4-e2b")))
    return bool(ok_stt and ok_llm)


def main(argv=None):
    apply_app_user_model_id("XWSpace.Speak")
    ap = argparse.ArgumentParser(description="Speak - Private Voice Dictation & Meeting Studio")
    ap.add_argument("--no-ui", action="store_true", help="Start in background (HUD + tray only; do not open Studio window)")
    ap.add_argument("--browser-ui", action="store_true", help="Force Edge --app fallback instead of native Speak.exe")
    ap.add_argument("--port", type=int, default=None, help="Localhost port for Speak Studio server")
    ap.add_argument("--engine", choices=["parakeet", "whisper"], default=None, help="Override speech engine")
    ap.add_argument("--download-models", action="store_true", help="Download default offline speech and AI models, then exit")
    ap.add_argument("--transcribe-meeting", metavar="PATH", default=None, help="Transcribe a meeting file or folder, then exit")
    ap.add_argument("--create-shortcuts", action="store_true", help="Create Desktop and Start Menu shortcuts, then exit")
    args = ap.parse_args(argv)

    if args.create_shortcuts:
        create_windows_shortcuts()
        return 0

    cfg = cfg_mod.load_config()
    if args.engine:
        cfg["stt_engine"] = args.engine
    if args.port:
        cfg["server_port"] = args.port

    if args.download_models:
        return 0 if download_default_models(cfg) else 1

    if args.transcribe_meeting:
        cfg["warm_up"] = False
        ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False)
        with ctrl.engine_lock:
            ctrl.stt.load()
            ctrl.llm.load()
        out = ctrl.meetings.process(os.path.abspath(args.transcribe_meeting))
        ctrl.shutdown()
        return 0 if out else 1

    # Single-instance Win32 mutex: if already running, focus existing Studio window and exit cleanly
    ERROR_ALREADY_EXISTS = 183
    mutex = _kernel32.CreateMutexW(None, False, "Speak_SingleInstance_Mutex")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        signal_running_instance()
        if mutex:
            _kernel32.CloseHandle(mutex)
        return 0

    ensure_app_icons()
    ctrl = SpeakController(config=cfg, load_models=True, enable_desktop=True)
    server = StudioServer(ctrl, port=cfg.get("server_port", 38472))
    url = server.start()
    open_now = (not args.no_ui) and bool(cfg.get("open_studio_on_launch", True))
    dark_mode = str(cfg.get("theme", "dark")).lower() != "light"

    exe_host = None
    pywv_host = None
    if not args.browser_ui and has_native_exe():
        exe_host = CompiledExeHost(url, open_on_launch=open_now)
        ctrl.set_studio_opener(exe_host.show_or_focus)
        ctrl.set_quit_hook(exe_host.close_for_quit)
        ctrl.start_desktop_services()
        exe_host.start()
    elif not args.browser_ui and has_pywebview():
        pywv_host = NativeStudioWindow(url, ctrl, open_on_launch=open_now)
        ctrl.set_studio_opener(pywv_host.show_or_focus)
        ctrl.set_quit_hook(pywv_host.destroy_for_quit)
        ctrl.start_desktop_services()
    else:
        ctrl.set_studio_opener(lambda: launch_studio_window(url, dark=dark_mode))
        ctrl.start_desktop_services()
        if open_now:
            launch_studio_window(url, dark=dark_mode)

    def _handle_sig(signum, frame):
        ctrl.running = False
        if pywv_host:
            pywv_host.destroy_for_quit()

    try:
        signal.signal(signal.SIGINT, _handle_sig)
        signal.signal(signal.SIGTERM, _handle_sig)
    except Exception:
        pass

    try:
        if pywv_host is not None:
            pywv_host.run_blocking()
        else:
            while ctrl.running:
                time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        if exe_host is not None:
            exe_host.close_for_quit()
        server.stop()
        ctrl.shutdown()
        if mutex:
            _kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
