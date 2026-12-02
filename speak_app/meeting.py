"""
Meeting Studio for Speak V2:
- Dual-channel offline recording (microphone + WASAPI loopback system audio)
- Speaker diarization (sherpa-onnx pyannote segmentation + NeMo TitaNet embeddings)
- Voice profile enrollment ("Me" fingerprint, stored as numbers only, never audio)
- Fast transcription (Parakeet TDT v3 or Whisper) + LLM cleanup + summary & action items
- Transcript Library reader, structured Markdown parser, and one-click Speaker Rename
"""

import datetime
import gc
import hashlib
import json
import os
import queue
import re
import shutil
import tarfile
import threading
import time
import urllib.request
import wave

import numpy as np
import sounddevice as sd

from . import audio as audio_mod, lang_detect, llm_engine, text_rules
from .paths import (
    ALLOWED_LANGUAGES,
    RECORDINGS_DIR,
    SPEAKERS_DIR,
    VOICE_PROFILE_PATH,
    default_meeting_folder,
    find_existing_speaker_file,
    log,
)

SAMPLE_RATE = 16000
SHERPA_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

SEGMENTATION_MODEL = {
    "url": f"{SHERPA_RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "sha256": "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    "member": "sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx",
    "file": "pyannote-segmentation-3-0.int8.onnx",
}
EMBEDDING_MODEL = {
    "url": f"{SHERPA_RELEASES}/speaker-recongition-models/nemo_en_titanet_small.onnx",
    "sha256": "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e",
    "file": "nemo_en_titanet_small.onnx",
}

ENROLL_TEXT = (
    "I am recording a short voice sample so Speak can recognise me in meetings. "
    "In a typical week I plan work with my team, follow up on open tasks, and "
    "join calls with colleagues and partners. I try to keep meetings short, "
    "agree on clear next steps, and write down who does what and by when."
)


def format_timestamp(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def cosine(a, b):
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / denom if denom else 0.0


def overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def read_wav_mono_16k(path):
    """Read a WAV (or audio/video via PyAV) as float32 mono 16 kHz numpy array."""
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path, "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())
            if sw == 2:
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            elif sw == 4:
                arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
            else:
                raise ValueError(f"Unsupported sample width {sw}")
            if ch > 1:
                arr = arr.reshape(-1, ch).mean(axis=1)
            if sr != SAMPLE_RATE and len(arr):
                from scipy.signal import resample_poly
                from math import gcd
                g = gcd(SAMPLE_RATE, sr)
                arr = resample_poly(arr, SAMPLE_RATE // g, sr // g).astype(np.float32)
            return arr
        except Exception:
            pass
    # Fallback via PyAV (already installed with faster-whisper)
    import av
    chunks = []
    resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    with av.open(path) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return np.zeros(0, dtype=np.float32)
        for frame in container.decode(stream):
            for out_f in resampler.resample(frame):
                chunks.append(out_f.to_ndarray().reshape(-1).astype(np.float32))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


def _download_checked(url, dest, sha256):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "Speak"})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as out:
        while True:
            b = resp.read(1024 * 1024)
            if not b:
                break
            out.write(b)
            h.update(b)
    if sha256 and h.hexdigest() != sha256:
        try:
            os.remove(part)
        except OSError:
            pass
        raise ValueError("SHA-256 checksum mismatch")
    os.replace(part, dest)


def ensure_speaker_models():
    """Return (segmentation_path, embedding_path), reusing Speak v1 models if present."""
    seg = find_existing_speaker_file(SEGMENTATION_MODEL["file"])
    emb = find_existing_speaker_file(EMBEDDING_MODEL["file"])

    if not seg:
        os.makedirs(SPEAKERS_DIR, exist_ok=True)
        arc = os.path.join(SPEAKERS_DIR, "pyannote-seg.tar.bz2")
        _download_checked(SEGMENTATION_MODEL["url"], arc, SEGMENTATION_MODEL["sha256"])
        dest = os.path.join(SPEAKERS_DIR, SEGMENTATION_MODEL["file"])
        with tarfile.open(arc, "r:bz2") as tf:
            member = tf.getmember(SEGMENTATION_MODEL["member"])
            with tf.extractfile(member) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
        os.remove(arc)
        seg = dest

    if not emb:
        dest = os.path.join(SPEAKERS_DIR, EMBEDDING_MODEL["file"])
        _download_checked(EMBEDDING_MODEL["url"], dest, EMBEDDING_MODEL["sha256"])
        emb = dest

    return seg, emb


def parse_meeting_markdown(path):
    """Parse a Speak / Speak V2 meeting Markdown file into structured metadata and turns."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    filename = os.path.basename(path)
    title_m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    title = title_m.group(1).strip() if title_m else os.path.splitext(filename)[0]

    meta = {}
    for line in content.splitlines()[:25]:
        m = re.match(r"^\*\*([A-Za-z ]+):\*\*\s*(.+)$", line.strip())
        if m:
            meta[m.group(1).strip().lower()] = m.group(2).strip()

    def section(heading):
        pat = re.compile(rf"^##\s+{re.escape(heading)}\s*$(.*?)(?=^##\s+|\Z)", re.MULTILINE | re.DOTALL | re.IGNORECASE)
        m = pat.search(content)
        return m.group(1).strip() if m else ""

    summary = section("Summary")
    decisions_raw = section("Decisions")
    actions_raw = section("Action items") or section("Actions")
    transcript_raw = section("Transcript")

    def parse_bullets(block):
        out = []
        for line in block.splitlines():
            s = line.strip()
            if s.startswith(("- ", "* ")):
                out.append(s[2:].strip())
        return out

    turns = []
    speakers_seen = []
    turn_re = re.compile(r"^\*\*\[(\d{2}:\d{2}:\d{2})\]\s*([^:*]+):\*\*\s*(.*)$")
    for line in (transcript_raw or content).splitlines():
        m = turn_re.match(line.strip())
        if m:
            ts, spk, txt = m.group(1), m.group(2).strip(), m.group(3).strip()
            turns.append({"time": ts, "speaker": spk, "text": txt})
            if spk not in speakers_seen:
                speakers_seen.append(spk)

    stat = os.stat(path)
    return {
        "filename": filename,
        "path": path,
        "title": title,
        "date": meta.get("date", datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")),
        "duration": meta.get("duration", ""),
        "sources": meta.get("sources", ""),
        "languages": meta.get("languages", ""),
        "speakers": speakers_seen or [s.strip() for s in meta.get("speakers", "").split(",") if s.strip()],
        "summary": summary,
        "decisions": parse_bullets(decisions_raw),
        "action_items": parse_bullets(actions_raw),
        "turns": turns,
        "turn_count": len(turns),
        "modified_at": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        "raw_markdown": content,
    }


def rename_speaker_in_markdown(path, old_name, new_name):
    """Replace a speaker label cleanly throughout a meeting Markdown file."""
    old_name = str(old_name or "").strip()
    new_name = str(new_name or "").strip()
    if not old_name or not new_name or old_name == new_name:
        return False
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # Replace in turn headers: **[00:01:23] Person 1:** -> **[00:01:23] Mette:**
    updated = re.sub(
        rf"(\*\*\[\d{{2}}:\d{{2}}:\d{{2}}\]\s*){re.escape(old_name)}(:\*\*)",
        lambda m: f"{m.group(1)}{new_name}{m.group(2)}",
        content,
    )
    # Replace in metadata Speakers line and action-item bold owners
    updated = re.sub(rf"(?<!\w){re.escape(old_name)}(?!\w)", new_name, updated)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(updated)
    os.replace(tmp, path)
    return True


class _MeetingRecorder:
    """Streams microphone + Windows WASAPI loopback audio to two 16 kHz mono WAV files."""

    def __init__(self, folder, mic_name=None, speaker_name=None, on_levels=None):
        self.folder = folder
        self.mic_name = mic_name
        self.speaker_name = speaker_name
        self.on_levels = on_levels
        self.stop_event = threading.Event()
        self.started = datetime.datetime.now()
        self.meta = {"started": self.started.isoformat(timespec="seconds"), "system_error": None}
        self._threads = []
        self._mic_level = 0.0
        self._sys_level = 0.0

    def start(self):
        os.makedirs(self.folder, exist_ok=True)
        t_mic = threading.Thread(target=self._record_mic, name="speakv2-meet-mic", daemon=True)
        t_sys = threading.Thread(target=self._record_system, name="speakv2-meet-sys", daemon=True)
        self._threads = [t_mic, t_sys]
        t_mic.start()
        t_sys.start()

    def stop(self):
        self.stop_event.set()
        for t in self._threads:
            t.join(timeout=5.0)
        self.meta["ended"] = datetime.datetime.now().isoformat(timespec="seconds")
        with open(os.path.join(self.folder, "meeting.json"), "w", encoding="utf-8") as f:
            json.dump(self.meta, f, indent=2)
        return self.folder

    def _emit_levels(self):
        if self.on_levels:
            elapsed = (datetime.datetime.now() - self.started).total_seconds()
            try:
                self.on_levels(self._mic_level, self._sys_level, elapsed)
            except Exception:
                pass

    def _record_mic(self):
        wav_path = os.path.join(self.folder, "mic.wav")
        stream = None
        try:
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)

                def on_block(mono_16k):
                    pcm = (np.clip(mono_16k, -1.0, 1.0) * 32767.0).astype(np.int16)
                    wf.writeframes(pcm.tobytes())
                    self._mic_level = round(min(1.0, float(np.sqrt(np.mean(mono_16k * mono_16k))) * 9.0), 3)
                    self._emit_levels()

                stream, _, _ = audio_mod.open_safe_input_stream(self.mic_name, on_block, target_rate=SAMPLE_RATE)
                while not self.stop_event.wait(0.1):
                    pass
        except Exception as e:
            self.meta["mic_error"] = str(e)
            log(f"[Meeting] Mic recording error: {e}", level="warning")
        finally:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

    def _record_system(self):
        wav_path = os.path.join(self.folder, "system.wav")
        try:
            import soundcard as sc
            spk = sc.default_speaker()
            if self.speaker_name:
                needle = self.speaker_name.lower()
                for s in sc.all_speakers():
                    if needle in s.name.lower():
                        spk = s
                        break
            loopback = sc.get_microphone(spk.id, include_loopback=True)
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                with loopback.recorder(samplerate=SAMPLE_RATE, channels=1) as rec:
                    while not self.stop_event.is_set():
                        data = rec.record(numframes=SAMPLE_RATE // 4)
                        mono = data[:, 0] if data.ndim > 1 else data.reshape(-1)
                        pcm = (np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16)
                        wf.writeframes(pcm.tobytes())
                        self._sys_level = round(min(1.0, float(np.sqrt(np.mean(mono * mono))) * 9.0), 3)
                        self._emit_levels()
        except Exception as e:
            self.meta["system_error"] = str(e)
            log(f"[Meeting] System loopback unavailable ({e}); recording microphone only.", level="warning")


class MeetingStudio:
    """Manages meeting recording, background processing, voice enrollment, and transcript library."""

    def __init__(self, controller):
        self.ctrl = controller
        self._lock = threading.Lock()
        self.recorder = None
        self.is_recording = False
        self.is_enrolling = False
        self.enroll_progress = {"active": False, "speech_s": 0.0, "target_s": 14.0, "elapsed_s": 0.0, "status": "idle"}
        self.jobs = queue.Queue()
        self.processing_status = {"active": False, "stage": "", "percent": 0, "file": ""}
        self._worker = threading.Thread(target=self._worker_loop, name="speakv2-meeting-worker", daemon=True)
        self._worker.start()

    def output_folder(self):
        return self.ctrl.config.get("meeting_folder") or default_meeting_folder()

    def profile_info(self):
        if not os.path.isfile(VOICE_PROFILE_PATH):
            return None
        try:
            with open(VOICE_PROFILE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {
                "created": data.get("created", ""),
                "speech_seconds": data.get("speech_seconds", 0),
                "model": data.get("model", ""),
            }
        except Exception:
            return None

    def load_profile(self):
        if not os.path.isfile(VOICE_PROFILE_PATH):
            return None
        try:
            with open(VOICE_PROFILE_PATH, "r", encoding="utf-8") as f:
                return np.asarray(json.load(f)["embedding"], dtype=np.float32)
        except Exception:
            return None

    def delete_profile(self):
        if os.path.isfile(VOICE_PROFILE_PATH):
            os.remove(VOICE_PROFILE_PATH)
            self.ctrl.emit("meeting_profile", {"enrolled": False, "info": None})
            return True
        return False

    def start_enrollment(self, seconds=18):
        """Record a short voice sample in the background and save the TitaNet embedding."""
        with self._lock:
            if self.is_enrolling or self.is_recording:
                return False
            self.is_enrolling = True
        threading.Thread(target=self._run_enrollment, args=(seconds,), daemon=True).start()
        return True

    def _run_enrollment(self, seconds):
        try:
            self.enroll_progress = {"active": True, "speech_s": 0.0, "target_s": float(seconds), "elapsed_s": 0.0, "status": "recording"}
            self.ctrl.emit("meeting_enroll", dict(self.enroll_progress))
            _, emb_path = ensure_speaker_models()
            frames = []
            t0 = time.monotonic()

            def on_block(mono_16k):
                frames.append(mono_16k.copy())

            active_mic = self.ctrl.config.get("meeting_mic")
            if active_mic in (None, ""):
                active_mic = self.ctrl.config.get("mic_device")
            stream, _, _ = audio_mod.open_safe_input_stream(active_mic, on_block, target_rate=SAMPLE_RATE)
            try:
                while time.monotonic() - t0 < seconds:
                    elapsed = time.monotonic() - t0
                    self.enroll_progress = {
                        "active": True, "speech_s": round(elapsed, 1),
                        "target_s": float(seconds), "elapsed_s": round(elapsed, 1), "status": "recording",
                    }
                    self.ctrl.emit("meeting_enroll", dict(self.enroll_progress))
                    time.sleep(0.25)
            finally:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

            self.enroll_progress["status"] = "extracting"
            self.ctrl.emit("meeting_enroll", dict(self.enroll_progress))
            audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)
            import sherpa_onnx
            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_path, num_threads=2, provider="cpu")
            extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
            stream = extractor.create_stream()
            stream.accept_waveform(SAMPLE_RATE, audio)
            stream.input_finished()
            if not extractor.is_ready(stream):
                raise RuntimeError("Not enough speech detected for a voice sample.")
            emb = [round(float(x), 6) for x in extractor.compute(stream)]
            payload = {
                "model": EMBEDDING_MODEL["file"],
                "created": datetime.datetime.now().isoformat(timespec="seconds"),
                "speech_seconds": round(len(audio) / float(SAMPLE_RATE), 1),
                "embedding": emb,
            }
            os.makedirs(os.path.dirname(VOICE_PROFILE_PATH), exist_ok=True)
            with open(VOICE_PROFILE_PATH, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            self.enroll_progress = {"active": False, "speech_s": payload["speech_seconds"], "target_s": float(seconds), "elapsed_s": float(seconds), "status": "done"}
            self.ctrl.emit("meeting_enroll", dict(self.enroll_progress))
            self.ctrl.emit("meeting_profile", {"enrolled": True, "info": self.profile_info()})
            log("[Meeting] Voice fingerprint saved.")
        except Exception as e:
            self.enroll_progress = {"active": False, "speech_s": 0.0, "target_s": float(seconds), "elapsed_s": 0.0, "status": f"error: {e}"}
            self.ctrl.emit("meeting_enroll", dict(self.enroll_progress))
            log(f"[Meeting] Voice enrollment failed: {e}", level="error")
        finally:
            with self._lock:
                self.is_enrolling = False

    def toggle_recording(self):
        if self.is_recording:
            return self.stop_recording()
        return self.start_recording()

    def start_recording(self):
        with self._lock:
            if self.is_recording:
                return False
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            folder = os.path.join(RECORDINGS_DIR, f"meeting-{stamp}")
            active_mic = self.ctrl.config.get("meeting_mic")
            if active_mic in (None, ""):
                active_mic = self.ctrl.config.get("mic_device")
            self.recorder = _MeetingRecorder(
                folder,
                mic_name=active_mic,
                speaker_name=self.ctrl.config.get("meeting_speaker"),
                on_levels=self._on_levels,
            )
            self.recorder.start()
            self.is_recording = True
        self.ctrl.refresh_status()
        self.ctrl.emit("meeting_state", {"recording": True, "started": self.recorder.started.isoformat(timespec="seconds")})
        log("[Meeting] Recording started (mic + system audio).")
        return True

    def stop_recording(self):
        with self._lock:
            if not self.is_recording or not self.recorder:
                return False
            rec = self.recorder
            self.recorder = None
            self.is_recording = False
        folder = rec.stop()
        self.ctrl.refresh_status()
        self.ctrl.emit("meeting_state", {"recording": False})
        self.submit(folder)
        log("[Meeting] Recording stopped. Transcribing in background.")
        return True

    def _on_levels(self, mic, sys_lvl, elapsed):
        self.ctrl.emit("meeting_levels", {"mic": mic, "system": sys_lvl, "elapsed_s": round(elapsed, 1)})

    def submit(self, path):
        self.jobs.put(path)
        self.ctrl.emit("meeting_queue", {"pending": self.jobs.unfinished_tasks})

    def _set_progress(self, active, stage="", percent=0, file=""):
        self.processing_status = {"active": active, "stage": stage, "percent": percent, "file": file}
        self.ctrl.emit("meeting_progress", dict(self.processing_status))

    def _worker_loop(self):
        while True:
            path = self.jobs.get()
            try:
                if path is None:
                    return
                self.process(path)
            except Exception as e:
                log(f"[Meeting] Processing failed: {e}", level="error")
                self._set_progress(False, stage=f"Error: {e}", percent=0)
            finally:
                self.jobs.task_done()
                self.ctrl.refresh_status()

    def _diarize(self, audio, seg_path, emb_path):
        import sherpa_onnx
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg_path),
                num_threads=2,
                provider="cpu",
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_path, num_threads=2, provider="cpu"),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=int(self.ctrl.config.get("meeting_num_speakers") or -1),
                threshold=float(self.ctrl.config.get("meeting_cluster_threshold", 0.5)),
            ),
            min_duration_on=0.3,
            min_duration_off=0.4,
        )
        sd_obj = sherpa_onnx.OfflineSpeakerDiarization(cfg)
        try:
            result = sd_obj.process(audio.astype(np.float32, copy=False))
            return [(s.start, s.end, s.speaker) for s in result.sort_by_start_time()]
        finally:
            del sd_obj
            gc.collect()

    def process(self, path):
        t_all = time.time()
        name = os.path.basename(path)
        self._set_progress(True, "Preparing speaker models", 5, name)
        seg_path, emb_path = ensure_speaker_models()

        own = os.path.isdir(path)
        meta = {}
        streams = {}
        if own:
            meta_p = os.path.join(path, "meeting.json")
            if os.path.isfile(meta_p):
                with open(meta_p, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            for key in ("mic", "system"):
                wp = os.path.join(path, f"{key}.wav")
                if os.path.isfile(wp):
                    arr = read_wav_mono_16k(wp)
                    if len(arr) >= SAMPLE_RATE and float(np.max(np.abs(arr))) >= 1e-3:
                        streams[key] = arr
        else:
            meta = {"source_file": name, "started": datetime.datetime.now().isoformat(timespec="seconds")}
            streams["mic"] = read_wav_mono_16k(path)

        if not streams:
            self._set_progress(False, "No audible speech found", 0, name)
            return None

        duration = max(len(a) for a in streams.values()) / float(SAMPLE_RATE)
        self._set_progress(True, "Identifying speakers", 20, name)

        import sherpa_onnx
        ext = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=emb_path, num_threads=2, provider="cpu")
        )
        profile = self.load_profile()
        me_thresh = float(self.ctrl.config.get("meeting_me_threshold", 0.5))

        raw_segments = []  # (start, end, stream_name, cluster_id)
        me_keys = set()
        for sname, audio in streams.items():
            segs = self._diarize(audio, seg_path, emb_path)
            if sname == "mic" and profile is not None and segs:
                by_c = {}
                for s0, s1, cid in segs:
                    by_c.setdefault(cid, []).append(audio[int(s0 * SAMPLE_RATE):int(s1 * SAMPLE_RATE)])
                for cid, parts in by_c.items():
                    sample = np.concatenate(parts)[:20 * SAMPLE_RATE]
                    st = ext.create_stream()
                    st.accept_waveform(SAMPLE_RATE, sample)
                    st.input_finished()
                    if ext.is_ready(st) and cosine(ext.compute(st), profile) >= me_thresh:
                        me_keys.add(("mic", cid))
            for s0, s1, cid in segs:
                raw_segments.append((s0, s1, sname, cid))
        del ext

        raw_segments.sort(key=lambda x: x[0])
        # Assign readable speaker labels in order of appearance
        labels = {}
        person_n = 0
        for _, _, sname, cid in raw_segments:
            key = (sname, cid)
            if key not in labels:
                if key in me_keys:
                    labels[key] = "Me"
                else:
                    person_n += 1
                    labels[key] = f"Person {person_n}"

        # Transcribe segments using Speak V2's active fast STT engine under engine_lock
        self._set_progress(True, "Transcribing speakers", 45, name)
        turns = []
        total_segs = max(1, len(raw_segments))
        for idx, (s0, s1, sname, cid) in enumerate(raw_segments):
            if s1 - s0 < 0.35:
                continue
            audio = streams[sname]
            clip = audio[int(max(0, s0 - 0.1) * SAMPLE_RATE):int((s1 + 0.1) * SAMPLE_RATE)]
            with self.ctrl.engine_lock:
                raw_text, lang, _ = self.ctrl.stt.transcribe(clip)
                if raw_text:
                    cleaned = self.ctrl.llm.clean_text(
                        raw_text, lang,
                        use_llm=bool(self.ctrl.config.get("meeting_cleanup", True)) and text_rules.has_disfluency(raw_text, lang),
                        verbose=False, meeting=True,
                    )
                else:
                    cleaned = ""
            if cleaned:
                spk = labels[(sname, cid)]
                if turns and turns[-1]["label"] == spk and (s0 - turns[-1]["end"]) < 3.5:
                    turns[-1]["text"] += " " + cleaned
                    turns[-1]["end"] = s1
                else:
                    turns.append({"start": s0, "end": s1, "label": spk, "lang": lang, "text": cleaned})
            pct = 45 + int(40 * (idx + 1) / total_segs)
            self._set_progress(True, f"Transcribing ({idx + 1}/{total_segs})", pct, name)

        # Summary & action items via Local LLM
        summary_md = ""
        if self.ctrl.config.get("meeting_summary", True) and turns and self.ctrl.llm.ai_mode != "off":
            self._set_progress(True, "Writing summary and action items", 88, name)
            summary_md = self._summarize_turns(turns)

        started = datetime.datetime.fromisoformat(meta.get("started") or datetime.datetime.now().isoformat())
        ordered_speakers = []
        lang_counts = {}
        for t in turns:
            if t["label"] not in ordered_speakers:
                ordered_speakers.append(t["label"])
            lang_counts[t["lang"]] = lang_counts.get(t["lang"], 0) + len(t["text"].split())

        langs_str = ", ".join(
            ALLOWED_LANGUAGES.get(k, k) for k, _ in sorted(lang_counts.items(), key=lambda kv: -kv[1])
        ) or "English"
        sources = (
            f"Imported file: {meta['source_file']}"
            if meta.get("source_file")
            else ("Microphone + system audio (call)" if "system" in streams else "Microphone (in-room)")
        )

        lines = [
            f"# Meeting {started:%Y-%m-%d %H:%M}",
            "",
            f"**Date:** {started:%A %d %B %Y, %H:%M}",
            f"**Duration:** {max(1, int(round(duration / 60)))} min",
            f"**Sources:** {sources}",
            f"**Speakers:** {', '.join(ordered_speakers) or 'None'}",
            f"**Languages:** {langs_str}",
            "",
        ]
        if summary_md:
            lines.append(summary_md)
            lines.append("")
        lines.append("## Transcript")
        lines.append("")
        for t in turns:
            lines.append(f"**[{format_timestamp(t['start'])}] {t['label']}:** {t['text']}")
            lines.append("")

        out_dir = self.output_folder()
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"{started:%Y-%m-%d %H-%M} Meeting.md")
        n = 2
        while os.path.exists(out_path):
            out_path = os.path.join(out_dir, f"{started:%Y-%m-%d %H-%M} Meeting ({n}).md")
            n += 1
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        if own and not self.ctrl.config.get("meeting_keep_audio", False):
            shutil.rmtree(path, ignore_errors=True)

        self._set_progress(False, "Meeting transcript saved", 100, os.path.basename(out_path))
        self.ctrl.emit("meeting_done", {"filename": os.path.basename(out_path), "path": out_path})
        log(f"[Meeting] Finished in {time.time() - t_all:.1f}s -> {out_path}")
        return out_path

    def _summarize_turns(self, turns):
        transcript_text = "\n".join(
            f"[{format_timestamp(t['start'])}] {t['label']}: {t['text']}" for t in turns
        )[:16000]
        sys_prompt = (
            "You write concise meeting minutes from a transcript. "
            "Output exactly three Markdown sections: '## Summary' (2 to 4 sentences), "
            "'## Decisions' (bullet list, or '- None'), and '## Action items' "
            "(bullet list with speaker name and task, or '- None'). Only state facts from the transcript."
        )

        # Summary & action items: Cloud AI only when meeting_cloud_ai is explicitly enabled;
        # otherwise use local GGUF model so meeting transcripts stay 100% private on this PC.
        if self.ctrl.llm.ai_mode == "cloud" and bool(self.ctrl.config.get("meeting_cloud_ai", False)):
            if not self.ctrl.llm.cloud_ready():
                log("[Meeting] Cloud AI unavailable or offline; skipping cloud meeting summary.", level="warning")
                return ""
            try:
                return self.ctrl.llm.summarize_meeting_cloud(
                    sys_prompt, transcript_text, timeout=25.0
                ).strip()
            except Exception as e:
                log(f"[Meeting] Cloud summary skipped ({e}).", level="warning")
                return ""

        llm = self.ctrl.llm.load_separate_instance(n_ctx=8192)
        if llm is None:
            return ""
        try:
            fmt = self.ctrl.llm.fmt
            prompt = llm_engine.render_chat([("system", sys_prompt), ("user", transcript_text[:12000])], fmt)
            res = llm(prompt, max_tokens=500, temperature=0.1, stop=llm_engine.chat_stop(fmt))
            return res["choices"][0]["text"].strip()
        except Exception as e:
            log(f"[Meeting] Summary skipped ({e}).", level="warning")
            return ""
        finally:
            try:
                llm.close()
            except Exception:
                pass
            gc.collect()

    def list_transcripts(self):
        folder = self.output_folder()
        if not os.path.isdir(folder):
            return []
        out = []
        for fn in sorted(os.listdir(folder), reverse=True):
            if not fn.lower().endswith(".md"):
                continue
            p = os.path.join(folder, fn)
            if not os.path.isfile(p):
                continue
            try:
                parsed = parse_meeting_markdown(p)
                parsed.pop("raw_markdown", None)
                parsed.pop("turns", None)
                out.append(parsed)
            except Exception:
                pass
        return out

    def get_transcript(self, filename):
        folder = self.output_folder()
        safe = os.path.basename(filename)
        path = os.path.join(folder, safe)
        if not os.path.isfile(path):
            return None
        return parse_meeting_markdown(path)

    def rename_speaker(self, filename, old_name, new_name):
        folder = self.output_folder()
        safe = os.path.basename(filename)
        path = os.path.join(folder, safe)
        if not os.path.isfile(path):
            return None
        rename_speaker_in_markdown(path, old_name, new_name)
        return parse_meeting_markdown(path)

    def shutdown(self):
        if self.is_recording:
            self.stop_recording()
        try:
            self.jobs.put(None)
        except Exception:
            pass
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.0)
