# CLAUDE.md

Maintainer guide for Speak (repository root).

## Architecture

Speak is a standalone Windows voice dictation and meeting studio desktop app (zero console window, zero admin rights, 100% offline by default, optional BYOK Cloud AI).

- **`speak.py` / `speak.pyw` / `Speak.vbs` / `Launch Speak.cmd`**: Zero-console desktop launchers. Single-instance Win32 mutex (`Speak_SingleInstance_Mutex`) focuses the existing Studio window if launched twice.
- **`native/SpeakHost.cs` / `native/build_host.ps1`**: Frameless Win11 WebView2 C# desktop host source compiled locally to `Speak.exe` (gitignored) using Windows' built-in `csc.exe` and Microsoft's official WebView2 NuGet package. Falls back cleanly to Edge `--app`.
- **`speak_app/paths.py`**: Shared paths, one-time legacy data migration (`speak_dictionary.json`, `speak_voice.json`, `speak_v2.db` -> `data/`), logging, and typed 64-bit Win32 handles.
- **`speak_app/config.py`**: Atomic JSON config (`data/config.json`) and user-space HKCU startup toggle (`Speak`, cleaning up legacy `SpeakV2`).
- **`speak_app/vault.py`**: Windows Credential Manager (DPAPI) per-provider secret storage (`Speak:GeminiApiKey`, `Speak:OpenAIApiKey`, `Speak:ClaudeApiKey`, `Speak:DeepSeekApiKey`, `Speak:CustomApiKey`) with transparent migration from `SpeakV2:GeminiApiKey`.
- **`speak_app/storage.py`**: SQLite (`data/speak.db`, WAL mode) for dictation history, stage latency telemetry, voice snippets, and app-aware style profiles.
- **`speak_app/stt_engine.py`**: Multi-engine offline STT.
  - Default: **NVIDIA Parakeet TDT 0.6B v3** (`sherpa-onnx` int8 ONNX, SHA-256 verified) with Silero-VAD silence trimming and 28 s chunking.
  - Secondary: **Faster-Whisper** (`tiny` to `large-v3`) with single-pass encoder cache and 4-language restriction.
- **`speak_app/lang_detect.py`**: Sub-millisecond offline EN/DA/DE/FR detector for Parakeet output.
- **`speak_app/llm_engine.py`**: Local Gemma 4 E2B or Qwen3 1.7B via `llama-cpp-python` (disk KV-cache persistence, zero prefix invalidation) plus opt-in multi-provider Cloud AI (`gemini`, `openai`, `claude`, `deepseek`, `custom` OpenAI-compatible) using stdlib `urllib.request`, faithfulness guard, and Voice Command rewrite (`rewrite_selection`). Meetings remain local unless `meeting_cloud_ai` is enabled.
- **`speak_app/text_rules.py`**: Deterministic rules (multilingual fillers, spoken commands, snippets, casual/clean/formal/technical/verbatim post-processing, faithfulness guard, hallucination filter).
- **`speak_app/dictionary.py`**: Personal vocabulary and LCS auto-learning (`extract_corrections`).
- **`speak_app/audio.py`**: Pre-warmed 220 ms pre-roll ring-buffer microphone engine, 18-band FFT spectrum visualizer feed, `DeviceHotplugWatcher`, and `SilenceWatcher`.
- **`speak_app/insertion.py`**: Universal Win32 `SendInput` Unicode typing and clipboard paste with async clipboard restore, foreground window detection, and safe selection capture.
- **`speak_app/hud_overlay.py`**: Native Win32 `WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED` floating HUD capsule rendered with 2x supersampled Pillow + `UpdateLayeredWindow`. Never steals keyboard focus.
- **`speak_app/tray.py`**: Pure Win32 notification-area icon and context menu; generates crisp XWSpace-styled `assets/speak.ico` and `assets/speak.png`.
- **`speak_app/meeting.py`**: Dual-channel meeting recorder (mic + WASAPI loopback), sherpa-onnx pyannote + NeMo TitaNet diarization, voice enrollment, local or opt-in cloud minutes generation, Markdown parser, and atomic speaker renaming.
- **`speak_app/app.py`**: Central `SpeakController` (hotkeys, worker queue, `engine_lock`, HUD, tray, SSE event bus).
- **`speak_app/server.py`**: Localhost `127.0.0.1` REST + SSE server with per-session cryptographic token and Edge `--app` fallback launcher.
- **`ui/`**: Speak Studio desktop app built on the XWSpace design system (`ui/xwspace/`, `ui/index.html`, `ui/app.css`, `ui/app.js`).

## Concurrency rule

`ctrl.engine_lock` (`RLock`) serializes all inference and model loads across `ctrl.stt` and `ctrl.llm`. The dictation worker, playground endpoint, model reloader, and meeting transcription each acquire `ctrl.engine_lock` per unit of work.

## Commands

```powershell
# Run unit & API tests
python -X utf8 -m unittest discover -s tests -v

# Run 33-clip multilingual speed & accuracy benchmark
python -X utf8 bench/run_bench.py --engine parakeet --ai-mode local

# Build native Win11 WebView2 host locally (Speak.exe, gitignored)
powershell -NoProfile -ExecutionPolicy Bypass -File native\build_host.ps1

# Launch Speak (zero console)
.\Speak.exe
# or
wscript.exe Speak.vbs

# Create Desktop and Start Menu shortcuts (user space, no admin)
python -X utf8 speak.py --create-shortcuts
```
