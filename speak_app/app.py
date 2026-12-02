"""
SpeakController: central orchestrator connecting hotkeys, audio capture,
multi-engine STT (Parakeet TDT v3 / Faster-Whisper), Local & opt-in Cloud AI cleanup & Voice Command,
snippets, app-aware styles, floating HUD pill, system tray, Meeting Studio, and SSE event bus.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import queue
import threading
import time
import winsound

from . import config as cfg_mod
from . import lang_detect
from . import text_rules
from .audio import AudioCaptureEngine, DeviceHotplugWatcher, SilenceWatcher, list_input_devices
from .dictionary import Dictionary
from .hud_overlay import FloatingHUD
from .insertion import TextInserter, get_foreground_info
from .live_pipeline import LiveDictationPipeline, merge_overlapping_transcripts
from .llm_engine import (
    CLOUD_PROVIDERS,
    LLMEngine,
    cloud_keys_summary,
    cloud_providers_catalog,
    gemini_key_storage_label,
    get_gemini_api_key,
    is_internet_available,
    normalize_cloud_provider,
    validate_custom_base_url,
)
from .meeting import MeetingStudio
from .paths import (
    ALLOWED_LANGUAGES,
    BASE_DIR,
    _kernel32,
    _user32,
    ensure_dirs,
    log,
    migrate_legacy_user_data,
)
from .storage import Storage
from .stt_engine import STTEngine
from .tray import TrayIcon

WM_HOTKEY = 0x0312
MOD_NONE = 0x0000
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

FUNCTION_KEYS = {
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "PAUSE": 0x13, "CAPSLOCK": 0x14, "INSERT": 0x2D,
    "SCROLLLOCK": 0x91, "SPACE": 0x20,
}


class EventBus:
    """Thread-safe fan-out event bus for SSE clients."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers = []

    def subscribe(self):
        q = queue.Queue(maxsize=120)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event_type, payload):
        msg = {"type": event_type, "data": payload, "ts": time.time()}
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass


class SpeakController:
    """Main application controller for Speak."""

    COMMAND_HOTKEY_ID = 8
    LEARN_HOTKEY_ID = 9
    MEETING_HOTKEY_ID = 10
    HOLD_SECONDS = 0.42

    def __init__(self, config=None, load_models=True, enable_desktop=True, persist_config=True):
        ensure_dirs()
        migrate_legacy_user_data()
        self.persist_config = bool(persist_config)
        self.config = config if config is not None else cfg_mod.load_config()
        if self.persist_config:
            cfg_mod.save_config(self.config)

        if self.config.get("high_priority", True):
            try:
                _kernel32.SetPriorityClass(_kernel32.GetCurrentProcess(), 0x8000)
            except Exception:
                pass

        self.enable_desktop = enable_desktop
        self.events = EventBus()
        self.storage = Storage()
        self.dictionary = Dictionary()
        self.inserter = TextInserter(self.config)
        self.stt = STTEngine(self.config, self.dictionary)
        self.llm = LLMEngine(self.config, self.dictionary)

        self.engine_lock = threading.RLock()
        self._state_lock = threading.Lock()
        self.jobs = queue.Queue()
        self.running = True
        self._shut_down = False
        self._holding = False
        self._recording_mode = "dictation"   # "dictation" or "command"
        self._recording_overrides = {}       # Optional per-hotkey overrides (language, style)
        self._command_selection = ""
        self._target_context = {"exe": "", "title": "", "style": "clean", "profile": "Default", "note": ""}
        self.last_inserted_text = ""
        self.last_language = self.config.get("last_language", "en")
        self.loading_status = {"loading": load_models, "stage": "Starting engines"}

        self.hotkey_rebind_event = threading.Event()
        self.registered_ids = []
        self.hotkey_vks = {}
        self.custom_hotkey_map = {}          # hid -> custom hotkey dict
        self.hotkey_status = []              # [{id, name, hotkey, active, error}]
        self.tray = None
        self.hud = None
        self.silence = None
        self._hotplug = None
        self._pending_device_refresh = False
        self._live_pipeline = None
        self._open_studio_cb = None
        self._quit_hook = None
        self._last_level_emit = 0.0

        self.audio = AudioCaptureEngine(
            device=self.config.get("mic_device"),
            instant_mic=self.config.get("instant_mic", True),
            on_level=self._on_audio_level,
            on_auto_stop=self.stop_recording,
        )
        self.meetings = MeetingStudio(self)

        if enable_desktop:
            self.hud = FloatingHUD(
                self.config,
                on_click_toggle=self.toggle_recording,
                on_click_cancel=self.cancel_recording,
                on_right_click=self.open_studio,
            )

        self._worker = threading.Thread(target=self._worker_loop, name="speak-worker", daemon=True)
        self._worker.start()

        if load_models:
            threading.Thread(target=self._init_engines_background, name="speak-init", daemon=True).start()

    def set_studio_opener(self, callback):
        self._open_studio_cb = callback

    def set_quit_hook(self, callback):
        self._quit_hook = callback

    def open_studio(self):
        if self._open_studio_cb:
            self._open_studio_cb()

    def emit(self, event_type, payload):
        self.events.publish(event_type, payload)

    def _init_engines_background(self):
        try:
            self._set_loading(True, "Loading speech engine")
            with self.engine_lock:
                self.stt.load(progress_cb=self._on_download_progress)
            self._set_loading(True, "Loading local AI cleanup")
            with self.engine_lock:
                self.llm.load(progress_cb=self._on_download_progress)
            if self.config.get("warm_up", True):
                self._set_loading(True, "Warming up engines")
                with self.engine_lock:
                    self.stt.warm_up()
                    self.llm.warm_up()
            if self.enable_desktop and self.config.get("instant_mic", True):
                self.audio.warm_start()
            self._set_loading(False, "Ready")
            self.refresh_status()
            if self.hud:
                self.hud.set_state("success", "Speak ready", self.stt.active_model_label()[:12], toast_seconds=1.6)
        except Exception as e:
            self._set_loading(False, f"Init error: {e}")
            log(f"[Init] Engine startup error: {e}", level="error")

    def _set_loading(self, loading, stage):
        self.loading_status = {"loading": loading, "stage": stage}
        self.emit("engine_loading", dict(self.loading_status))

    def _on_download_progress(self, model_id, percent, message):
        self.emit("model_download", {"id": model_id, "percent": percent, "message": message})

    def start_desktop_services(self):
        if not self.enable_desktop:
            return
        if self.hud:
            self.hud.start()
        self._listener = threading.Thread(target=self._listener_loop, name="speak-hotkeys", daemon=True)
        self._listener.start()
        self._hotplug = DeviceHotplugWatcher(self._on_audio_devices_changed, poll_seconds=2.0)
        self._hotplug.start()

    def _on_audio_devices_changed(self):
        self.refresh_audio_devices(announce=True)

    def refresh_audio_devices(self, announce=False):
        """Re-scan Windows microphones safely when idle (supports live USB / Bluetooth / dock hot-plug)."""
        if self.audio.is_recording or self.meetings.is_recording:
            self._pending_device_refresh = True
            return None
        res = self.audio.refresh_devices(force_reinit=True)
        if res is None:
            self._pending_device_refresh = True
            return None
        self._pending_device_refresh = False
        added = res.get("added") or []
        removed = res.get("removed") or []
        active = res.get("active_mic") or {}
        if added or removed:
            log(f"[Audio] Hot-plug refresh: added={added} removed={removed} active={active.get('name', '')!r}")
        self.refresh_status()
        if announce:
            if added:
                self.emit("toast", {"tone": "info", "title": f"Microphone connected: {added[0]}"})
            elif removed:
                self.emit("toast", {"tone": "warning", "title": f"Microphone disconnected: {removed[0]}"})
        return res

    def play_sound(self, tone):
        if not self.config.get("sound_cues", True):
            return
        try:
            if tone == "start":
                winsound.Beep(1180, 55)
            elif tone == "command":
                winsound.Beep(1420, 60)
            elif tone == "stop":
                winsound.Beep(940, 45)
                winsound.Beep(1320, 50)
            elif tone == "success":
                winsound.Beep(1580, 75)
            elif tone == "error":
                winsound.Beep(480, 180)
        except Exception:
            pass

    def _on_audio_level(self, bars, level, elapsed_s, is_recording):
        if self.hud and is_recording:
            self.hud.update_levels(bars, elapsed_s)
        now = time.monotonic()
        if now - self._last_level_emit >= 0.045:  # ~22 Hz to UI
            self._last_level_emit = now
            self.emit("audio_level", {
                "bars": bars,
                "level": level,
                "elapsed_s": round(elapsed_s, 1),
                "recording": is_recording,
                "mode": self._recording_mode,
            })

    def _detect_target_context(self):
        cls, title, exe, _ = get_foreground_info()
        default_style = self.config.get("default_style", "clean")
        if self.config.get("app_styles_enabled", True):
            style, profile, note = self.storage.match_app_style(exe, title, default_style=default_style)
        else:
            style, profile, note = default_style, "Default", ""
        return {
            "exe": exe or cls or "",
            "title": title[:120] if title else "",
            "style": style,
            "profile": profile,
            "note": note,
        }

    def toggle_recording(self):
        if self.audio.is_recording:
            self.stop_recording()
        else:
            self.start_recording(mode="dictation")

    def start_voice_command(self):
        """Capture selected text from active app and listen for a spoken edit command."""
        if self.audio.is_recording:
            self.stop_recording()
            return
        selected = self.inserter.capture_selection()
        if not selected or not selected.strip():
            threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
            if self.hud:
                self.hud.set_state("error", "Select text first", "Command", toast_seconds=2.0)
            self.emit("toast", {"tone": "warning", "title": "Select text first", "text": "Highlight text before using Voice Command."})
            return
        self._command_selection = selected
        self.start_recording(mode="command")

    def start_recording(self, mode="dictation", overrides=None):
        with self._state_lock:
            if self.audio.is_recording:
                return False
            self._recording_mode = mode
            self._recording_overrides = dict(overrides or {})
            self._target_context = self._detect_target_context()
            if self._recording_overrides.get("style"):
                self._target_context["style"] = self._recording_overrides["style"]
            if not self.audio.start_recording():
                threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
                if self.hud:
                    self.hud.set_state("error", "Microphone unavailable", "", toast_seconds=2.5)
                return False
            silence_s = float(self.config.get("auto_stop_silence_seconds") or 0)
            if silence_s >= 1.0:
                self.silence = SilenceWatcher(self.audio.frames_ref(), silence_s, self._on_silence)
                self.silence.start()
            if mode == "dictation" and self.config.get("live_transcription", True):
                self._live_pipeline = LiveDictationPipeline(
                    self, self.audio.frames_ref(), self._target_context, overrides=self._recording_overrides
                )
                self._live_pipeline.start()

        threading.Thread(target=self.play_sound, args=("command" if mode == "command" else "start",), daemon=True).start()
        badge = "CMD" if mode == "command" else (self._target_context["style"].upper()[:6])
        log(f"[Rec] Started ({mode}) target={self._target_context.get('exe') or 'desktop'} style={self._target_context.get('style')}")
        if self.hud:
            self.hud.set_state("command" if mode == "command" else "recording", label=badge)
        self.refresh_status()
        self.emit("recording_state", {"recording": True, "mode": mode, "target": self._target_context})
        return True

    def stop_recording(self):
        with self._state_lock:
            if not self.audio.is_recording:
                return False
            mode = self._recording_mode
            overrides = dict(self._recording_overrides)
            self._recording_overrides = {}
            target = dict(self._target_context)
            selection = self._command_selection if mode == "command" else ""
            self._command_selection = ""
            if self.silence is not None:
                self.silence.stop_event.set()
                self.silence = None
            live_pipe, self._live_pipeline = self._live_pipeline, None
            if live_pipe is not None:
                # Freeze background chunking BEFORE the 240 ms post-roll drain so no tiny stub chunk starts at stop
                live_pipe.stop_event.set()
            audio_data, duration = self.audio.stop_recording()
            peak = self.audio.last_peak

        log(f"[Rec] Stopped ({duration:.2f}s, peak={peak:.4f})")
        threading.Thread(target=self.play_sound, args=("stop",), daemon=True).start()
        self.emit("recording_state", {"recording": False, "mode": mode, "target": target})
        if self._pending_device_refresh:
            threading.Thread(target=self.refresh_audio_devices, kwargs={"announce": True}, daemon=True).start()

        if duration < 0.28:
            if live_pipe is not None:
                live_pipe.cancel()
            log(f"[Rec] Ignored very short capture ({duration:.2f}s).")
            if self.hud:
                self.hud.set_state("idle")
            self.refresh_status()
            return False

        if peak < 0.0004:
            if live_pipe is not None:
                live_pipe.cancel()
            log(f"[Audio] Recording was completely silent (peak={peak:.5f}). Check microphone selection in Settings.", level="warning")
            threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
            if self.hud:
                self.hud.set_state("error", "Mic silent", "Check device", toast_seconds=2.4)
            self.emit("toast", {
                "tone": "warning",
                "title": "Microphone signal was silent",
                "text": "Check if your headset or dock microphone is muted, or select your laptop microphone in Settings.",
            })
            self.refresh_status()
            return False

        if self.hud:
            self.hud.set_state("processing", label="Rewriting" if mode == "command" else "Transcribing")
        self.jobs.put({
            "audio": audio_data, "duration": duration, "mode": mode,
            "target": target, "selection": selection, "overrides": overrides,
            "live_pipeline": live_pipe,
        })
        self.refresh_status()
        return True

    def cancel_recording(self):
        with self._state_lock:
            if not self.audio.is_recording:
                return False
            if self.silence is not None:
                self.silence.stop_event.set()
                self.silence = None
            if self._live_pipeline is not None:
                self._live_pipeline.cancel()
                self._live_pipeline = None
            self.audio.cancel_recording()
            self._command_selection = ""
        if self.hud:
            self.hud.set_state("info", "Cancelled", "", toast_seconds=0.9)
        self.emit("recording_state", {"recording": False, "cancelled": True})
        self.refresh_status()
        return True

    def _on_silence(self, watcher):
        if self._holding:
            return False
        if self.silence is not watcher or not self.audio.is_recording:
            return True
        threading.Thread(target=self.stop_recording, daemon=True).start()
        return True

    def _worker_loop(self):
        while True:
            job = self.jobs.get()
            try:
                if job is None:
                    return
                self._process_job(job)
            except Exception as e:
                log(f"[Worker] Job failed: {e}", level="error")
                if self.hud:
                    self.hud.set_state("error", "Transcription failed", "", toast_seconds=2.2)
            finally:
                self.jobs.task_done()
                self.refresh_status()

    def _process_job(self, job):
        audio_data = job["audio"]
        duration = job["duration"]
        mode = job["mode"]
        target = job["target"]
        selection = job.get("selection", "")
        overrides = job.get("overrides") or {}
        live_pipe = job.get("live_pipeline")

        t0 = time.perf_counter()
        pre_chunks = []
        merged_prefix = ""
        tail_has_overlap = False
        decode_audio = audio_data
        if live_pipe is not None and mode == "dictation":
            pre_chunks, tail_audio, merged_prefix, tail_has_overlap = live_pipe.finish(audio_data)
            if pre_chunks:
                decode_audio = tail_audio

        self.emit("pipeline_stage", {"stage": "stt", "mode": mode, "live_chunks": len(pre_chunks)})
        with self.engine_lock:
            t_stt0 = time.perf_counter()
            tail_raw, lang, prob = "", (overrides.get("language") or self.last_language or "en"), 0.0
            if len(decode_audio) >= int(0.08 * 16000) and float(max(abs(decode_audio.min()), abs(decode_audio.max()))) >= 0.001:
                tail_raw, lang, prob = self.stt.transcribe(
                    decode_audio, language=overrides.get("language"), skip_vad=False
                )
            stt_ms = int((time.perf_counter() - t_stt0) * 1000)
            if pre_chunks:
                log(f"[Tail] {len(decode_audio)/16000:.2f}s (overlap={tail_has_overlap}) -> {tail_raw!r} ({stt_ms}ms)")

            if pre_chunks:
                raw_text = merge_overlapping_transcripts(
                    merged_prefix, tail_raw, overlap_used=tail_has_overlap
                ).strip()
            else:
                raw_text = (tail_raw or "").strip()

            if not raw_text:
                log(f"[STT] No speech detected in {duration:.2f}s audio (STT {stt_ms}ms).")
                self.emit("pipeline_stage", {"stage": "idle", "stt_ms": stt_ms})
                if self.hud:
                    self.hud.set_state("info", "No speech detected", "", toast_seconds=1.4)
                return

            # Re-run language detection across the FULL merged transcript for Parakeet
            locked_lang = overrides.get("language") or self.config.get("language")
            if locked_lang in ALLOWED_LANGUAGES:
                lang, prob = locked_lang, 1.0
            elif self.stt.engine_name == "parakeet":
                prior = self.last_language or self.config.get("last_language") or "en"
                lang, prob = lang_detect.detect_language(raw_text, prior=prior)
            elif not tail_raw and pre_chunks:
                lang = pre_chunks[-1]["lang"]
                prob = pre_chunks[-1]["prob"]

            self.last_language = lang
            if self.config.get("last_language") != lang:
                self.config["last_language"] = lang
                if self.persist_config:
                    cfg_mod.save_config(self.config)

            used_llm = False
            snippet_trigger = ""
            t_llm0 = time.perf_counter()
            self.emit("pipeline_stage", {"stage": "llm", "stt_ms": stt_ms, "language": lang, "live_chunks": len(pre_chunks)})

            if mode == "command":
                if self.hud:
                    self.hud.set_state("processing", label="Rewriting selection")
                final_text = self.llm.rewrite_selection(selection, raw_text)
                used_llm = True
            else:
                # 1. Snippets (deterministic <1 ms, works for both single-pass and live-chunked)
                sn_text, snippet_trigger = (
                    text_rules.apply_snippets(raw_text, self.storage.list_snippets())
                    if self.config.get("snippets_enabled", True) else (raw_text, "")
                )
                if snippet_trigger and sn_text != raw_text:
                    final_text = sn_text
                    self.storage.note_snippet_use(snippet_trigger)
                else:
                    # 2. Single full-context AI cleanup pass over the complete merged transcript
                    if self.hud and self.llm.ai_mode != "off":
                        self.hud.set_state("processing", label="Polishing")
                    stats = {}
                    final_text = self.llm.clean_text(
                        raw_text, lang, verbose=False,
                        style=target.get("style", "clean"),
                        style_note=target.get("note", ""),
                        stats=stats,
                    )
                    used_llm = bool(stats.get("llm"))
            llm_ms = int((time.perf_counter() - t_llm0) * 1000)

        if not final_text:
            if self.hud:
                self.hud.set_state("idle")
            return

        t_ins0 = time.perf_counter()
        self.emit("pipeline_stage", {"stage": "insert", "stt_ms": stt_ms, "llm_ms": llm_ms, "used_llm": used_llm, "language": lang})
        self.inserter.insert_text(final_text)
        insert_ms = int((time.perf_counter() - t_ins0) * 1000)
        total_ms = int((time.perf_counter() - t0) * 1000)
        self.last_inserted_text = final_text
        self.emit("pipeline_stage", {
            "stage": "done", "stt_ms": stt_ms, "llm_ms": llm_ms,
            "insert_ms": insert_ms, "total_ms": total_ms,
            "used_llm": used_llm, "language": lang,
        })

        record = self.storage.record_dictation({
            "mode": mode,
            "raw_text": raw_text,
            "final_text": final_text,
            "language": lang,
            "lang_prob": prob,
            "engine": self.stt.engine_name,
            "model": self.stt.active_model_label(),
            "style": target.get("style", "clean"),
            "target_app": target.get("exe", ""),
            "target_title": target.get("title", ""),
            "audio_s": duration,
            "stt_ms": stt_ms,
            "llm_ms": llm_ms,
            "insert_ms": insert_ms,
            "total_ms": total_ms,
            "used_llm": used_llm,
            "snippet_trigger": snippet_trigger,
        })

        threading.Thread(target=self.play_sound, args=("success",), daemon=True).start()
        words = record["word_count"]
        if self.hud:
            toast_label = f"Snippet: {snippet_trigger}" if snippet_trigger else (
                "Rewrote selection" if mode == "command" else f"{words} word{'s' if words != 1 else ''}"
            )
            self.hud.set_state("success", toast_label, f"{total_ms / 1000:.2f}s", toast_seconds=1.5)

        self.emit("dictation", record)
        self.dictionary.note_usage(final_text)
        chunk_note = f" | {len(pre_chunks)} live chunks" if pre_chunks else ""
        log(f"[Done {total_ms}ms{chunk_note} | STT {stt_ms}ms | AI {llm_ms}ms | {lang}] {final_text!r}")

    def run_playground(self, raw_text, language=None, style="clean"):
        """Test cleanup, dictionary, snippets, and styles without pasting."""
        t0 = time.perf_counter()
        lang = language if language in ALLOWED_LANGUAGES else (self.config.get("last_language") or "en")
        with self.engine_lock:
            sn_text, snippet_trigger = (
                text_rules.apply_snippets(raw_text, self.storage.list_snippets())
                if self.config.get("snippets_enabled", True) else (raw_text, "")
            )
            stats = {}
            if snippet_trigger and sn_text != raw_text:
                final_text = sn_text
            else:
                final_text = self.llm.clean_text(raw_text, lang, verbose=False, style=style, stats=stats)
        ms = int((time.perf_counter() - t0) * 1000)
        return {
            "raw_text": raw_text,
            "final_text": final_text,
            "language": lang,
            "style": style,
            "used_llm": bool(stats.get("llm")),
            "snippet_trigger": snippet_trigger,
            "applied_corrections": stats.get("applied_corrections", []),
            "elapsed_ms": ms,
        }

    def learn_from_selection(self):
        if not self.last_inserted_text:
            threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
            if self.hud:
                self.hud.set_state("error", "Nothing dictated yet", "", toast_seconds=1.8)
            return []
        corrected = self.inserter.capture_selection()
        if not corrected or not corrected.strip():
            threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
            if self.hud:
                self.hud.set_state("error", "Select corrected text", "", toast_seconds=1.8)
            return []
        added = self.dictionary.learn_from_correction(self.last_inserted_text, corrected)
        if added:
            threading.Thread(target=self.play_sound, args=("success",), daemon=True).start()
            pair = f"{added[0][0]} -> {added[0][1]}"
            if self.hud:
                self.hud.set_state("success", f"Learned: {pair}", "", toast_seconds=2.2)
            self.emit("dictionary_updated", self.dictionary.snapshot())
            return added
        threading.Thread(target=self.play_sound, args=("error",), daemon=True).start()
        if self.hud:
            self.hud.set_state("info", "No new corrections", "", toast_seconds=1.6)
        return []

    def update_settings(self, updates):
        """Apply settings atomically, reloading audio/hotkeys/engines only when changed."""
        rebind_keys = False
        reconfig_audio = False
        reload_stt = False
        reload_llm = False

        hotkey_fields = {"hotkey", "hotkey_mode", "command_hotkey", "learn_hotkey", "meeting_hotkey", "custom_hotkeys"}
        audio_fields = {"mic_device", "instant_mic"}
        stt_fields = {"stt_engine", "whisper_model", "parakeet_threads", "whisper_threads"}
        llm_fields = {
            "ai_mode", "local_model", "cloud_provider", "cloud_model",
            "cloud_provider_models", "cloud_custom_base_url", "llm_threads",
        }

        norm_updates = dict(updates)
        if "cloud_custom_base_url" in norm_updates:
            norm_updates["cloud_custom_base_url"] = validate_custom_base_url(norm_updates["cloud_custom_base_url"])
        if "cloud_provider" in norm_updates:
            prov = normalize_cloud_provider(norm_updates["cloud_provider"])
            norm_updates["cloud_provider"] = prov
            if "cloud_model" not in norm_updates:
                pm = dict(self.config.get("cloud_provider_models") or {})
                norm_updates["cloud_model"] = pm.get(prov) or CLOUD_PROVIDERS[prov]["default_model"]
        if "cloud_model" in norm_updates:
            prov = normalize_cloud_provider(norm_updates.get("cloud_provider", self.config.get("cloud_provider", "gemini")))
            pm = dict(self.config.get("cloud_provider_models") or {})
            pm[prov] = str(norm_updates["cloud_model"] or "").strip()
            norm_updates["cloud_provider_models"] = pm

        for k, v in norm_updates.items():
            if k not in cfg_mod.DEFAULT_CONFIG:
                continue
            if self.config.get(k) != v:
                self.config[k] = v
                if k in hotkey_fields:
                    rebind_keys = True
                if k in audio_fields:
                    reconfig_audio = True
                if k in stt_fields:
                    reload_stt = True
                if k in llm_fields:
                    reload_llm = True

        if self.persist_config:
            cfg_mod.save_config(self.config)

        if "launch_at_login" in norm_updates:
            exe_path = os.path.join(BASE_DIR, "Speak.exe")
            if os.path.isfile(exe_path):
                launch_cmd = f'"{exe_path}"'
            else:
                vbs = os.path.join(BASE_DIR, "Speak.vbs")
                launch_cmd = f'wscript.exe "{vbs}"'
            cfg_mod.set_launch_at_login(bool(self.config["launch_at_login"]), launch_cmd)

        if rebind_keys:
            self.hotkey_rebind_event.set()
        if reconfig_audio:
            self.audio.reconfigure(device=self.config.get("mic_device"), instant_mic=self.config.get("instant_mic", True))
        if reload_stt or reload_llm:
            threading.Thread(
                target=self._reload_engines, args=(reload_stt, reload_llm), daemon=True
            ).start()

        self.emit("settings_updated", dict(self.config))
        self.refresh_status()
        return dict(self.config)

    def _reload_engines(self, reload_stt, reload_llm):
        try:
            if reload_stt:
                self._set_loading(True, "Switching speech engine")
                with self.engine_lock:
                    self.stt.load(progress_cb=self._on_download_progress)
                    self.stt.warm_up()
            if reload_llm:
                self._set_loading(True, "Switching local AI model")
                with self.engine_lock:
                    self.llm.load(progress_cb=self._on_download_progress)
                    self.llm.warm_up()
            self._set_loading(False, "Ready")
            self.emit("models_updated", self.get_models_state())
            self.refresh_status()
        except Exception as e:
            self._set_loading(False, f"Switch failed: {e}")
            log(f"[Engines] Reload failed: {e}", level="error")

    def toggle_engine_quick(self):
        nxt = "whisper" if self.config.get("stt_engine", "parakeet") == "parakeet" else "parakeet"
        self.update_settings({"stt_engine": nxt})

    def get_models_state(self):
        return {
            "stt": self.stt.model_inventory(),
            "llm": self.llm.model_inventory(),
            "active_stt": self.stt.engine_name,
            "active_stt_label": self.stt.active_model_label(),
            "active_llm": self.llm.model_key if self.llm.ai_mode == "local" else "off",
            "ai_mode": self.llm.ai_mode,
        }

    def get_state(self):
        cls, title, exe, _ = get_foreground_info()
        style, profile, _ = self.storage.match_app_style(exe, title, self.config.get("default_style", "clean"))
        prov = self.llm.cloud_provider
        prov_meta = CLOUD_PROVIDERS[prov]
        custom_url = str(self.config.get("cloud_custom_base_url") or "")
        # Never open any network socket or DNS lookup when running in Local or Off mode
        online = (
            is_internet_available(provider=prov, custom_base_url=custom_url, non_blocking=True)
            if self.llm.ai_mode == "cloud" else True
        )
        cloud_ok = (self.llm.ai_mode == "cloud" and online and self.llm.cloud_ready(prov, non_blocking=True))
        return {
            "recording": self.audio.is_recording,
            "recording_mode": self._recording_mode,
            "recording_seconds": round(self.audio.recording_seconds, 1),
            "processing": self.jobs.unfinished_tasks > 0,
            "meeting_recording": self.meetings.is_recording,
            "meeting_progress": dict(self.meetings.processing_status),
            "loading": dict(self.loading_status),
            "engine": self.stt.engine_name,
            "engine_label": self.stt.active_model_label(),
            "ai_mode": self.llm.ai_mode,
            "ai_effective_mode": ("off" if (self.llm.ai_mode == "cloud" and not online) else self.llm.ai_mode),
            "internet_online": online,
            "cloud_ready": cloud_ok,
            "llm_model": self.llm.cloud_model if self.llm.ai_mode == "cloud" else self.llm.model_key,
            "cloud_provider": prov,
            "cloud_provider_name": prov_meta["name"],
            "cloud_provider_short": prov_meta["short_name"],
            "cloud_providers": cloud_providers_catalog(),
            "cloud_model": self.llm.cloud_model,
            "cloud_models": self.llm.cached_models_for(prov),
            "cloud_keys": cloud_keys_summary(),
            "cloud_custom_base_url": custom_url,
            "meeting_cloud_ai": bool(self.config.get("meeting_cloud_ai", False)),
            "gemini_key_set": bool(get_gemini_api_key()),
            "gemini_key_storage": gemini_key_storage_label(),
            "live_transcription": bool(self.config.get("live_transcription", True)),
            "language": self.config.get("language") or "auto",
            "last_language": self.last_language,
            "hotkey": self.config.get("hotkey", "<"),
            "hotkey_mode": self.config.get("hotkey_mode", "hold"),
            "command_hotkey": self.config.get("command_hotkey", "CTRL+ALT+E"),
            "learn_hotkey": self.config.get("learn_hotkey", "CTRL+ALT+L"),
            "meeting_hotkey": self.config.get("meeting_hotkey", "CTRL+ALT+M"),
            "hotkey_status": list(self.hotkey_status),
            "foreground": {"exe": exe or cls, "title": title[:80], "style": style, "profile": profile},
            "config": dict(self.config),
            "devices": list_input_devices(),
            "active_mic": self.audio.active_device_info(),
            "mic_testing": self.audio.is_testing,
        }

    def refresh_status(self):
        if not self.running:
            return
        if self.tray is not None:
            if self.audio.is_recording:
                st = "command" if self._recording_mode == "command" else "recording"
            elif self.meetings.is_recording:
                st = "meeting"
            elif self.jobs.unfinished_tasks or self.meetings.jobs.unfinished_tasks:
                st = "working"
            else:
                st = "idle"
            self.tray.set_state(st)
        self.emit("state", self.get_state())

    # ---- Win32 Hotkey Listener & Tray Pump ---------------------------------

    def _normalize_key(self, key_str):
        k = str(key_str or "<").strip().lstrip("^").strip()
        if k in ("<", "LESS"):
            return "<"
        if k in (">", "GREATER"):
            return ">"
        if k in ("<>", "><", "BOTH"):
            return "<>"
        return k.upper()

    def _parse_combo(self, combo):
        raw = str(combo or "").strip()
        if raw in ("<", "LESS"):
            return MOD_NONE, 0xE2
        if raw in (">", "GREATER"):
            return MOD_SHIFT, 0xE2
        parts = [p.strip() for p in raw.upper().split("+") if p.strip()]
        if not parts:
            return None
        mods = 0
        for p in parts[:-1]:
            if p in ("CTRL", "CONTROL"):
                mods |= MOD_CONTROL
            elif p == "ALT":
                mods |= MOD_ALT
            elif p == "SHIFT":
                mods |= MOD_SHIFT
        key = parts[-1]
        if key in ("<", "LESS"):
            return mods, 0xE2
        if key == "TAB":
            return mods, 0x09
        if key == "ENTER":
            return mods, 0x0D
        if key in FUNCTION_KEYS:
            return mods, FUNCTION_KEYS[key]
        if len(key) == 1 and key.isalnum():
            return mods, ord(key)
        return None

    def _register_hotkeys(self):
        self.registered_ids = []
        self.hotkey_vks = {}
        self.custom_hotkey_map = {}
        self.hotkey_status = []
        binds = []
        hk = self._normalize_key(self.config.get("hotkey", "<"))
        if hk == "<":
            binds.append((1, MOD_NONE | MOD_NOREPEAT, 0xE2, "Dictation (<)", "<"))
            binds.append((2, MOD_SHIFT | MOD_NOREPEAT, 0xBC, "Dictation (US <)", "SHIFT+,"))
        elif hk == ">":
            binds.append((1, MOD_SHIFT | MOD_NOREPEAT, 0xE2, "Dictation (>)", ">"))
            binds.append((2, MOD_SHIFT | MOD_NOREPEAT, 0xBE, "Dictation (US >)", "SHIFT+."))
        elif hk == "<>":
            binds.append((1, MOD_NONE | MOD_NOREPEAT, 0xE2, "Dictation (<)", "<"))
            binds.append((2, MOD_SHIFT | MOD_NOREPEAT, 0xE2, "Dictation (>)", ">"))
        elif hk in FUNCTION_KEYS:
            binds.append((1, MOD_NONE | MOD_NOREPEAT, FUNCTION_KEYS[hk], f"Dictation ({hk})", hk))
        else:
            parsed = self._parse_combo(hk)
            if parsed:
                binds.append((1, parsed[0] | MOD_NOREPEAT, parsed[1], f"Dictation ({hk})", hk))
            elif len(hk) == 1:
                binds.append((1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord(hk), f"Dictation (Ctrl+Alt+{hk})", f"CTRL+ALT+{hk}"))

        for hid, label, key_name in (
            (self.COMMAND_HOTKEY_ID, "Voice command", self.config.get("command_hotkey", "CTRL+ALT+E")),
            (self.LEARN_HOTKEY_ID, "Learn correction", self.config.get("learn_hotkey", "CTRL+ALT+L")),
            (self.MEETING_HOTKEY_ID, "Record meeting", self.config.get("meeting_hotkey", "CTRL+ALT+M")),
        ):
            parsed = self._parse_combo(key_name)
            if parsed:
                binds.append((hid, parsed[0] | MOD_NOREPEAT, parsed[1], label, str(key_name)))

        # Custom user-defined hotkeys (IDs 100+)
        next_cid = 100
        for item in self.config.get("custom_hotkeys") or []:
            if not isinstance(item, dict) or not item.get("enabled", True):
                continue
            parsed = self._parse_combo(item.get("hotkey"))
            if not parsed:
                self.hotkey_status.append({
                    "id": item.get("id", ""), "name": item.get("name", "Custom"),
                    "hotkey": item.get("hotkey", ""), "active": False, "error": "Unrecognized key combination",
                })
                continue
            hid = next_cid
            next_cid += 1
            self.custom_hotkey_map[hid] = item
            binds.append((hid, parsed[0] | MOD_NOREPEAT, parsed[1], item.get("name") or item.get("action", "Custom"), item.get("hotkey", "")))

        dict_ok = 0
        for hid, mods, vk, desc, raw_key in binds:
            if _user32.RegisterHotKey(None, hid, mods, vk):
                self.registered_ids.append(hid)
                self.hotkey_vks[hid] = vk
                if hid < self.COMMAND_HOTKEY_ID:
                    dict_ok += 1
                self.hotkey_status.append({"id": hid, "name": desc, "hotkey": raw_key, "active": True, "error": ""})
                log(f"[Hotkey] Active: {desc} [{raw_key}]")
            else:
                self.hotkey_status.append({"id": hid, "name": desc, "hotkey": raw_key, "active": False, "error": "Already used by another app"})
                log(f"[Hotkey] Could not bind {desc} [{raw_key}] (already used by another app).", level="warning")

        if dict_ok == 0:
            if _user32.RegisterHotKey(None, 1, MOD_NONE | MOD_NOREPEAT, FUNCTION_KEYS["F8"]):
                self.registered_ids.append(1)
                self.hotkey_vks[1] = FUNCTION_KEYS["F8"]
                self.hotkey_status.append({"id": 1, "name": "Dictation fallback", "hotkey": "F8", "active": True, "error": ""})
                log("[Hotkey] Fallback active: F8")

    def _run_custom_hotkey(self, item, vk):
        action = str(item.get("action", "dictate")).lower()
        param = str(item.get("param") or "").strip()
        if action in ("dictate", "dictate_lang", "dictate_style"):
            overrides = {}
            if action == "dictate_lang":
                overrides["language"] = param or "en"
            elif action == "dictate_style":
                overrides["style"] = param or "clean"
            if self.config.get("hotkey_mode", "hold") == "hold":
                self._hold_to_talk(vk, overrides=overrides)
            elif self.audio.is_recording:
                self.stop_recording()
            else:
                self.start_recording(mode="dictation", overrides=overrides)
            return
        elif action == "snippet":
            for sn in self.storage.list_snippets():
                if sn["trigger"].lower() == param.lower():
                    self.inserter.insert_text(sn["expansion"])
                    self.storage.note_snippet_use(sn["trigger"])
                    if self.hud:
                        self.hud.set_state("success", f"Snippet: {sn['trigger']}", "", toast_seconds=1.4)
                    return
            if self.hud:
                self.hud.set_state("error", "Snippet not found", param[:12], toast_seconds=1.8)
        elif action == "command":
            self.start_voice_command()
        elif action == "meeting":
            self.meetings.toggle_recording()
        elif action == "toggle_engine":
            self.toggle_engine_quick()
        elif action == "studio":
            self.open_studio()

    def _unregister_hotkeys(self):
        for hid in self.registered_ids:
            try:
                _user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self.registered_ids = []

    def _hold_to_talk(self, vk, overrides=None):
        if self.audio.is_recording:
            self.stop_recording()
            return
        pressed = time.monotonic()
        if not self.start_recording(mode="dictation", overrides=overrides):
            return
        if vk is None:
            return
        if not (_user32.GetAsyncKeyState(vk) & 0x8000):
            return
        self._holding = True
        try:
            while self.audio.is_recording and (_user32.GetAsyncKeyState(vk) & 0x8000):
                time.sleep(0.015)
        finally:
            self._holding = False
        if self.audio.is_recording and (time.monotonic() - pressed) >= self.HOLD_SECONDS:
            self.stop_recording()

    def _listener_loop(self):
        self._register_hotkeys()
        if self.config.get("tray_icon", True):
            self.tray = TrayIcon({
                "dictation": lambda: threading.Thread(target=self.toggle_recording, daemon=True).start(),
                "command": lambda: threading.Thread(target=self.start_voice_command, daemon=True).start(),
                "meeting": lambda: threading.Thread(target=self.meetings.toggle_recording, daemon=True).start(),
                "toggle_engine": lambda: threading.Thread(target=self.toggle_engine_quick, daemon=True).start(),
                "studio": self.open_studio,
                "quit": self._quit_from_tray,
                "status": lambda: {
                    "recording": self.audio.is_recording,
                    "meeting": self.meetings.is_recording,
                    "engine": self.stt.engine_name,
                },
            })
            if not self.tray.create():
                self.tray = None

        msg = wintypes.MSG()
        while self.running:
            if self.hotkey_rebind_event.is_set():
                self.hotkey_rebind_event.clear()
                self._unregister_hotkeys()
                self._register_hotkeys()
            while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == WM_HOTKEY:
                    hid = msg.wParam
                    log(f"[Hotkey] Triggered id={hid} mode={self.config.get('hotkey_mode', 'hold')}")
                    if hid in self.custom_hotkey_map:
                        item = self.custom_hotkey_map[hid]
                        vk = self.hotkey_vks.get(hid)
                        threading.Thread(target=self._run_custom_hotkey, args=(item, vk), daemon=True).start()
                    elif hid == self.COMMAND_HOTKEY_ID:
                        threading.Thread(target=self.start_voice_command, daemon=True).start()
                    elif hid == self.LEARN_HOTKEY_ID:
                        threading.Thread(target=self.learn_from_selection, daemon=True).start()
                    elif hid == self.MEETING_HOTKEY_ID:
                        threading.Thread(target=self.meetings.toggle_recording, daemon=True).start()
                    elif self.config.get("hotkey_mode", "hold") == "hold":
                        vk = self.hotkey_vks.get(hid)
                        threading.Thread(target=self._hold_to_talk, args=(vk,), daemon=True).start()
                    else:
                        threading.Thread(target=self.toggle_recording, daemon=True).start()
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.015)

        self._unregister_hotkeys()
        if self.tray is not None:
            self.tray.destroy()

    def _quit_from_tray(self):
        if self._quit_hook:
            try:
                self._quit_hook()
            except Exception:
                pass
        self.shutdown()
        os._exit(0)

    def shutdown(self):
        with self._state_lock:
            if self._shut_down:
                return
            self._shut_down = True
        self.running = False
        if self.tray is not None:
            self.tray.remove()
        self._unregister_hotkeys()
        if self._hotplug is not None:
            self._hotplug.stop()
            self._hotplug = None
        if self.audio.is_recording:
            self.stop_recording()
        self.audio.shutdown()
        self.meetings.shutdown()
        if self.hud:
            self.hud.stop()
        self.inserter.flush_clipboard_restore()
        try:
            self.jobs.put(None)
        except Exception:
            pass
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        log("[Speak] Shutdown complete.")


# Backward-compatible alias
SpeakV2Controller = SpeakController
