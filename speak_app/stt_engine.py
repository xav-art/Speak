"""
Multi-engine offline Speech-to-Text for Speak:
1. Parakeet TDT 0.6B v3 (sherpa-onnx int8): 25 European languages (EN/DA/DE/FR),
   built-in punctuation & casing, length-proportional FastConformer-TDT inference
   (~0.25-0.6s on laptop CPU vs ~10.6s for Whisper medium).
2. Faster-Whisper (CTranslate2 int8): tiny, base, small, medium, large-v3-turbo, large-v3,
   with Speak v1's single-pass encoder cache and 4-language restriction.
"""

import gc
import hashlib
import os
import shutil
import tarfile
import threading
import time
import urllib.request

import numpy as np

from . import lang_detect, text_rules
from .paths import (
    ALLOWED_LANGUAGES,
    ASR_MODELS_DIR,
    MODELS_DIR,
    find_whisper_root,
    log,
)

PARAKEET_MODEL_ID = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
PARAKEET_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    f"{PARAKEET_MODEL_ID}.tar.bz2"
)
# Updated automatically once verified or verified against known release checksum
PARAKEET_SHA256 = "1495e91b59d7fc53ddca91f3431758ec99f8fa253fdb0e1e851be0f72b14b0f9"

WHISPER_MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3")


def dir_size_bytes(path):
    if not os.path.exists(path):
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def format_bytes(n):
    if n <= 0:
        return "Not downloaded"
    if n >= 1024 ** 3:
        return f"{n / (1024 ** 3):.2f} GB"
    return f"{n / (1024 ** 2):.1f} MB"


def whisper_model_dir(size):
    try:
        from faster_whisper.utils import _MODELS
        repo = _MODELS.get(size)
        if repo and "/" in repo:
            return "models--" + repo.replace("/", "--")
    except Exception:
        pass
    return f"models--Systran--faster-whisper-{size}"


def parakeet_model_dir():
    return os.path.join(ASR_MODELS_DIR, PARAKEET_MODEL_ID)


def parakeet_ready():
    d = parakeet_model_dir()
    required = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")
    return all(os.path.isfile(os.path.join(d, f)) for f in required)


def trim_silence_vad(audio, sample_rate=16000, pad_ms=200):
    """Trim leading/trailing dead silence using Silero VAD (faster-whisper) with RMS fallback.
    Uses conservative threshold (0.28) and generous 200 ms padding so quiet word onsets and
    final syllables are never clipped, while stripping excessive dead air that can confuse
    Parakeet TDT alignment. Returns (trimmed_audio, speech_seconds)."""
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if len(audio) == 0:
        return audio, 0.0
    peak = float(np.max(np.abs(audio)))
    if peak < 1.5e-3:
        return np.zeros(0, dtype=np.float32), 0.0
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        ts = get_speech_timestamps(
            audio,
            VadOptions(min_silence_duration_ms=400, speech_pad_ms=pad_ms, threshold=0.28),
        )
        if not ts:
            # If the microphone clearly captured audible signal, never silently discard it
            if peak >= 0.004 and len(audio) >= int(0.15 * sample_rate):
                return audio, len(audio) / float(sample_rate)
            return np.zeros(0, dtype=np.float32), 0.0
        extra_tail = int(0.15 * sample_rate)
        # For short utterances (<= 4.0s), preserve full span with generous lead/tail margin
        if len(audio) <= int(4.0 * sample_rate):
            start_s = max(0, int(ts[0]["start"]) - int(0.08 * sample_rate))
            end_s = min(len(audio), int(ts[-1]["end"]) + extra_tail)
            return audio[start_s:end_s], max(0, end_s - start_s) / float(sample_rate)
        # Keep natural audio across interior pauses <= 1.8s; softly crossfade compacted long gaps
        chunks = []
        speech_samples = 0
        gap_samples = int(0.30 * sample_rate)
        gap = np.zeros(gap_samples, dtype=np.float32)
        fade_n = min(int(0.010 * sample_rate), 160)
        fade_out = np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
        fade_in = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        prev_end_kept = 0
        for idx, seg in enumerate(ts):
            s = max(0, int(seg["start"]))
            e = min(len(audio), int(seg["end"]) + (extra_tail if idx == len(ts) - 1 else 0))
            if e <= s:
                continue
            speech_samples += (e - s)
            if chunks:
                raw_gap = s - prev_end_kept
                if raw_gap <= int(1.8 * sample_rate):
                    seg_start = max(0, min(prev_end_kept, s))
                    if e > seg_start:
                        chunks.append(audio[seg_start:e])
                else:
                    if len(chunks[-1]) >= fade_n:
                        tail_c = chunks[-1].copy()
                        tail_c[-fade_n:] *= fade_out
                        chunks[-1] = tail_c
                    chunks.append(gap)
                    head_c = audio[s:e].copy()
                    if len(head_c) >= fade_n:
                        head_c[:fade_n] *= fade_in
                    chunks.append(head_c)
            else:
                chunks.append(audio[s:e])
            prev_end_kept = max(prev_end_kept, e)
        if not chunks:
            return np.zeros(0, dtype=np.float32), 0.0
        out = np.concatenate(chunks)
        return out, speech_samples / float(sample_rate)
    except Exception:
        # Energy RMS fallback
        win = int(0.02 * sample_rate)
        n_frames = len(audio) // win
        if n_frames <= 0:
            return audio, len(audio) / float(sample_rate)
        frames = audio[:n_frames * win].reshape(n_frames, win)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        active = np.where(rms > 0.006)[0]
        if len(active) == 0:
            return np.zeros(0, dtype=np.float32), 0.0
        pad_frames = max(1, int(pad_ms / 20))
        s = max(0, (int(active[0]) - pad_frames) * win)
        e = min(len(audio), (int(active[-1]) + pad_frames + 1) * win)
        return audio[s:e], len(active) * 0.02


def _prepare_parakeet_audio(chunk):
    """Remove DC offset and gently boost very quiet speech into Parakeet's optimal dynamic range
    without amplifying room noise or clipping loud speech."""
    arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return arr
    # Remove any microphone DC bias (common on USB / laptop arrays)
    arr = arr - float(np.mean(arr))
    peak = float(np.max(np.abs(arr)))
    if 0.004 <= peak < 0.22:
        rms = float(np.sqrt(np.mean(arr * arr)))
        if rms >= 0.002:
            gain = min(5.0, 0.08 / rms, 0.85 / peak)
            if gain > 1.05:
                arr = arr * float(gain)
    return arr


def download_parakeet(progress_cb=None):
    """Download and extract Parakeet TDT 0.6B v3 int8 ONNX model."""
    if parakeet_ready():
        return True
    os.makedirs(ASR_MODELS_DIR, exist_ok=True)
    archive = os.path.join(ASR_MODELS_DIR, f"{PARAKEET_MODEL_ID}.tar.bz2")
    part = archive + ".part"
    try:
        log(f"[STT] Downloading Parakeet TDT 0.6B v3 (~487 MB, one-time)...")
        req = urllib.request.Request(PARAKEET_URL, headers={"User-Agent": "Speak"})
        digest = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress_cb and total:
                    progress_cb("parakeet", int(done * 90 / total), f"Downloading Parakeet ({done // 1048576} / {total // 1048576} MB)")
        if PARAKEET_SHA256 and digest.hexdigest() != PARAKEET_SHA256:
            raise ValueError("SHA-256 checksum mismatch for Parakeet model archive")
        os.replace(part, archive)
        if progress_cb:
            progress_cb("parakeet", 92, "Extracting Parakeet model files...")
        with tarfile.open(archive, "r:bz2") as tf:
            # Safe extraction: guard against path traversal
            for member in tf.getmembers():
                target = os.path.abspath(os.path.join(ASR_MODELS_DIR, member.name))
                if not target.startswith(os.path.abspath(ASR_MODELS_DIR)):
                    raise ValueError(f"Unsafe archive path: {member.name}")
            tf.extractall(ASR_MODELS_DIR)
        os.remove(archive)
        if progress_cb:
            progress_cb("parakeet", 100, "Parakeet TDT 0.6B v3 ready.")
        log("[STT] Parakeet TDT 0.6B v3 ready.")
        return parakeet_ready()
    except Exception as e:
        log(f"[STT] Parakeet download failed: {e}", level="error")
        for p in (part, archive):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        if progress_cb:
            progress_cb("parakeet", -1, f"Download failed: {e}")
        return False


class STTEngine:
    """Unified Speech-to-Text engine supporting Parakeet TDT v3 and Faster-Whisper."""

    LANGUAGE_CHECK_MAX_SPEECH = 4.0
    LANGUAGE_CHECK_MARGIN = 0.25
    LANGUAGE_CHECK_MODELS = ("tiny", "base")
    PROMPT_TOKENS = 200
    MAX_PARAKEET_CHUNK_S = 28.0

    def __init__(self, config, dictionary):
        self.config = config
        self.dictionary = dictionary
        self.engine_name = config.get("stt_engine", "parakeet")
        self.whisper_size = config.get("whisper_model", "medium")
        self.parakeet = None
        self.whisper_model = None
        self.ready = False
        self._load_error = None
        self._whisper_words_key = None
        self._whisper_words_val = ""

    def active_model_label(self):
        if self.engine_name == "parakeet":
            return "parakeet-tdt-0.6b-v3"
        return f"faster-whisper-{self.whisper_size}"

    def unload(self):
        """Release active ONNX / CTranslate2 weights before switching engines to avoid RAM spikes."""
        changed = (self.parakeet is not None) or (self.whisper_model is not None)
        self.parakeet = None
        self.whisper_model = None
        self._whisper_words_key = None
        self._whisper_words_val = ""
        if changed:
            gc.collect()

    def load(self, progress_cb=None):
        self.engine_name = self.config.get("stt_engine", "parakeet")
        self.whisper_size = self.config.get("whisper_model", "medium")
        self._load_error = None
        self.unload()

        if self.engine_name == "parakeet":
            if not parakeet_ready():
                log("[STT] Parakeet model not found locally; checking fallback or downloading...")
                ok = download_parakeet(progress_cb=progress_cb)
                if not ok:
                    log("[STT] Falling back to Faster-Whisper.", level="warning")
                    self.engine_name = "whisper"
            if self.engine_name == "parakeet":
                try:
                    t0 = time.time()
                    self.parakeet = self._load_parakeet()
                    self.whisper_model = None
                    self.ready = True
                    log(f"[STT] Parakeet TDT 0.6B v3 loaded in {time.time() - t0:.2f}s (int8 CPU).")
                    return True
                except Exception as e:
                    self._load_error = str(e)
                    log(f"[STT] Failed to load Parakeet ({e}); falling back to Whisper.", level="warning")
                    self.engine_name = "whisper"

        try:
            t0 = time.time()
            self.whisper_model = self._load_whisper(self.whisper_size)
            self.parakeet = None
            self.ready = True
            log(f"[STT] Faster-Whisper ({self.whisper_size}) loaded in {time.time() - t0:.2f}s.")
            return True
        except Exception as e:
            self._load_error = str(e)
            self.ready = False
            log(f"[STT] Failed to load Whisper ({e}).", level="error")
            return False

    def _load_parakeet(self):
        import sherpa_onnx
        d = parakeet_model_dir()
        threads = max(1, int(self.config.get("parakeet_threads", 6)))
        return sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=os.path.join(d, "encoder.int8.onnx"),
            decoder=os.path.join(d, "decoder.int8.onnx"),
            joiner=os.path.join(d, "joiner.int8.onnx"),
            tokens=os.path.join(d, "tokens.txt"),
            num_threads=threads,
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
            model_type="nemo_transducer",
            provider="cpu",
        )

    def load_whisper_instance(self, size):
        return self._load_whisper(size)

    def _load_whisper(self, size):
        from faster_whisper import WhisperModel
        root = find_whisper_root(whisper_model_dir(size))
        model = WhisperModel(
            size,
            download_root=root,
            device="cpu",
            compute_type="int8",
            num_workers=1,
            cpu_threads=max(1, int(self.config.get("whisper_threads", 4))),
        )
        self._install_whisper_speedups(model)
        return model

    def _install_whisper_speedups(self, model):
        try:
            from faster_whisper.transcribe import pad_or_trim
        except Exception:
            return
        original_encode = model.encode
        original_detect = model.detect_language
        cache = {"key": None, "out": None}

        def cached_encode(features):
            try:
                arr = np.ascontiguousarray(features)
                key = (arr.shape, hashlib.blake2b(arr.tobytes(), digest_size=16).digest())
            except Exception:
                return original_encode(features)
            if cache["key"] == key and cache["out"] is not None:
                return cache["out"]
            out = original_encode(features)
            cache["key"], cache["out"] = key, out
            return out

        real_model = model.model
        allowed_tokens = {f"<|{code}|>": code for code in ALLOWED_LANGUAGES}
        nb_max_frames = model.feature_extractor.nb_max_frames

        def fast_detect_language(audio=None, features=None, **kwargs):
            if features is None:
                return original_detect(audio=audio, features=features, **kwargs)
            try:
                content_frames = features.shape[-1] - 1
                if content_frames <= 0:
                    return "en", 0.0, [("en", 0.0)]
                segment = pad_or_trim(features[..., :min(nb_max_frames, content_frames)])
                results = real_model.detect_language(cached_encode(segment))[0]
                probs = [(allowed_tokens[tok], p) for tok, p in results if tok in allowed_tokens]
                if not probs:
                    probs = [(tok[2:-2], p) for tok, p in results]
                language, probability = probs[0]
                return language, probability, probs
            except Exception:
                return original_detect(audio=audio, features=features, **kwargs)

        model.encode = cached_encode
        model.detect_language = fast_detect_language

    def warm_up(self):
        t0 = time.time()
        silence = np.zeros(16000, dtype=np.float32)
        try:
            if self.engine_name == "parakeet" and self.parakeet is not None:
                s = self.parakeet.create_stream()
                s.accept_waveform(16000, silence)
                self.parakeet.decode_stream(s)
            elif self.whisper_model is not None:
                list(self.whisper_model.transcribe(silence, beam_size=1, language="en", vad_filter=False)[0])
            log(f"[STT] Warmed up in {time.time() - t0:.2f}s.")
        except Exception as e:
            log(f"[STT] Warm-up skipped ({e}).", level="warning")

    def transcribe(self, audio_data, language=None, context="", skip_vad=False):
        """Return (text, lang_code, lang_prob)."""
        if self.engine_name == "parakeet" and self.parakeet is not None:
            return self._transcribe_parakeet(audio_data, language=language, skip_vad=skip_vad)
        if self.whisper_model is not None:
            return self._transcribe_whisper(audio_data, language=language, context=context)
        raise RuntimeError("No speech-to-text engine is loaded.")

    def _transcribe_parakeet(self, audio_data, language=None, skip_vad=False):
        arr = np.asarray(audio_data, dtype=np.float32).reshape(-1)
        if skip_vad and len(arr) > 0 and float(np.max(np.abs(arr))) >= 0.001:
            trimmed, speech_s = arr, len(arr) / 16000.0
        else:
            trimmed, speech_s = trim_silence_vad(arr, 16000)
        if len(trimmed) == 0 or speech_s < 0.08:
            return "", (language or self.config.get("last_language") or "en"), 0.0

        # Chunk very long audio (>28s) with 1.5s overlap so boundary words are never cut in half
        max_samples = int(self.MAX_PARAKEET_CHUNK_S * 16000)
        overlap_samples = int(1.5 * 16000)
        if len(trimmed) <= max_samples:
            text = self._parakeet_decode_chunk(trimmed)
        else:
            from .live_pipeline import merge_overlapping_transcripts
            text = ""
            pos = 0
            while pos < len(trimmed):
                end = min(len(trimmed), pos + max_samples)
                part = self._parakeet_decode_chunk(trimmed[pos:end])
                text = merge_overlapping_transcripts(text, part, overlap_used=(pos > 0)) if text else part
                if end >= len(trimmed):
                    break
                pos = end - overlap_samples
        text = text.strip()
        if not text or text_rules.is_hallucination(text, 0.0):
            return "", (language or self.config.get("last_language") or "en"), 0.0

        locked = self.config.get("language")
        if locked in ALLOWED_LANGUAGES:
            return text, locked, 1.0
        if language in ALLOWED_LANGUAGES:
            return text, language, 1.0
        prior = self.config.get("last_language") or "en"
        det_lang, prob = lang_detect.detect_language(text, prior=prior)
        return text, det_lang, prob

    def _parakeet_decode_chunk(self, chunk):
        # Clean DC offset + gentle quiet-speech boost, plus modest silence margin for TDT flush
        clean = _prepare_parakeet_audio(chunk)
        lead = np.zeros(int(0.08 * 16000), dtype=np.float32)
        tail = np.zeros(int(0.32 * 16000), dtype=np.float32)
        padded = np.concatenate([lead, clean, tail])
        stream = self.parakeet.create_stream()
        stream.accept_waveform(16000, padded)
        self.parakeet.decode_stream(stream)
        return (stream.result.text or "").strip()

    def _whisper_prompt(self, context=""):
        words = self.dictionary.whisper_prompt() or ""
        context = context.strip()
        tokenizer = getattr(self.whisper_model, "hf_tokenizer", None)
        if tokenizer is not None:
            try:
                count = lambda txt: len(tokenizer.encode(" " + txt, add_special_tokens=False).ids) if txt else 0
                while context and count(context) > self.PROMPT_TOKENS // 3:
                    context = context.split(" ", 1)[1] if " " in context else ""
                budget = self.PROMPT_TOKENS - count(context)
                cache_key = (id(tokenizer), words, budget)
                if self._whisper_words_key == cache_key:
                    words = self._whisper_words_val
                else:
                    items = words.rstrip(".").split(", ") if words else []
                    while items and count(", ".join(items) + ".") > budget:
                        items.pop()
                    words = ", ".join(items) + "." if items else ""
                    self._whisper_words_key, self._whisper_words_val = cache_key, words
            except Exception:
                pass
        return " ".join(p for p in (context, words) if p) or None

    def _decode_whisper(self, audio_data, language, fallback=True, context=""):
        extra = {} if fallback else {"temperature": 0.0}
        prompt = self._whisper_prompt(context)
        segments, info = self.whisper_model.transcribe(
            audio_data,
            beam_size=1,
            language=language,
            **extra,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=400),
            without_timestamps=False,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        kept, weighted, tokens = [], 0.0, 0
        for seg in segments:
            if text_rules.is_hallucination(seg.text, seg.no_speech_prob):
                continue
            kept.append(seg.text)
            n = max(1, len(getattr(seg, "tokens", None) or []))
            weighted += getattr(seg, "avg_logprob", 0.0) * n
            tokens += n
        return " ".join(kept).strip(), info, (weighted / tokens if tokens else float("-inf"))

    def _language_check_enabled(self):
        setting = str(self.config.get("language_check_short_phrases", True)).strip().lower()
        if setting == "always":
            return True
        return setting in ("true", "1", "yes", "on") and self.whisper_size in self.LANGUAGE_CHECK_MODELS

    def _transcribe_whisper(self, audio_data, language=None, context=""):
        locked = self.config.get("language")
        target_lang = locked if locked in ALLOWED_LANGUAGES else (language if language in ALLOWED_LANGUAGES else None)
        last = self.config.get("last_language")
        last = last if last in ALLOWED_LANGUAGES else None

        text, info, _ = self._decode_whisper(audio_data, target_lang, context=context)
        lang = info.language if info.language in ALLOWED_LANGUAGES else "en"
        prob = info.language_probability if target_lang is None else 1.0

        if (
            target_lang is None
            and last
            and lang != last
            and text
            and self._language_check_enabled()
            and getattr(info, "duration_after_vad", 0.0) <= self.LANGUAGE_CHECK_MAX_SPEECH
        ):
            _, _, det_lp = self._decode_whisper(audio_data, lang, fallback=False, context=context)
            alt_text, _, alt_lp = self._decode_whisper(audio_data, last, fallback=False, context=context)
            if alt_text and alt_lp > det_lp + self.LANGUAGE_CHECK_MARGIN:
                text, lang = alt_text, last
                prob = dict(getattr(info, "all_language_probs", None) or []).get(last, 0.0)
        return text, lang, prob

    def model_inventory(self):
        """Return download status and disk usage for all supported STT models."""
        items = []
        pk_dir = parakeet_model_dir()
        pk_installed = parakeet_ready()
        items.append({
            "id": "parakeet",
            "engine": "parakeet",
            "name": "Parakeet TDT 0.6B v3",
            "tag": "Recommended",
            "description": "FastConformer-TDT int8. 25 European languages including EN, DA, DE, FR. 15-30x faster than Whisper medium on CPU.",
            "installed": pk_installed,
            "active": self.engine_name == "parakeet" and self.parakeet is not None,
            "size": format_bytes(dir_size_bytes(pk_dir)) if pk_installed else "~487 MB",
            "location": pk_dir if pk_installed else "",
        })
        for size in WHISPER_MODELS:
            dname = whisper_model_dir(size)
            local = os.path.join(MODELS_DIR, dname)
            path = local if os.path.isdir(local) else ""
            installed = bool(path)
            items.append({
                "id": f"whisper:{size}",
                "engine": "whisper",
                "whisper_size": size,
                "name": f"Faster-Whisper {size}",
                "tag": "Fallback" if size == "medium" else "",
                "description": {
                    "tiny": "Fastest Whisper model, English-focused.",
                    "base": "Fast Whisper fallback (~1.7 s), lighter Danish/German.",
                    "small": "Balanced Whisper model, default for meetings.",
                    "medium": "High-accuracy multilingual Whisper (~10 s on CPU).",
                    "large-v3-turbo": "Best Whisper German & proper nouns (~18 s on CPU).",
                    "large-v3": "Maximum Whisper accuracy (~30 s on CPU).",
                }.get(size, ""),
                "installed": installed,
                "active": self.engine_name == "whisper" and self.whisper_size == size and self.whisper_model is not None,
                "size": format_bytes(dir_size_bytes(path)) if installed else "Download on demand",
                "location": path,
            })
        return items
