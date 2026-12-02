"""
Real-time background chunked speech-to-text pipeline for Speak V2.
While the user speaks a longer dictation:
- Watches live microphone frames using Silero VAD for genuine sentence/clause pauses
  (>= 0.72 s) instead of cutting mid-phrase on brief breaths.
- Only falls back to an RMS-valley split after 16 s of uninterrupted speech, and
  always rewinds the next chunk by 1.6 s of audio overlap so no word is ever sliced
  in half across a chunk boundary.
- Merges overlapping chunk transcripts with edge-repair word alignment so truncated
  cut-edge syllables are healed automatically.
- Runs STT ONLY in the background (emitting live previews to Speak Studio); final AI
  cleanup runs ONCE on the complete, joined transcript after stop so cross-chunk
  casing, punctuation, self-corrections, and voice snippets always stay intact.
"""

import threading
import time
import unicodedata

import numpy as np

from .paths import log


def _norm_tok(token):
    t = unicodedata.normalize("NFC", token or "").lower()
    return "".join(ch for ch in t if ch.isalnum() or ch == "'").strip("'")


def _tokens_fuzzy_equal(a, b):
    """Exact match or close phonetic/spelling match for overlapped proper nouns
    (e.g. 'mikel' vs 'mikkel', 'arceus' vs 'ars')."""
    if a == b:
        return True
    if not a or not b or len(a) < 3 or len(b) < 3:
        return False
    if a[0] != b[0]:
        return False
    # Quick Levenshtein distance
    m, n = len(a), len(b)
    if abs(m - n) > 3:
        return False
    prev = list(range(n + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    dist = prev[-1]
    return (1.0 - dist / float(max(m, n))) >= 0.50


def _seq_match(seq_a, seq_b, fuzzy=False):
    if len(seq_a) != len(seq_b) or not any(seq_a):
        return False
    if not fuzzy:
        return seq_a == seq_b
    # Require at least one exact match or high overall similarity across the span
    exact = 0
    for wa, wb in zip(seq_a, seq_b):
        if wa == wb:
            exact += 1
        elif not _tokens_fuzzy_equal(wa, wb):
            return False
    return exact >= 1 or len(seq_a) >= 2


def merge_overlapping_transcripts(prev_text, next_text, overlap_used=True, max_overlap_words=16):
    """Merge two consecutive chunk transcripts with overlap deduplication and edge repair.
    When `overlap_used=True`, the tail of `prev_text` and head of `next_text` share
    overlapping audio; prefer `next_text`'s casing/punctuation across the overlap span
    and allow healing up to 2 corrupted edge tokens (or minor spelling drift on proper nouns)."""
    prev_s = (prev_text or "").strip()
    next_s = (next_text or "").strip()
    if not prev_s:
        return next_s
    if not next_s:
        return prev_s

    p_toks = prev_s.split()
    n_toks = next_s.split()
    p_norm = [_norm_tok(t) for t in p_toks]
    n_norm = [_norm_tok(t) for t in n_toks]

    max_k = min(max_overlap_words, len(p_norm), len(n_norm))

    # 1. Exact suffix-of-prev == prefix-of-next (length >= 2)
    for k in range(max_k, 1, -1):
        if _seq_match(p_norm[-k:], n_norm[:k], fuzzy=False):
            # Prefer next_toks across the overlap so spurious mid-sentence periods from prev vanish
            return " ".join(p_toks[:-k] + n_toks).strip()

    if overlap_used:
        # 1b. Fuzzy suffix-prefix match (handles slight proper-noun spelling drift across overlap)
        for k in range(max_k, 1, -1):
            if _seq_match(p_norm[-k:], n_norm[:k], fuzzy=True):
                return " ".join(p_toks[:-k] + n_toks).strip()

        # 2. Anchor match allowing up to 2 corrupted/clipped boundary tokens on each side
        #    (e.g. prev ends "...why the quality has to", next begins "not sure why the quality has dropped...")
        best = None  # (anchor_len, -(trim_prev + skip_next), trim_prev, skip_next)
        max_trim_p = min(2, max(0, len(p_norm) - 2))
        max_skip_n = min(3, max(0, len(n_norm) - 2))
        for fuzzy_mode in (False, True):
            for trim_p in range(0, max_trim_p + 1):
                p_end = len(p_norm) - trim_p
                for skip_n in range(0, max_skip_n + 1):
                    if trim_p == 0 and skip_n == 0:
                        continue
                    lim = min(max_overlap_words, p_end, len(n_norm) - skip_n)
                    for k in range(lim, 1, -1):
                        if _seq_match(p_norm[p_end - k:p_end], n_norm[skip_n:skip_n + k], fuzzy=fuzzy_mode):
                            cand = (k, -(trim_p + skip_n), trim_p, skip_n)
                            if best is None or cand > best:
                                best = cand
                            break
            if best is not None:
                break
        if best is not None:
            k, _, trim_p, skip_n = best
            p_keep = p_toks[:len(p_toks) - trim_p - k]
            n_keep = n_toks[skip_n:]
            return " ".join(p_keep + n_keep).strip()

        # 3. Single-word exact overlap on a substantive word (>= 4 chars)
        if p_norm and n_norm and p_norm[-1] == n_norm[0] and len(p_norm[-1]) >= 4:
            return " ".join(p_toks[:-1] + n_toks).strip()

        # 4. If the entire next_text is already contained near the tail of prev_text, avoid duplication
        if len(n_norm) <= 6 and len(p_norm) >= len(n_norm):
            tail_window = p_norm[-min(len(p_norm), max_overlap_words):]
            for i in range(len(tail_window) - len(n_norm) + 1):
                if _seq_match(tail_window[i:i + len(n_norm)], n_norm, fuzzy=True):
                    return prev_s

    return f"{prev_s} {next_s}".strip()


def _find_cut_point(audio, sr=16000, min_chunk_s=4.0, pause_s=0.72, force_s=16.0):
    """Return (cut_sample, is_forced). Returns (0, False) when no clean cut is ready yet.
    Prefers real Silero VAD pauses (>= pause_s) and only uses an RMS-valley forced cut
    when uninterrupted speech reaches `force_s`."""
    n = len(audio)
    if n < int(min_chunk_s * sr):
        return 0, False

    # 1. Silero VAD: cut cleanly only at genuine sentence/clause pauses
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        ts = get_speech_timestamps(
            audio,
            VadOptions(
                min_silence_duration_ms=int(pause_s * 1000),
                speech_pad_ms=160,
                threshold=0.30,
            ),
        )
        if ts:
            last_end = int(ts[-1]["end"])
            trailing_silence = n - last_end
            # Genuine pause at the end of pending buffer -> cut cleanly inside the silence
            if last_end >= int(min_chunk_s * sr * 0.65) and trailing_silence >= int(pause_s * sr):
                return min(n, last_end + int(0.08 * sr)), False
            # Multiple segments separated by a real interior pause -> cut before newest segment
            if len(ts) >= 2:
                prev_end = int(ts[-2]["end"])
                gap = int(ts[-1]["start"]) - prev_end
                if prev_end >= int(min(3.0, min_chunk_s * 0.75) * sr) and gap >= int(0.55 * sr):
                    return min(n, prev_end + int(0.08 * sr)), False
    except Exception:
        pass

    # 2. Continuous uninterrupted monologue: after force_s, cut at the quietest 120 ms valley
    #    (caller rewinds next chunk by FORCED_OVERLAP_S so boundary words are never cut out)
    if n >= int(force_s * sr):
        win = int(0.12 * sr)
        lo = int(max(min_chunk_s, force_s - 2.5) * sr)
        hi = min(n - win, int(force_s * sr))
        if hi > lo:
            best_pos, best_rms = hi, float("inf")
            step = max(1, win // 2)
            for pos in range(lo, hi, step):
                seg = audio[pos:pos + win]
                rms = float(np.sqrt(np.mean(seg * seg)))
                if rms < best_rms:
                    best_rms, best_pos = rms, pos
            return best_pos + win // 2, True
        return hi, True

    return 0, False


def _find_cut_sample(audio, sr=16000, min_chunk_s=4.0, pause_s=0.72, force_s=16.0):
    """Return a sample index to slice off as a completed speech chunk, or 0 if not ready."""
    cut, _ = _find_cut_point(audio, sr=sr, min_chunk_s=min_chunk_s, pause_s=pause_s, force_s=force_s)
    return cut


class LiveDictationPipeline:
    """Background chunked STT runner for one active dictation.
    Produces overlap-merged raw transcripts in real time while leaving AI cleanup
    to a single full-context pass after recording stops."""

    POLL_S = 0.30
    SR = 16000
    PAUSE_OVERLAP_S = 0.35
    FORCED_OVERLAP_S = 1.60
    TAIL_CONTEXT_S = 1.60

    def __init__(self, controller, frames_ref, target_context, overrides=None):
        self.ctrl = controller
        self.frames_ref = frames_ref
        self.target = dict(target_context or {})
        self.overrides = dict(overrides or {})

        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self.consumed_samples = 0
        self._next_overlap_s = 0.0
        self._scan_frame_idx = 0
        self._scan_frame_offset = 0
        self._stalled = False
        self.chunks = []   # [{raw, lang, prob, stt_ms, overlap_used, forced, audio_s}]
        self._merged_raw = ""
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="speakv2-live-stt", daemon=True)
        self._thread.start()

    def _slice_from(self, start_sample):
        """Return (audio_from_start_sample, total_samples) cleanly without mutating cursor state."""
        n_frames = len(self.frames_ref)
        if n_frames == 0:
            return np.zeros(0, dtype=np.float32), 0
        # Advance fast scan cursor only up to the earliest sample we might still need (consumed - max overlap)
        with self._lock:
            safe_floor = max(0, self.consumed_samples - int(max(self.FORCED_OVERLAP_S, self.TAIL_CONTEXT_S) * self.SR) - self.SR)
        while self._scan_frame_idx < n_frames:
            flen = len(self.frames_ref[self._scan_frame_idx])
            if self._scan_frame_offset + flen <= safe_floor:
                self._scan_frame_offset += flen
                self._scan_frame_idx += 1
            else:
                break
        if self._scan_frame_idx >= n_frames:
            return np.zeros(0, dtype=np.float32), self._scan_frame_offset
        recent = list(self.frames_ref[self._scan_frame_idx:n_frames])
        if not recent:
            return np.zeros(0, dtype=np.float32), self._scan_frame_offset
        joined = np.concatenate(recent, axis=0).reshape(-1)
        total = self._scan_frame_offset + len(joined)
        rel_start = max(0, int(start_sample) - self._scan_frame_offset)
        if rel_start >= len(joined):
            return np.zeros(0, dtype=np.float32), total
        return joined[rel_start:], total

    def _snapshot_pending(self):
        """O(new) pending slice from self.consumed_samples onward."""
        with self._lock:
            target_consumed = self.consumed_samples
        return self._slice_from(target_consumed)

    def _process_chunk(self, chunk_audio, next_consumed, overlap_used=False, forced=False):
        """Decode a completed speech chunk with Parakeet/Whisper, committing consumed_samples
        ONLY when decoding succeeds or audio is confirmed quiet silence. Never runs per-chunk
        LLM cleanup and never silently drops audible speech."""
        if len(chunk_audio) < int(0.35 * self.SR):
            return False
        peak = float(np.max(np.abs(chunk_audio)))
        if peak < 0.002:
            with self._lock:
                self.consumed_samples = next_consumed
                self._next_overlap_s = 0.0
            log(f"[Live] Skipped silent chunk ({len(chunk_audio)/self.SR:.1f}s, peak={peak:.4f})")
            return True

        t_stt0 = time.perf_counter()
        with self.ctrl.engine_lock:
            # If user already stopped BEFORE we started decoding, do not drop this audio:
            # leave consumed_samples unchanged so finish() decodes it together with the tail.
            if self.stop_event.is_set():
                return False
            # Avoid double-VAD trimming on chunks whose speech boundaries were already VAD-sliced
            raw_text, lang, prob = self.ctrl.stt.transcribe(
                chunk_audio,
                language=self.overrides.get("language"),
                skip_vad=True,
            )
            stt_ms = int((time.perf_counter() - t_stt0) * 1000)

        if not raw_text:
            if peak < 0.012:
                with self._lock:
                    self.consumed_samples = next_consumed
                    self._next_overlap_s = 0.0
                log(f"[Live] Skipped low-energy chunk ({len(chunk_audio)/self.SR:.1f}s, peak={peak:.4f}, empty STT)")
                return True
            # Audible audio produced empty STT: do NOT advance consumed_samples; defer to full-context finish()
            log(
                f"[Live] Audible chunk ({len(chunk_audio)/self.SR:.1f}s, peak={peak:.4f}) yielded empty STT; "
                "deferring remaining audio to final pass.",
                level="warning",
            )
            self._stalled = True
            return False

        entry = {
            "raw": raw_text,
            "cleaned": raw_text,
            "lang": lang,
            "prob": prob,
            "stt_ms": stt_ms,
            "llm_ms": 0,
            "used_llm": False,
            "overlap_used": bool(overlap_used),
            "forced": bool(forced),
            "audio_s": round(len(chunk_audio) / float(self.SR), 2),
        }
        with self._lock:
            self.chunks.append(entry)
            self._merged_raw = merge_overlapping_transcripts(
                self._merged_raw, raw_text, overlap_used=overlap_used
            )
            self.consumed_samples = next_consumed
            self._next_overlap_s = self.FORCED_OVERLAP_S if forced else self.PAUSE_OVERLAP_S
            preview = self._merged_raw
            count = len(self.chunks)

        self.ctrl.emit("live_transcript", {
            "text": preview,
            "chunks": count,
            "language": lang,
            "stt_ms": stt_ms,
            "llm_ms": 0,
        })
        kind = "forced+overlap" if forced else "pause"
        log(f"[Live] Chunk #{count} ({len(chunk_audio)/self.SR:.1f}s {kind} -> STT {stt_ms}ms, {lang})")
        return True

    def _run(self):
        while not self.stop_event.wait(self.POLL_S):
            if self._stalled or not self.ctrl.audio.is_recording:
                return
            try:
                pending, _ = self._snapshot_pending()
                cut, is_forced = _find_cut_point(pending, sr=self.SR)
                if cut <= 0:
                    continue
                with self._lock:
                    base_consumed = self.consumed_samples
                    overlap_s = self._next_overlap_s if self.chunks else 0.0
                next_consumed = base_consumed + cut
                overlap_samples = int(overlap_s * self.SR)
                decode_start = max(0, base_consumed - overlap_samples)
                overlap_used = decode_start < base_consumed
                if overlap_used:
                    full_from_start, _ = self._slice_from(decode_start)
                    take = next_consumed - decode_start
                    chunk_audio = full_from_start[:take].copy()
                else:
                    chunk_audio = pending[:cut].copy()
                self._process_chunk(
                    chunk_audio,
                    next_consumed,
                    overlap_used=overlap_used,
                    forced=is_forced,
                )
            except Exception as e:
                log(f"[Live] Chunk processing error: {e}", level="warning")

    def finish(self, full_audio):
        """Wait for any in-flight live chunk to finish completely, then return
        (completed_chunks, tail_audio, merged_raw_prefix, tail_has_overlap).
        When chunks exist and unconsumed audio remains, rewinds tail_audio by TAIL_CONTEXT_S
        so Parakeet always decodes final words with full acoustic context."""
        self.stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=20.0)
        with self._lock:
            done_chunks = list(self.chunks)
            consumed = min(self.consumed_samples, len(full_audio))
            merged_raw = self._merged_raw

        if not done_chunks:
            return [], full_audio, "", False

        remaining = len(full_audio) - consumed
        if remaining < int(0.08 * self.SR):
            return done_chunks, np.zeros(0, dtype=np.float32), merged_raw, False

        # Rewind full TAIL_CONTEXT_S when the last cut was forced OR the tail is short (< 1.8s);
        # after a clean pause with a substantial tail, keep only a gentle PAUSE_OVERLAP_S margin
        # inside the pause so already-committed words are not unnecessarily re-decoded.
        last_was_forced = bool(done_chunks[-1].get("forced"))
        need_full_ctx = last_was_forced or (remaining < int(1.8 * self.SR))
        ctx_s = self.TAIL_CONTEXT_S if need_full_ctx else self.PAUSE_OVERLAP_S
        ctx_samples = int(ctx_s * self.SR)
        tail_start = max(0, consumed - ctx_samples)
        tail_audio = full_audio[tail_start:]
        return done_chunks, tail_audio, merged_raw, (tail_start < consumed)

    def cancel(self):
        self.stop_event.set()
