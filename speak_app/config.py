"""Atomic configuration storage for Speak with safe defaults."""

import json
import os
import threading
import time

from .paths import BASE_DIR, CONFIG_PATH, DATA_DIR, log

_CONFIG_LOCK = threading.Lock()

DEFAULT_CLOUD_PROVIDER_MODELS = {
    "gemini": "auto",
    "openai": "gpt-4.1-mini",
    "claude": "claude-haiku-4-5",
    "deepseek": "deepseek-chat",
    "custom": "",
}

DEFAULT_CONFIG = {
    # Hotkeys and capture
    "hotkey": "<",
    "hotkey_mode": "hold",              # "hold" (hold or tap) or "toggle"
    "command_hotkey": "CTRL+ALT+E",     # Voice Command / Edit selection by voice
    "learn_hotkey": "CTRL+ALT+L",
    "meeting_hotkey": "CTRL+ALT+M",
    "custom_hotkeys": [],               # User-defined hotkeys: [{id, name, hotkey, action, param, enabled}]
    "auto_stop_silence_seconds": 0,
    "instant_mic": True,                # Pre-warmed ring buffer for 0 ms start + 220 ms pre-roll
    "mic_device": None,                 # None = Windows default microphone
    "sound_cues": True,

    # Speech-to-Text engine
    "stt_engine": "parakeet",           # "parakeet" (Parakeet TDT 0.6B v3) or "whisper"
    "parakeet_threads": 6,
    "whisper_model": "medium",          # tiny, base, small, medium, large-v3-turbo, large-v3
    "whisper_threads": 4,
    "language": None,                   # None = auto-detect (en, da, de, fr)
    "last_language": "en",
    "language_check_short_phrases": True,
    "live_transcription": True,

    # AI cleanup and styles
    "ai_mode": "local",                 # "local", "cloud" (opt-in Cloud AI), or "off"
    "local_model": "gemma4-e2b",        # "gemma4-e2b" or "qwen3-1.7b"
    "cloud_provider": "gemini",         # "gemini", "openai", "claude", "deepseek", "custom"
    "cloud_model": "auto",              # Active model ID for the active cloud_provider
    "cloud_provider_models": dict(DEFAULT_CLOUD_PROVIDER_MODELS),
    "cloud_custom_base_url": "",        # OpenAI-compatible base URL (Groq, OpenRouter, Ollama, LM Studio)
    "llm_threads": 6,
    "llm_fast_path": True,
    "app_styles_enabled": True,
    "default_style": "clean",           # clean, casual, formal, technical, verbatim
    "default_style_note": "",           # Optional user guidance for standard formatting
    "format_greeting_breaks": True,     # Insert blank line after opening greetings ("Hello,\n\n...")
    "format_auto_paragraphs": True,     # Split longer multi-topic dictations into paragraphs
    "format_signoff_breaks": True,      # Place closing sign-offs on their own paragraph
    "snippets_enabled": True,

    # Insertion and clipboard
    "paste_mode": "auto",               # auto, clipboard, typing
    "restore_clipboard": True,

    # Desktop HUD, tray, and UI
    "hud_enabled": True,
    "hud_position": "bottom",           # "bottom" or "top"
    "hud_idle_bar": True,               # Subtle clickable resting capsule when idle
    "tray_icon": True,
    "open_studio_on_launch": True,
    "theme": "dark",                    # "dark" or "light"
    "server_port": 38472,
    "launch_at_login": False,

    # Performance
    "warm_up": True,
    "high_priority": True,

    # Meeting mode
    "meeting_model": "small",
    "meeting_batch_size": 4,
    "meeting_folder": None,
    "meeting_cleanup": True,
    "meeting_summary": True,
    "meeting_cloud_ai": False,          # Independent opt-in: keep meetings 100% local unless enabled
    "meeting_keep_audio": False,
    "meeting_mic": None,
    "meeting_speaker": None,
    "meeting_me_threshold": 0.5,
    "meeting_cluster_threshold": 0.5,
    "meeting_merge_threshold": 0.6,
    "meeting_num_speakers": None,
    "meeting_max_minutes": 240,
}


def load_config(path=None):
    path = path or CONFIG_PATH
    cfg = dict(DEFAULT_CONFIG)
    cfg["cloud_provider_models"] = dict(DEFAULT_CLOUD_PROVIDER_MODELS)

    # On first run, inherit key personal preferences from legacy v1 speak_config.json if present
    if not os.path.exists(path):
        v1_cfg_path = os.path.join(BASE_DIR, "speak_config.json")
        if os.path.isfile(v1_cfg_path):
            try:
                with open(v1_cfg_path, "r", encoding="utf-8") as f:
                    v1 = json.load(f)
                if isinstance(v1, dict):
                    for key in (
                        "hotkey", "language", "last_language", "ai_mode", "local_model",
                        "paste_mode", "learn_hotkey", "meeting_hotkey", "meeting_model",
                        "meeting_folder", "meeting_mic", "meeting_speaker",
                        "whisper_threads", "llm_threads",
                    ):
                        if key in v1:
                            cfg[key] = v1[key]
                    if "model" in v1:
                        cfg["whisper_model"] = v1["model"]
            except Exception:
                pass
        return cfg

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("top-level JSON is not an object")
        saved_pm = data.get("cloud_provider_models")
        cfg.update(data)
        merged_pm = dict(DEFAULT_CLOUD_PROVIDER_MODELS)
        if isinstance(saved_pm, dict):
            merged_pm.update({str(k): str(v) for k, v in saved_pm.items()})
        # Keep active provider entry synced with legacy cloud_model key
        active_prov = str(cfg.get("cloud_provider") or "gemini").strip().lower()
        if "cloud_model" in data and active_prov in merged_pm and not (isinstance(saved_pm, dict) and active_prov in saved_pm):
            merged_pm[active_prov] = str(data.get("cloud_model") or merged_pm[active_prov])
        cfg["cloud_provider_models"] = merged_pm
    except Exception as e:
        backup = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            os.replace(path, backup)
            log(f"[Config] Could not read {os.path.basename(path)} ({e}). Kept backup at {backup}.")
        except OSError:
            log(f"[Config] Could not read {os.path.basename(path)} ({e}). Using defaults.")
    return cfg


def save_config(cfg, path=None):
    path = path or CONFIG_PATH
    os.makedirs(os.path.dirname(path) or DATA_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with _CONFIG_LOCK:
        try:
            snapshot = dict(cfg)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
            return True
        except Exception as e:
            log(f"[Config] Could not save config: {e}", level="error")
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False


def set_launch_at_login(enabled, target_cmd):
    """Add or remove Speak from HKCU Run (user space, zero admin rights), cleaning up legacy SpeakV2 key."""
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            # Always clean legacy SpeakV2 startup value so there are never duplicates
            try:
                winreg.DeleteValue(key, "SpeakV2")
            except FileNotFoundError:
                pass
            if enabled:
                winreg.SetValueEx(key, "Speak", 0, winreg.REG_SZ, target_cmd)
            else:
                try:
                    winreg.DeleteValue(key, "Speak")
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        log(f"[Startup] Could not update Windows startup entry: {e}", level="warning")
        return False
