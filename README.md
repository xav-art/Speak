<div align="center">

<img src="assets/speak.png" alt="Speak logo" width="92">

# Speak

### Private, sub-second voice dictation and meeting studio for Windows.

Hold a key, speak naturally, and clean formatted text appears at your cursor in any app.<br>
**100% offline by default on your laptop CPU**, with optional BYOK Cloud AI (**Gemini, OpenAI, Claude, DeepSeek, or any OpenAI-compatible endpoint**).

[![Platform](https://img.shields.io/badge/Windows-10%20%7C%2011%20(x64)-0078D6?style=flat-square&logo=windows&logoColor=white)](#install)
[![Python](https://img.shields.io/badge/Python-3.10%20--%203.13-3776AB?style=flat-square&logo=python&logoColor=white)](#for-developers)
[![Privacy](https://img.shields.io/badge/Default-100%25%20Offline-2E7D32?style=flat-square)](#privacy-and-security)
[![Cloud AI](https://img.shields.io/badge/Cloud%20AI-Optional%20BYOK-E0A07A?style=flat-square)](#ai-formatting-local-or-cloud-byok)
[![No Admin](https://img.shields.io/badge/Admin%20Rights-Not%20Needed-124E66?style=flat-square)](#install)
[![License](https://img.shields.io/badge/License-MIT-555555?style=flat-square)](LICENSE)

<p>
  <a href="#why-speak">Why Speak</a> &middot;
  <a href="#install">Quick Install</a> &middot;
  <a href="#ai-formatting-local-or-cloud-byok">AI Formatting</a> &middot;
  <a href="#meeting-studio">Meetings</a> &middot;
  <a href="#measured-cpu-benchmarks">Benchmarks</a> &middot;
  <a href="#privacy-and-security">Privacy</a> &middot;
  <a href="#for-developers">Developers</a>
</p>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/screenshots/studio-light-observatory.png">
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/studio-observatory.png">
  <img src="docs/screenshots/studio-observatory.png" alt="Speak Studio Observatory showing live telemetry, latency charts, and multilingual dictations" width="100%">
</picture>

</div>

---

## Why Speak?

Most desktop voice dictation tools charge monthly subscriptions, send every microphone recording to remote servers, or lag for 5 to 10 seconds on a laptop CPU.

**Speak** runs as a zero-terminal native Windows desktop app with a **Wispr-style floating HUD capsule**, a **sub-second local speech engine (NVIDIA Parakeet TDT 0.6B v3)**, a **local LLM cleanup pipeline (Gemma 4 E2B / Qwen3 1.7B)**, and a full **dual-channel Meeting Studio**. Everything runs locally on CPU with no account, no subscription, and no administrator rights.

If you want faster or larger formatting models, you can optionally connect your own API key for **Google Gemini, OpenAI, Anthropic Claude, DeepSeek, Groq, OpenRouter, Ollama, or LM Studio**, stored encrypted in Windows Credential Manager (DPAPI). Even in Cloud AI mode, **audio stays 100% on your PC** and **meetings remain 100% local unless you explicitly opt in**.

<div align="center">
  <img src="docs/screenshots/hud-capsule-showcase.png" alt="Speak Floating HUD Capsule states: Dictating, Voice Command, Transcribing, and Inserted latency flash" width="100%">
</div>

### Highlights

| Capability | What Speak does |
| :--- | :--- |
| **Sub-second CPU dictation** | **NVIDIA Parakeet TDT 0.6B v3** (`sherpa-onnx` int8) transcribes short phrases in **0.76 s median** on a laptop CPU (14x faster than Whisper `medium`). Switch to **Faster-Whisper** (`tiny` to `large-v3`) in one click when you need maximum Danish accuracy. |
| **Zero-focus-steal Floating HUD** | Pure Win32 layered window (`WS_EX_NOACTIVATE`) with a live 18-band FFT spectrum visualizer, active app style badge, click-to-cancel, and completion latency flash. Never steals cursor focus from your editor or browser. |
| **Instant-wake pre-roll mic** | Keeps a lightweight 220 ms WASAPI ring buffer warm so opening syllables are never clipped when you press the hotkey. Handles USB and Bluetooth headset hot-plugging live. |
| **Hold-to-talk or tap-to-toggle** | Hold **`<`** while speaking and release to insert; a quick tap toggles hands-free recording. Works in Outlook, Teams, Slack, browsers, Word, VS Code, and terminals. |
| **Voice Command (`Ctrl+Alt+E`)** | Highlight text in any app, press **`Ctrl+Alt+E`**, and say *"make this shorter and more polite"* or *"translate to Danish"* to rewrite the selection in place. |
| **Local or Cloud BYOK AI** | Removes fillers (*um, uh, øh, altså, äh, euh*), collapses stutters, applies self-corrections (*"Tuesday, no wait, Thursday"*), and formats paragraphs using **Local Gemma 4 / Qwen 3** or your own **Gemini, OpenAI, Claude, DeepSeek, or Custom** endpoint. |
| **App-Aware Styles & Snippets** | Automatically adapts formatting per active window (`Formal` in Outlook/CRM, `Casual` in Slack/Teams, `Technical` in VS Code/terminals) and expands spoken voice snippets in under 1 ms. |
| **Personal Dictionary & Teaching** | Prime speech recognition with names and jargon, auto-learn from edits (`Ctrl+Alt+L` or inline in History), and enforce exact casing (`PostgreSQL`, `Aarhus`, `OAuth2`). |
| **Offline Meeting Studio** | Dual-channel recording (microphone + WASAPI call loopback) with speaker diarization (`pyannote` + `NeMo TitaNet`), 18-second voice enrollment (`Me` vs `Person 1`), Markdown minutes, and one-click speaker renaming. |
| **Native Win11 Desktop Studio** | Frameless dark and light Observatory UI with custom titlebar, `Ctrl+K` command palette, system tray hide/restore, full-text SQLite history, and live latency telemetry. |

---

## Install

### One-line PowerShell install (recommended, no admin rights)

1. Open **PowerShell** from the Start Menu.
2. Paste this line and press **Enter**:

```powershell
irm https://raw.githubusercontent.com/xav-art/Speak/main/install.ps1 | iex
```

3. Wait 5 to 12 minutes on first install. Speak installs into `%LOCALAPPDATA%\Speak` with its own private `.venv`, downloads the SHA-256-verified speech and AI models, compiles the native Win11 WebView2 host locally using Windows' built-in C# compiler, creates Desktop and Start Menu icons, and launches automatically.

Running the same command later updates Speak in place while keeping your settings, history, personal dictionary, voice fingerprint, and downloaded models.

> **Zero prebuilt `.exe` in GitHub**: This repository contains zero unsigned executables. During setup, `install.ps1` compiles `native/SpeakHost.cs` locally using Windows' built-in .NET compiler (`csc.exe`) and Microsoft's official WebView2 NuGet package. If offline or restricted, Speak falls back automatically to Microsoft Edge `--app` standalone desktop mode.

<details>
<summary><strong>Install from ZIP, Requirements, and Uninstall</strong></summary>

#### From a ZIP file
1. Click **Code > Download ZIP** on this repository and extract it (for example `C:\Users\<you>\Speak`).
2. Double-click **`setup.cmd`**. Setup removes the Windows download mark automatically so future launches never prompt.

#### System requirements
- **OS**: Windows 10 or Windows 11 (64-bit)
- **Privileges**: Standard user account (zero admin rights, no drivers, no system services)
- **Disk**: ~4.2 GB free (Parakeet TDT v3 ~640 MB + Gemma 4 E2B ~3.1 GB + Python environment; ~1.1 GB less with Qwen3 1.7B, or ~3.1 GB less if using Cloud AI or AI Off)
- **RAM**: 8 GB minimum (16 GB recommended when running local Gemma 4 E2B alongside meetings)
- **Network**: Required during initial setup only (and optionally if you enable a Cloud AI provider)

#### Uninstall
Open the Start Menu and select **Uninstall Speak** (or double-click `uninstall.cmd`). It removes shortcuts, the startup entry, and the PATH entry, and asks whether to keep your `data/` folder (dictionary, settings, history, voice profile).

</details>

---

## How it works

```mermaid
flowchart LR
    A["Hold &lt; or Ctrl+Alt+E<br/>220 ms pre-roll mic"] --> B["Offline Speech-to-Text<br/>Parakeet TDT v3 / Whisper"]
    B --> C["Dictionary, Snippets<br/>&amp; App Style Match"]
    C --> D{"Clean phrase?"}
    D -- "Yes (fast-path)" --> F["Insert at Cursor<br/>SendInput / Clipboard"]
    D -- "Needs cleanup" --> E["AI Formatter + Faithfulness Guard<br/>Local Gemma 4 / Qwen 3 or Opt-in Cloud"]
    E --> F
```

Short, already-clean phrases skip the LLM automatically (fast-path) and insert in under a second. Long dictations over 20 seconds are transcribed incrementally at natural pauses while you keep speaking, then stitched cleanly with overlap healing before a single formatting pass. Every AI output passes through a **faithfulness guard** that rejects dropped words, hallucinated additions, inverted negations, or altered numbers.

---

## AI Formatting: Local or Cloud (BYOK)

Speak ships with **Local AI (Gemma 4 E2B)** enabled by default so nothing leaves your computer. Whenever you prefer frontier models, faster cloud formatting, or a local model server you already run, switch **AI cleanup mode** to **Cloud opt-in** in **Settings > Language & AI**:

| Provider | Included presets & live sync | Auth & Vault slot | Notes |
| :--- | :--- | :--- | :--- |
| **Local AI (Default)** | `Gemma 4 E2B`, `Qwen3 1.7B` | None (100% offline CPU) | Disk KV-cache persistence (~0.2 s warm start). Zero API cost. |
| **Google Gemini** | `Auto (fastest Flash-Lite)`, `gemini-2.5-flash-lite`, `gemini-2.5-flash`, `gemini-2.0-flash` | `Speak:GeminiApiKey` (DPAPI) | Thinking budget disabled for minimum dictation latency (~250 ms). |
| **OpenAI** | `gpt-4.1-nano`, `gpt-4.1-mini`, `gpt-4o-mini`, `gpt-4.1`, `gpt-4o` + live `/v1/models` | `Speak:OpenAIApiKey` (DPAPI) | Auto-adapts `max_completion_tokens` for reasoning / GPT-5 models. |
| **Anthropic Claude** | `claude-haiku-4-5`, `claude-sonnet-4-5`, `claude-3-5-haiku-latest` + live `/v1/models` | `Speak:ClaudeApiKey` (DPAPI) | Native `/v1/messages` adapter; crisp correspondence formatting. |
| **DeepSeek** | `deepseek-chat` (V3), `deepseek-reasoner` (R1) + live `/models` | `Speak:DeepSeekApiKey` (DPAPI) | Automatically strips `<think>` blocks from reasoning models. |
| **Custom (OpenAI-compatible)** | Any model ID + live `/models` discovery | `Speak:CustomApiKey` (optional for localhost) | Works with **Groq**, **OpenRouter**, **Mistral**, **Ollama** (`http://localhost:11434/v1`), and **LM Studio** (`http://localhost:1234/v1`). |

- **Zero extra packages**: All cloud adapters use Python's standard library `urllib.request` over HTTPS.
- **DPAPI Credential Vault**: Every provider key is stored encrypted in Windows Credential Manager tied to your Windows user login. Keys are never written to `config.json`, environment variables, or logs.
- **Automatic offline safety**: If you lose internet access, Cloud AI switches off cleanly with zero lag and falls back to deterministic offline cleanup. Localhost custom URLs (Ollama / LM Studio) work fully offline.
- **Independent Meeting Privacy Toggle**: Turning on Cloud AI for quick dictations does **not** send recorded meetings to the cloud. Meetings stay on local Gemma 4 / Qwen 3 unless you explicitly enable **Allow Cloud AI for meeting transcripts and summaries**.

<div align="center">
  <img src="docs/screenshots/studio-ai-settings.png" alt="Settings Language and AI view showing multi-provider Cloud AI selector, DPAPI Credential Vault, and Meeting privacy toggle" width="100%">
</div>

---

## Feature Tour

### History Inspector & Inline Dictionary Teaching

Every dictation is indexed locally in SQLite (`data/speak.db`) with full-text search, language filters (`EN`, `DA`, `DE`, `FR`), raw vs cleaned diff, and per-stage latency telemetry (`STT ms`, `AI ms`, `Total`). Fix any misheard proper noun directly in the inspector and click **Save & teach** (or select a corrected sentence in any app and press **`Ctrl+Alt+L`**) to add a permanent correction rule to your Personal Dictionary.

<div align="center">
  <img src="docs/screenshots/studio-history-inspector.png" alt="Dictation history master-detail inspector showing raw speech transcript versus formatted output and inline dictionary teaching" width="100%">
</div>

### Meeting Studio

Press **`Ctrl+Alt+M`** (or click **Record meeting**) to capture Teams, Zoom, Meet, or in-room meetings without any bot joining your call. Speak records your microphone and WASAPI system loopback audio in parallel, handles headset disconnects and clock drift, separates speakers with `sherpa-onnx` (`pyannote` + `NeMo TitaNet`), labels your own voice as **Me** from an 18-second voice fingerprint, and writes structured Markdown transcripts with **Summary**, **Decisions**, and **Action items** to your local `Documents\Speak Meetings` folder. Rename `Person 1` to a real name in one click.

<div align="center">
  <img src="docs/screenshots/studio-meetings.png" alt="Meeting Studio showing saved transcripts, summary, speaker rename controls, and multilingual speaker turns" width="100%">
</div>

### Multi-Engine Speech-to-Text & Cleanup Playground

Switch between **NVIDIA Parakeet TDT 0.6B v3** and any **Faster-Whisper** size (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `large-v3`), or test formatting rules, spoken commands, dictionary corrections, and styles live in the **Cleanup Playground** without pasting into another app.

<div align="center">
  <img src="docs/screenshots/studio-engines-playground.png" alt="Engines tab showing CPU latency benchmark chart, local STT and LLM inventory, and live Cleanup Playground" width="100%">
</div>

### Dark & Light Observatory Themes

Built on an accessible WCAG 2.2 AA design system with live orbital telemetry, a visible **Pause motion** control, and instant dark/light theme switching synced to Windows 11 DWM window chrome.

| Dark Observatory (default) | Light Observatory |
| :---: | :---: |
| ![Speak Dark Observatory](docs/screenshots/studio-observatory.png) | ![Speak Light Observatory](docs/screenshots/studio-light-observatory.png) |

---

## Measured CPU Benchmarks

Measured on an **Intel Core Ultra 7 265U** (CPU `int8`, zero GPU) across Speak's 33-clip synthetic multilingual corpus (`en`, `da`, `de`, `fr`, plus 3 silence clips) using `bench/run_bench.py`:

| Speech Engine | Load + warm-up | Short-phrase STT median | Full-corpus STT median | `en` WER | `fr` WER | `de` WER | `da` WER | Silence phantoms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Parakeet TDT 0.6B v3** *(default)* | **8.10 s** | **0.76 s** | **1.49 s** | **4.35%** *(0.0% short)* | **4.00%** *(0.0% short)* | 10.20% | 45.57% | **0 / 3** *(24 ms)* |
| Faster-Whisper `base` | 1.53 s | 1.72 s | 1.72 s | 7.26% | 6.00% | 30.61% | 44.44% | 0 / 3 |
| Faster-Whisper `small` *(meetings)* | 6.02 s | 4.38 s | 4.38 s | **0.81%** | 8.00% | 10.20% | 38.27% | 0 / 3 |
| Faster-Whisper `medium` | 15.79 s | 10.61 s | 10.61 s | **0.81%** | **4.00%** | 8.16% | **8.64%** | 0 / 3 |
| Faster-Whisper `large-v3-turbo` | 23.59 s | 18.90 s | 18.90 s | **0.81%** | **4.00%** | **4.08%** | 12.35% | 0 / 3 |

**Practical recommendation**: Keep **Parakeet TDT 0.6B v3** active for near-instant English, French, and German dictation (**14x faster** than Whisper `medium` on short phrases). For heavy Danish dictation, switch to **Faster-Whisper `medium`** in one click from the system tray menu or **Engines** tab.

---

## Keyboard Shortcuts & Spoken Commands

### Global Shortcuts

| Shortcut | Action |
| :--- | :--- |
| **`<`** | Hold to dictate and release to insert (or quick tap to toggle) |
| **`Ctrl+Alt+E`** | **Voice Command**: rewrite currently selected text by spoken instruction |
| **`Ctrl+Alt+L`** | **Learn correction**: teach Speak from a fixed sentence you highlight |
| **`Ctrl+Alt+M`** | Start or stop a **Meeting Studio** recording |
| **`Ctrl+K`** *(in Studio)* | Open the Command Palette |
| **Custom hotkeys** | Add any combo in **Settings > Custom hotkeys** (language lock, style override, snippet insert, engine switch, or Studio focus) with live Windows binding status |

### Spoken Formatting Commands (EN, DA, DE, FR)

| English | Danish | German | French | Result |
| :--- | :--- | :--- | :--- | :--- |
| *new line*, *next line* | *ny linje* | *neue Zeile* | *à la ligne*, *nouvelle ligne* | Line break |
| *new paragraph* | *nyt afsnit* | *neuer Absatz* | *nouveau paragraphe* | Blank line |
| *bullet point* | *punkt* | *Aufzählungspunkt* | *puce* | New list item (`- `) |
| *scratch that*, *delete that* | *slet det* | *streich das* | *efface ça* | Deletes the previous sentence |
| *no wait*, *sorry* | *nej vent* | *nein warte* | *non attends* | Keeps only the correction (*"Tuesday, no wait, Thursday"* -> *"Thursday"*) |

---

## Privacy and Security

- **100% local by default**: Audio capture, Silero VAD, Parakeet/Whisper STT, Gemma 4 / Qwen 3 cleanup, speaker diarization, SQLite history (`data/speak.db`), dictionary (`data/dictionary.json`), and numeric voice embeddings (`data/voice.json`) stay strictly on your PC. Zero telemetry, zero analytics, zero accounts.
- **Zero idle network calls**: In Local or Off mode, Speak never opens outbound sockets or DNS queries at runtime.
- **Hardened localhost Studio server**: Binds strictly to `127.0.0.1` and requires a per-session cryptographic bearer token (`X-Speak-Token`).
- **Encrypted BYOK credentials**: Opt-in Cloud AI keys are stored exclusively in Windows Credential Manager using DPAPI (`CredWriteW` / `CredReadW`), never in `config.json`, environment variables, or logs.
- **Meeting audio hygiene**: Meeting audio is stored locally in `recordings/` during processing and deleted automatically once the Markdown transcript is written (unless `meeting_keep_audio` is enabled). Transcripts save to your local `%USERPROFILE%\Documents\Speak Meetings` folder, bypassing OneDrive sync. Always inform participants before recording a meeting.
- **Verified model downloads**: Downloaded ONNX and GGUF weights are verified against pinned SHA-256 checksums before activation.

---

## For Developers

### Clone and run from source

```powershell
git clone https://github.com/xav-art/Speak.git
cd Speak
python -m venv .venv
.venv\Scripts\python -m pip install --only-binary :all: --no-deps --index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -X utf8 speak.py --download-models
powershell -NoProfile -ExecutionPolicy Bypass -File native\build_host.ps1
.\Speak.exe
```

### CLI flags, tests, and benchmarks

```powershell
# Launch options
python -X utf8 speak.py --no-ui                    # Tray + floating HUD only
python -X utf8 speak.py --browser-ui               # Force Edge --app fallback
python -X utf8 speak.py --engine whisper           # Start with Faster-Whisper
python -X utf8 speak.py --transcribe-meeting FILE  # Headless meeting transcription
python -X utf8 speak.py --create-shortcuts         # Create Desktop & Start Menu shortcuts

# Run full unit & REST API test suite
python -X utf8 -m unittest discover -s tests -v

# Run 33-clip multilingual speed & accuracy benchmark
python -X utf8 bench/run_bench.py --engine parakeet --ai-mode local
```

<details>
<summary><strong>Project Architecture & Configuration Reference</strong></summary>

```text
Speak/
├── speak.py / speak.pyw      # Main CLI and zero-console pythonw entry points
├── Speak.vbs / Launch Speak.cmd / setup.cmd / uninstall.cmd / install.ps1
├── speak_app/
│   ├── app.py                # SpeakController (hotkeys, worker queue, engine lock, SSE bus)
│   ├── audio.py              # 220 ms pre-roll WASAPI mic engine, 18-band FFT, hot-plug watcher
│   ├── config.py             # Atomic JSON config (data/config.json) + HKCU startup toggle
│   ├── desktop_window.py     # Native Win11 WebView2 host manager + DWM chrome styling
│   ├── dictionary.py         # Personal vocabulary and LCS auto-learning
│   ├── hud_overlay.py        # Pure Win32 layered Floating HUD Capsule (2x supersampled Pillow)
│   ├── insertion.py          # Win32 SendInput Unicode typing & clipboard paste with async restore
│   ├── lang_detect.py        # Sub-millisecond offline EN/DA/DE/FR detector
│   ├── live_pipeline.py      # Pause-chunked live transcription with overlap healing
│   ├── llm_engine.py         # Local Gemma 4/Qwen3 (KV-cached) + Multi-Provider Cloud BYOK adapters
│   ├── meeting.py            # Dual-channel recorder, sherpa-onnx diarization, Markdown minutes
│   ├── paths.py              # Paths, legacy data migration, typed 64-bit Win32 handles
│   ├── server.py             # Localhost 127.0.0.1 REST + SSE server (token-authenticated)
│   ├── storage.py            # SQLite WAL store (history, telemetry, snippets, app styles)
│   ├── stt_engine.py         # Parakeet TDT 0.6B v3 + Faster-Whisper engines
│   ├── text_rules.py         # Deterministic fillers, spoken commands, snippets, faithfulness guard
│   ├── tray.py               # Pure Win32 notification-area icon + XWSpace icon generator
│   └── vault.py              # Windows Credential Manager (DPAPI) per-provider secret vault
├── native/
│   ├── SpeakHost.cs          # Win11 frameless WebView2 C# desktop host source
│   ├── Speak.exe.config      # .NET probing path config for native WebView2 DLLs
│   └── build_host.ps1        # Local build script using built-in Windows csc.exe
├── ui/                       # Speak Studio frontend (XWSpace Observatory design system)
├── tests/test_speak.py       # Unit and end-to-end REST API test suite
├── bench/                    # 33-clip multilingual speed & accuracy benchmark suite
└── docs/screenshots/         # README dummy-data showcase screenshots
```

#### Upgrading from Speak v1
Speak v2 replaces the terminal-based v1 workflow with a full native desktop app. The final v1 codebase remains archived at git tag [`v1.0-legacy`](../../releases/tag/v1.0-legacy). On first start in an existing folder, Speak automatically migrates `speak_config.json`, `speak_dictionary.json`, and `speak_voice.json` into `data/` and reuses existing models in `models/`.

</details>

---

## License

[MIT](LICENSE) &copy; 2026 [xav-art](https://github.com/xav-art)
