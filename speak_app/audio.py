"""
Instant-wake audio capture engine for Speak V2:
- Optional pre-warmed ring-buffer stream (0 ms wake latency + 220 ms pre-roll so
  the opening syllable is never clipped when pressing the hotkey).
- Prefers Windows WASAPI (untruncated device names, native 48 kHz clean capture)
  with per-thread COM initialization (so WASAPI succeeds on background worker/HTTP
  threads!) and per-device DirectSound -> MME fallback before ever falling back to
  Windows default.
- Stateful anti-aliased Butterworth resampling to 16 kHz mono (zero aliasing,
  zero boundary clicks, zero sample drift).
- Lock-free, FFT-free PortAudio callback with overflow tracking and a dedicated
  25 Hz 512-sample rolling-window visualizer thread for crisp Acoustic Horizon and
  HUD waveforms regardless of host API block size.
- Live Windows microphone hot-plug detection (WinMM live capture fingerprint +
  safe PortAudio re-initialization when idle).
"""

from collections import deque
import ctypes
import ctypes.wintypes as wintypes
from math import gcd
import os
import threading
import time

import numpy as np
import sounddevice as sd

from .paths import log

try:
    from scipy.signal import butter as _sp_butter
    from scipy.signal import resample_poly as _sp_resample_poly
    from scipy.signal import sosfilt as _sp_sosfilt
    from scipy.signal import sosfilt_zi as _sp_sosfilt_zi
    _HAS_SCIPY = True
except Exception:
    _HAS_SCIPY = False


_DEVICE_CACHE = {"ts": 0.0, "items": []}
_PA_LOCK = threading.RLock()
_API_RANK = {"Windows WASAPI": 0, "Windows DirectSound": 1, "MME": 2}
_COINIT_APARTMENTTHREADED = 0x2


def _ensure_com_initialized():
    """Ensure Windows COM is initialized on the calling thread.
    PortAudio's WASAPI backend fails with PaErrorCode -9999 on background Python
    threads unless CoInitializeEx has been called on that thread."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    except Exception:
        pass


class _WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


_WINMM = None
if os.name == "nt":
    try:
        _WINMM = ctypes.WinDLL("winmm", use_last_error=True)
        _WINMM.waveInGetNumDevs.restype = wintypes.UINT
        _WINMM.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(_WAVEINCAPSW), wintypes.UINT]
        _WINMM.waveInGetDevCapsW.restype = wintypes.UINT
    except Exception:
        _WINMM = None


def get_live_windows_capture_signature():
    """Return a live tuple of connected Windows audio input endpoints in OS order.
    Uses WinMM (< 0.3 ms, zero PortAudio teardown) so hot-plug arrivals, removals,
    and Windows default-mic changes are detected immediately without interrupting audio."""
    if _WINMM is None:
        return None
    try:
        count = int(_WINMM.waveInGetNumDevs())
        sig = []
        for i in range(count):
            caps = _WAVEINCAPSW()
            if _WINMM.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                sig.append((str(caps.szPname).strip(), int(caps.wChannels)))
        return tuple(sig)
    except Exception:
        return None


def refresh_portaudio_devices():
    """Re-initialize PortAudio so newly plugged/paired microphones become visible to sounddevice.
    Caller must ensure no PortAudio stream is open before invoking."""
    with _PA_LOCK:
        _ensure_com_initialized()
        try:
            sd._terminate()
        except Exception:
            pass
        sd._initialize()
        _DEVICE_CACHE["ts"] = 0.0
        _DEVICE_CACHE["items"] = []
        return list_input_devices(force_refresh=True)


def _device_name_key(name):
    """Stable 26-char comparison key that matches MME-truncated and full WASAPI/DS names."""
    return str(name or "").strip()[:26].lower()


def _is_valid_input_index(idx):
    try:
        info = sd.query_devices(idx)
        return int(info.get("max_input_channels", 0)) > 0
    except Exception:
        return False


def _default_input_key(all_devs):
    try:
        default_in = int(sd.default.device[0])
    except Exception:
        default_in = sd.default.device if isinstance(sd.default.device, int) else -1
    if isinstance(default_in, int) and 0 <= default_in < len(all_devs):
        return default_in, _device_name_key(all_devs[default_in].get("name", ""))
    return -1, ""


def list_input_devices(force_refresh=False):
    """Return deduplicated, usable microphone input devices (cached 5s to avoid PortAudio spam).
    Ranks Windows WASAPI first (full names, native 48 kHz) -> DirectSound -> MME."""
    now = time.monotonic()
    if not force_refresh and _DEVICE_CACHE["items"] and (now - _DEVICE_CACHE["ts"]) < 5.0:
        return list(_DEVICE_CACHE["items"])
    devices = []
    seen = set()
    with _PA_LOCK:
        try:
            all_devs = sd.query_devices()
            default_in, default_key = _default_input_key(all_devs)
            candidates = []
            for idx, info in enumerate(all_devs):
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                api_name = sd.query_hostapis(info["hostapi"]).get("name", "")
                if api_name not in _API_RANK:
                    continue
                name = str(info.get("name", f"Microphone {idx}")).strip()
                if name.lower().startswith(("microsoft sound mapper", "primary sound capture")):
                    continue
                key = _device_name_key(name)
                is_def = (idx == default_in) or (bool(default_key) and key == default_key)
                candidates.append((0 if is_def else 1, _API_RANK[api_name], idx, info, api_name, name, key, is_def))

            candidates.sort(key=lambda item: (item[0], item[1], item[2]))
            for _, _, idx, info, api_name, name, key, is_def in candidates:
                if key in seen:
                    continue
                seen.add(key)
                devices.append({
                    "id": idx,
                    "name": name,
                    "api": api_name,
                    "channels": int(info.get("max_input_channels", 1)),
                    "sample_rate": int(info.get("default_samplerate", 16000)),
                    "is_default": is_def,
                })
            _DEVICE_CACHE["ts"] = now
            _DEVICE_CACHE["items"] = list(devices)
        except Exception as e:
            log(f"[Audio] Could not query input devices: {e}", level="warning")
    return devices


def resolve_input_candidates(device):
    """Return an ordered list of PortAudio input indices for the requested physical microphone
    across host APIs (WASAPI -> DirectSound -> MME) so if one host API fails, Speak V2 tries
    another host API on the SAME physical microphone before ever falling back to another mic."""
    with _PA_LOCK:
        try:
            all_devs = sd.query_devices()
        except Exception:
            return []

        def _ranked_matches(match_fn):
            hits = []
            for idx, info in enumerate(all_devs):
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                api_name = sd.query_hostapis(info["hostapi"]).get("name", "")
                if api_name not in _API_RANK:
                    continue
                name = str(info.get("name", "")).strip()
                if name.lower().startswith(("microsoft sound mapper", "primary sound capture")):
                    continue
                if match_fn(idx, name):
                    hits.append((_API_RANK[api_name], idx))
            hits.sort()
            return [idx for _, idx in hits]

        if device is None or device == "":
            default_in, default_key = _default_input_key(all_devs)
            if default_key:
                cands = _ranked_matches(lambda _i, n: _device_name_key(n) == default_key)
                if cands:
                    return cands
            return [default_in] if _is_valid_input_index(default_in) else []

        if isinstance(device, int) or (isinstance(device, str) and device.strip().isdigit()):
            idx = int(device)
            if not _is_valid_input_index(idx):
                return []
            target_key = _device_name_key(all_devs[idx].get("name", ""))
            cands = _ranked_matches(lambda _i, n: _device_name_key(n) == target_key) if target_key else []
            if idx not in cands:
                cands.insert(0, idx)
            return cands

        needle = str(device).strip().lower()
        needle_key = _device_name_key(needle)
        # 1. Exact full-name or 26-char key match (groups WASAPI + DirectSound + MME twins!)
        cands = _ranked_matches(
            lambda _i, n: n.lower() == needle or (bool(needle_key) and _device_name_key(n) == needle_key)
        )
        if cands:
            return cands
        # 2. Substring match across ranked APIs
        cands = _ranked_matches(lambda _i, n: needle in n.lower())
        if cands:
            return cands
        # 3. Broader search across any host API
        for idx, info in enumerate(all_devs):
            if int(info.get("max_input_channels", 0)) > 0 and needle in str(info.get("name", "")).lower():
                return [idx]
        return []


def resolve_input_device(device):
    """Resolve None / device name / legacy int index to the best verified PortAudio input index or None.
    Never returns an output-only device index (prevents PaErrorCode -9998 after dock shifts)."""
    cands = resolve_input_candidates(device)
    return cands[0] if cands else None


class _StreamingResampler:
    """Stateful anti-aliased streaming resampler to 16 kHz float32 mono.
    Preserves Butterworth IIR filter state and sample phase across PortAudio blocks
    so there are zero aliasing artifacts, zero boundary clicks, and zero sample drift."""

    def __init__(self, src_rate, target_rate=16000):
        self.src_rate = int(src_rate)
        self.target_rate = int(target_rate)
        self._sos = None
        self._zi = None
        self._int_ratio = (
            self.src_rate // self.target_rate
            if (self.src_rate > self.target_rate and self.src_rate % self.target_rate == 0)
            else 0
        )
        self._phase = 0
        self._step = float(self.src_rate) / float(self.target_rate)
        self._frac_pos = 0.0
        self._prev_sample = None

        if _HAS_SCIPY and self.src_rate > self.target_rate:
            nyq = 0.5 * float(self.src_rate)
            cutoff = min(0.45 * float(self.target_rate), 0.92 * nyq)
            self._sos = _sp_butter(6, cutoff / nyq, btype="low", output="sos")

    def process(self, block):
        arr = np.asarray(block, dtype=np.float32).reshape(-1)
        n = len(arr)
        if n == 0 or self.src_rate == self.target_rate:
            return arr

        if self._sos is not None:
            if self._zi is None:
                self._zi = _sp_sosfilt_zi(self._sos) * float(arr[0])
            filtered, self._zi = _sp_sosfilt(self._sos, arr.astype(np.float64, copy=False), zi=self._zi)
        else:
            filtered = arr.astype(np.float64, copy=False)

        if self._int_ratio > 0:
            out = filtered[self._phase::self._int_ratio]
            self._phase = (self._phase - n) % self._int_ratio
            return out.astype(np.float32, copy=False)

        # Continuous fractional interpolation across block boundaries
        if self._prev_sample is None:
            self._prev_sample = float(filtered[0])
            self._frac_pos = 0.0

        ext = np.empty(n + 1, dtype=np.float64)
        ext[0] = self._prev_sample
        ext[1:] = filtered

        last_valid = float(n - 1)
        if self._frac_pos > last_valid + 1e-12:
            self._frac_pos -= float(n)
            self._prev_sample = float(filtered[-1])
            return np.zeros(0, dtype=np.float32)

        count = int(np.floor((last_valid - self._frac_pos + 1e-12) / self._step)) + 1
        positions = self._frac_pos + np.arange(count, dtype=np.float64) * self._step
        ext_pos = positions + 1.0
        idx0 = np.clip(np.floor(ext_pos).astype(np.int64), 0, n - 1)
        frac = ext_pos - idx0
        out = ext[idx0] * (1.0 - frac) + ext[idx0 + 1] * frac

        self._frac_pos = (self._frac_pos + count * self._step) - float(n)
        self._prev_sample = float(filtered[-1])
        return out.astype(np.float32, copy=False)


def _resample_to_16k(block, src_rate):
    """One-shot anti-aliased resampling to 16 kHz float32 (uses scipy polyphase when available)."""
    arr = np.asarray(block, dtype=np.float32).reshape(-1)
    src_rate = int(src_rate)
    if src_rate == 16000 or len(arr) == 0:
        return arr
    if _HAS_SCIPY and len(arr) >= 8:
        try:
            g = gcd(16000, src_rate)
            return _sp_resample_poly(arr, 16000 // g, src_rate // g).astype(np.float32)
        except Exception:
            pass
    n_out = max(1, int(round(len(arr) * 16000.0 / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, num=len(arr), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def _probe_stream_candidates(cur_dev, target_rate=16000):
    """Order candidate (channels, samplerate) pairs for a device:
    try native sample rate first (cleaner than legacy MME 16 kHz resampling and avoids
    WASAPI -9997 failures), then target_rate and common fallbacks."""
    rates = []
    chans = [1]
    api_name = ""
    dev_name = ""
    try:
        info = sd.query_devices(cur_dev, "input") if cur_dev is not None else sd.query_devices(kind="input")
        api_name = sd.query_hostapis(info["hostapi"]).get("name", "")
        dev_name = str(info.get("name", "")).strip()
        native_sr = int(info.get("default_samplerate", 48000))
        if native_sr > 0:
            rates.append(native_sr)
        if target_rate not in rates:
            rates.append(target_rate)
        if int(info.get("max_input_channels", 1)) >= 2:
            chans.append(2)
    except Exception:
        rates = [target_rate, 48000, 44100]
        chans = [1, 2]
    return chans, rates, api_name, dev_name


def open_safe_input_stream(device, on_mono_16k, target_rate=16000):
    """Open a resilient PortAudio InputStream with COM initialization (WASAPI thread-safe),
    per-device WASAPI -> DirectSound -> MME candidate ordering, stateful anti-aliased resampling,
    and Windows-default fallback if a dock mic disappears. Returns (stream, actual_rate, actual_channels)."""
    _ensure_com_initialized()
    primary = resolve_input_candidates(device)
    explicit = device is not None and device != ""
    fallback = resolve_input_candidates(None)
    dev_candidates = []
    for cand in primary + fallback + [None]:
        if cand not in dev_candidates:
            dev_candidates.append(cand)
    last_err = None
    for cur_dev in dev_candidates:
        chan_candidates, rates_to_try, api_name, dev_name = _probe_stream_candidates(cur_dev, target_rate=target_rate)
        for ch in chan_candidates:
            for sr in rates_to_try:
                try:
                    resampler = _StreamingResampler(sr, target_rate)

                    def _cb(indata, frames, time_info, status, _resampler=resampler):
                        mono = (
                            np.mean(indata, axis=1, dtype=np.float32)
                            if (indata.ndim > 1 and indata.shape[1] > 1)
                            else indata.reshape(-1).copy()
                        )
                        block = _resampler.process(mono)
                        if len(block):
                            on_mono_16k(block)

                    stream = sd.InputStream(
                        samplerate=sr,
                        channels=ch,
                        dtype="float32",
                        device=cur_dev,
                        latency="high",
                        callback=_cb,
                    )
                    stream.start()
                    if explicit and cur_dev not in primary:
                        log(f"[Audio] Saved device {device!r} unavailable; fell back to {dev_name or 'Windows default'}.", level="warning")
                    log(f"[Audio] Opened microphone: {dev_name or 'Windows default'} ({api_name or 'default'}, {sr} Hz, {ch} ch -> 16 kHz mono).")
                    return stream, sr, ch
                except Exception as e:
                    last_err = e
    raise RuntimeError(f"Could not open microphone (device={device!r}): {last_err}")


def compute_spectrum_bars(samples, n_bars=18):
    """Turn a float32 audio block into n_bars normalized levels in [0.0, 1.0].
    Normalizes FFT amplitude to a 512-sample reference so small WASAPI callbacks
    and large MME callbacks produce identical visual sensitivity."""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) < 32:
        return [0.0] * n_bars, 0.0
    rms = float(np.sqrt(np.mean(arr * arr)))
    window = np.hanning(len(arr))
    scale = 512.0 / float(len(arr))
    spec = np.abs(np.fft.rfft(arr * window)) * scale
    lo = max(1, int(len(spec) * 0.015))
    hi = max(lo + n_bars, int(len(spec) * 0.55))
    band = spec[lo:hi]
    if len(band) < n_bars:
        band = np.pad(band, (0, n_bars - len(band)))
    edges = np.linspace(0, len(band), n_bars + 1, dtype=int)
    bars = []
    for i in range(n_bars):
        seg = band[edges[i]:max(edges[i] + 1, edges[i + 1])]
        val = float(np.mean(seg)) if len(seg) else 0.0
        norm = min(1.0, max(0.0, np.log1p(val * 2.4) / 2.5))
        bars.append(round(norm, 3))
    level = min(1.0, rms * 12.0)
    return bars, round(level, 3)


class AudioCaptureEngine:
    """Manages microphone capture with zero-latency pre-roll ring buffer, COM-safe WASAPI
    capture, per-device multi-API fallback, overflow detection, off-callback 512-sample
    spectrum metering, and safe live hot-plug device refresh."""

    SAMPLE_RATE = 16000
    PRE_ROLL_SECONDS = 0.22
    POST_ROLL_SECONDS = 0.24
    MAX_RECORDING_SECONDS = 300
    METER_INTERVAL_SECONDS = 0.04
    METER_WINDOW_SAMPLES = 512

    def __init__(self, device=None, instant_mic=True, on_level=None, on_auto_stop=None):
        self.device = device
        self.instant_mic = bool(instant_mic)
        self.on_level = on_level
        self.on_auto_stop = on_auto_stop

        self._lock = threading.Lock()
        self._stream = None
        self._stream_rate = self.SAMPLE_RATE
        self._stream_dev_id = -1
        self._stream_api = ""
        self._stream_name = ""
        self._stream_fallback = False
        self._resampler = _StreamingResampler(self.SAMPLE_RATE, self.SAMPLE_RATE)
        self._is_recording = False
        self._is_testing = False
        self._frames = []
        self._total_samples = 0
        self._pre_roll = deque(maxlen=48)
        self._meter_ring = deque(maxlen=8)
        self._meter_dirty = False
        self._started_at = 0.0
        self._max_triggered = False
        self._smoothed_bars = [0.0] * 18
        self._meter_stop = threading.Event()
        self._meter_active = threading.Event()
        self._meter_thread = None
        self.last_peak = 0.0
        self.overflow_count = 0

    @property
    def is_recording(self):
        return self._is_recording

    @property
    def is_testing(self):
        return self._is_testing

    @property
    def recording_seconds(self):
        if not self._is_recording:
            return 0.0
        return max(0.0, time.monotonic() - self._started_at)

    def active_device_info(self):
        """Return the ACTUAL physical microphone name, API, and ID currently opened (or resolved)."""
        is_default = self.device is None or self.device == ""
        if self._stream is not None and self._stream_name:
            return {
                "id": self._stream_dev_id,
                "name": self._stream_name,
                "api": self._stream_api,
                "is_default": is_default,
                "fallback": self._stream_fallback,
            }
        dev = self._resolve_device()
        try:
            info = sd.query_devices(dev, "input") if dev is not None else sd.query_devices(kind="input")
            name = str(info.get("name", "Default microphone")).strip()
            api = sd.query_hostapis(info["hostapi"]).get("name", "")
            idx = int(info.get("index", dev if dev is not None else -1))
            return {"id": idx, "name": name, "api": api, "is_default": is_default, "fallback": False}
        except Exception:
            return {
                "id": dev if isinstance(dev, int) else -1,
                "name": self._stream_name or "Windows default microphone",
                "api": self._stream_api,
                "is_default": is_default,
                "fallback": False,
            }

    def _resolve_device(self):
        return resolve_input_device(self.device)

    def _ensure_meter_thread(self):
        if self.on_level is None:
            return
        if self._meter_thread is not None and self._meter_thread.is_alive():
            return
        self._meter_stop.clear()
        self._meter_thread = threading.Thread(target=self._meter_loop, name="speakv2-meter", daemon=True)
        self._meter_thread.start()

    def _meter_loop(self):
        """Off-callback 25 Hz audio spectrum & HUD emitter using a fixed 512-sample rolling window."""
        while not self._meter_stop.is_set():
            if not (self._is_recording or self._is_testing):
                self._meter_active.wait(timeout=0.5)
                self._meter_active.clear()
                continue
            if self._meter_dirty and self.on_level is not None:
                self._meter_dirty = False
                snap = list(self._meter_ring)
                if snap:
                    try:
                        joined = np.concatenate(snap, axis=0).reshape(-1)
                        window = joined[-self.METER_WINDOW_SAMPLES:]
                        bars, level = compute_spectrum_bars(window, 18)
                        smoothed = []
                        for prev, cur in zip(self._smoothed_bars, bars):
                            s = cur if cur > prev else prev * 0.72 + cur * 0.28
                            smoothed.append(round(s, 3))
                        self._smoothed_bars = smoothed
                        rec = self._is_recording
                        self.on_level(smoothed, level, self.recording_seconds if rec else 0.0, rec)
                    except Exception:
                        pass
            self._meter_stop.wait(self.METER_INTERVAL_SECONDS)

    def _open_stream(self):
        if self._stream is not None:
            return True
        _ensure_com_initialized()
        explicit = self.device is not None and self.device != ""
        primary = resolve_input_candidates(self.device)
        if explicit and not primary:
            log(f"[Audio] Saved device {self.device!r} unavailable; falling back to Windows default microphone.", level="warning")
        fallback = resolve_input_candidates(None)
        dev_candidates = []
        for cand in primary + fallback + [None]:
            if cand not in dev_candidates:
                dev_candidates.append(cand)

        last_err = None
        for cur_dev in dev_candidates:
            chan_candidates, rates_to_try, api_name, dev_name = _probe_stream_candidates(
                cur_dev, target_rate=self.SAMPLE_RATE
            )
            for ch in chan_candidates:
                for sr in rates_to_try:
                    try:
                        self._stream_rate = sr
                        self._stream_api = api_name
                        self._stream_name = dev_name or "Windows default microphone"
                        self._stream_dev_id = cur_dev if isinstance(cur_dev, int) else -1
                        self._stream_fallback = bool(explicit and cur_dev not in primary)
                        self._resampler = _StreamingResampler(sr, self.SAMPLE_RATE)
                        self._meter_ring.clear()
                        self._stream = sd.InputStream(
                            samplerate=sr,
                            channels=ch,
                            dtype="float32",
                            device=cur_dev,
                            latency="high",
                            callback=self._callback,
                        )
                        self._stream.start()
                        if self._stream_fallback:
                            log(
                                f"[Audio] Saved device {self.device!r} failed to open ({last_err}); "
                                f"fell back to {self._stream_name} ({api_name}).",
                                level="warning",
                            )
                        log(f"[Audio] Active mic: {self._stream_name} ({api_name or 'default'}, {sr} Hz, {ch} ch -> 16 kHz mono).")
                        return True
                    except Exception as e:
                        last_err = e
                        self._stream = None
        log(f"[Audio] Could not open microphone (device={self.device!r}): {last_err}", level="error")
        return False

    def _close_stream(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        self._meter_ring.clear()

    def warm_start(self):
        with self._lock:
            if self.instant_mic:
                self._open_stream()

    def reconfigure(self, device=None, instant_mic=True):
        _DEVICE_CACHE["ts"] = 0.0
        with self._lock:
            self.device = device
            self.instant_mic = bool(instant_mic)
            if not self._is_recording:
                self._close_stream()
                if self.instant_mic or self._is_testing:
                    self._open_stream()
                    if self._is_testing:
                        self._ensure_meter_thread()
                        self._meter_active.set()

    def refresh_devices(self, force_reinit=True):
        """Safely refresh PortAudio's device list (for hot-plugged USB / Bluetooth / dock mics)
        and re-open the active stream if instant_mic or mic_test is active.
        Returns None if skipped because a recording is currently in progress, else a summary dict."""
        with self._lock:
            if self._is_recording:
                return None
            prev_names = {d["name"] for d in list_input_devices(force_refresh=False)}
            was_open = self._stream is not None
            self._close_stream()
            if force_reinit:
                devices = refresh_portaudio_devices()
            else:
                devices = list_input_devices(force_refresh=True)
            new_names = {d["name"] for d in devices}
            added = sorted(new_names - prev_names)
            removed = sorted(prev_names - new_names)
            if was_open or self.instant_mic or self._is_testing:
                self._open_stream()
                if self._is_testing:
                    self._ensure_meter_thread()
                    self._meter_active.set()
            return {
                "devices": devices,
                "added": added,
                "removed": removed,
                "active_mic": self.active_device_info(),
            }

    def set_mic_test(self, active):
        with self._lock:
            self._is_testing = bool(active)
            if active:
                ok = self._open_stream()
                if ok:
                    self._ensure_meter_thread()
                    self._meter_active.set()
                return ok
            elif not self._is_recording and not self.instant_mic:
                self._close_stream()
            return True

    def start_recording(self):
        with self._lock:
            if self._is_recording:
                return False
            if not self._open_stream():
                return False
            pre_chunks = list(self._pre_roll) if self.instant_mic else []
            if pre_chunks:
                joined = np.concatenate(pre_chunks, axis=0).reshape(-1)
                keep = int(self.PRE_ROLL_SECONDS * self.SAMPLE_RATE)
                sliced = joined[-keep:] if len(joined) > 0 else np.zeros(0, dtype=np.float32)
                self._frames = [sliced] if len(sliced) > 0 else []
                self._total_samples = len(sliced)
            else:
                self._frames = []
                self._total_samples = 0
            self._pre_roll.clear()
            self._started_at = time.monotonic()
            self._max_triggered = False
            self.last_peak = 0.0
            self.overflow_count = 0
            self._is_recording = True
            self._ensure_meter_thread()
            self._meter_active.set()
            return True

    def stop_recording(self, post_roll=True):
        if post_roll and self._is_recording and self.POST_ROLL_SECONDS > 0:
            time.sleep(self.POST_ROLL_SECONDS)
        with self._lock:
            if not self._is_recording:
                return np.zeros(0, dtype=np.float32), 0.0
            self._is_recording = False
            captured = list(self._frames)
            self._frames = []
            overflows = self.overflow_count
            if not self.instant_mic and not self._is_testing:
                self._close_stream()
        if overflows:
            log(f"[Audio] Detected {overflows} PortAudio input overflow(s) during recording.", level="warning")
        if not captured:
            return np.zeros(0, dtype=np.float32), 0.0
        audio = np.concatenate(captured, axis=0).reshape(-1)
        self.last_peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        return audio, len(audio) / float(self.SAMPLE_RATE)

    def cancel_recording(self):
        with self._lock:
            self._is_recording = False
            self._frames = []
            if not self.instant_mic and not self._is_testing:
                self._close_stream()

    def frames_ref(self):
        return self._frames

    def shutdown(self):
        self._meter_stop.set()
        self._meter_active.set()
        with self._lock:
            self._is_recording = False
            self._is_testing = False
            self._frames = []
            self._close_stream()
        if self._meter_thread is not None and self._meter_thread.is_alive():
            self._meter_thread.join(timeout=1.0)

    def _callback(self, indata, frames, time_info, status):
        """Real-time PortAudio callback: strictly lock-free, no FFT, no HUD/SSE I/O."""
        if status and getattr(status, "input_overflow", False):
            self.overflow_count += 1
        mono = (
            np.mean(indata, axis=1, dtype=np.float32)
            if (indata.ndim > 1 and indata.shape[1] > 1)
            else indata.reshape(-1).copy()
        )
        block = self._resampler.process(mono)
        if len(block) == 0:
            return
        recording = self._is_recording
        if recording:
            self._frames.append(block)
            self._total_samples += len(block)
            if self._total_samples / float(self.SAMPLE_RATE) >= self.MAX_RECORDING_SECONDS and not self._max_triggered:
                self._max_triggered = True
                if self.on_auto_stop:
                    threading.Thread(target=self.on_auto_stop, daemon=True).start()
        elif self.instant_mic:
            self._pre_roll.append(block)

        if recording or self._is_testing:
            self._meter_ring.append(block)
            self._meter_dirty = True


class DeviceHotplugWatcher:
    """Monitors Windows live audio capture endpoints every `poll_seconds` (< 0.3 ms WinMM check)
    and invokes `on_change()` whenever a microphone is plugged in, unplugged, or default changes."""

    def __init__(self, on_change, poll_seconds=2.0):
        self.on_change = on_change
        self.poll_seconds = float(poll_seconds)
        self._stop = threading.Event()
        self._thread = None
        self._last_sig = get_live_windows_capture_signature()

    def start(self):
        if _WINMM is None:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._last_sig = get_live_windows_capture_signature()
        self._thread = threading.Thread(target=self._run, name="speakv2-hotplug", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run(self):
        while not self._stop.wait(self.poll_seconds):
            try:
                sig = get_live_windows_capture_signature()
                if sig is not None and self._last_sig is not None and sig != self._last_sig:
                    self._last_sig = sig
                    # Brief settle delay so Windows finishes initializing USB/Bluetooth audio endpoint
                    if self._stop.wait(0.6):
                        return
                    self._last_sig = get_live_windows_capture_signature() or sig
                    if self.on_change:
                        self.on_change()
            except Exception:
                pass


class SilenceWatcher:
    """Stops dictation automatically after `seconds` of silence once speech was heard."""

    POLL_SECONDS = 0.25
    CONTEXT_SECONDS = 0.5

    def __init__(self, frames, seconds, on_silence, sample_rate=16000):
        self.frames = frames
        self.seconds = float(seconds)
        self.on_silence = on_silence
        self.sr = sample_rate
        self.context = np.zeros(0, np.float32)
        self._taken = 0
        self.position = 0
        self.last_speech = None
        self.stop_event = threading.Event()
        self.thread = None

    @property
    def heard(self):
        return self.last_speech is not None

    def start(self):
        self.thread = threading.Thread(target=self._run, name="speakv2-silence", daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop_event.wait(self.POLL_SECONDS):
            try:
                if self.check() and not self.stop_event.is_set():
                    if self.on_silence(self):
                        self.stop_event.set()
                    else:
                        self.last_speech = self.position
            except Exception:
                return

    def check(self, audio=None):
        if audio is None:
            n = len(self.frames)
            if n <= self._taken:
                return False
            audio = np.concatenate(self.frames[self._taken:n], axis=0).reshape(-1)
            self._taken = n
        window = np.concatenate([self.context, audio])
        start = self.position - len(self.context)
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps
            speech = get_speech_timestamps(window, VadOptions(min_silence_duration_ms=300, speech_pad_ms=100))
            if speech:
                self.last_speech = max(self.last_speech or 0, start + speech[-1]["end"])
        except Exception:
            if float(np.sqrt(np.mean(audio * audio))) > 0.012:
                self.last_speech = self.position + len(audio)
        self.position += len(audio)
        self.context = window[-int(self.CONTEXT_SECONDS * self.sr):]
        return self.heard and (self.position - self.last_speech >= self.seconds * self.sr)
