"""
Speak benchmark: runs Speak's 33 multilingual clips (EN, DA, DE, FR + 3 silence)
through Parakeet TDT 0.6B v3 (and optionally Faster-Whisper) and measures
latency, WER, language accuracy, fast-path coverage, and phantom output.
"""

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
import unicodedata
import wave

import numpy as np

BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BENCH_DIR)
sys.path.insert(0, ROOT)

from speak_app.config import DEFAULT_CONFIG
from speak_app.dictionary import Dictionary
from speak_app.llm_engine import LLMEngine
from speak_app.stt_engine import STTEngine

V1_BENCH = BENCH_DIR
SCORING_FILLERS = {
    "um", "umm", "uh", "uhm", "uhh", "hmm", "hm", "erm", "ehm",
    "øh", "øhm", "øhh", "äh", "ähm", "ähh", "euh",
}


def normalize_words(text, drop=()):
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub(r"[^\w\s']", " ", text)
    return [w.strip("'") for w in text.split() if w.strip("'") and w.strip("'") not in drop]


def edit_distance(ref, hyp):
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def read_wav(path):
    with wave.open(path, "rb") as wf:
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return raw


def main():
    ap = argparse.ArgumentParser(description="Benchmark Speak V2 on the 33 multilingual clips")
    ap.add_argument("--engine", default="parakeet", choices=["parakeet", "whisper"])
    ap.add_argument("--whisper-model", default="base")
    ap.add_argument("--ai-mode", default="local", choices=["local", "off"])
    ap.add_argument("--llm", default="gemma4-e2b", choices=["gemma4-e2b", "qwen3-1.7b"])
    ap.add_argument("--only", default="", help="Filter clip IDs by substring")
    ap.add_argument("--out", default="", help="Optional JSON output path")
    args = ap.parse_args()

    corpus_path = os.path.join(V1_BENCH, "corpus.json")
    with open(corpus_path, encoding="utf-8") as f:
        corpus = json.load(f)
    if args.only:
        corpus = [c for c in corpus if args.only in c["id"]]

    cfg = dict(DEFAULT_CONFIG)
    cfg["stt_engine"] = args.engine
    cfg["whisper_model"] = args.whisper_model
    cfg["ai_mode"] = args.ai_mode
    cfg["local_model"] = args.llm

    tmp = tempfile.mkdtemp(prefix="speakv2-bench-")
    dictionary = Dictionary(os.path.join(tmp, "dict.json"))

    t0 = time.perf_counter()
    stt = STTEngine(cfg, dictionary)
    stt.load()
    stt.warm_up()
    llm = LLMEngine(cfg, dictionary)
    llm.load()
    llm.warm_up()
    load_s = time.perf_counter() - t0
    print(f"Engine: {stt.active_model_label()} | AI: {args.ai_mode} ({args.llm}) | Load+warmup: {load_s:.2f}s\n")

    rows = []
    for clip in corpus:
        audio = read_wav(os.path.join(V1_BENCH, "clips", clip["id"] + ".wav"))
        cfg["last_language"] = clip["lang"] or "en"

        ts0 = time.perf_counter()
        raw, lang, prob = stt.transcribe(audio)
        ts1 = time.perf_counter()
        stats = {}
        final = llm.clean_text(raw, lang, verbose=False, stats=stats) if raw else ""
        ts2 = time.perf_counter()

        stt_s = ts1 - ts0
        llm_s = ts2 - ts1
        if clip["kind"] == "silence":
            errors = stt_errors = len(normalize_words(final))
            words = stt_words = 0
        else:
            ref_f, hyp_f = normalize_words(clip["expected"]), normalize_words(final)
            errors, words = edit_distance(ref_f, hyp_f), len(ref_f)
            ref_r, hyp_r = normalize_words(clip["text"], SCORING_FILLERS), normalize_words(raw, SCORING_FILLERS)
            stt_errors, stt_words = edit_distance(ref_r, hyp_r), len(ref_r)

        row = {
            "id": clip["id"], "kind": clip["kind"], "lang": clip["lang"],
            "detected": lang if raw else None, "audio_s": round(len(audio) / 16000.0, 2),
            "stt_s": round(stt_s, 3), "llm_s": round(llm_s, 3), "total_s": round(stt_s + llm_s, 3),
            "used_llm": bool(stats.get("llm")),
            "errors": errors, "words": words, "stt_errors": stt_errors, "stt_words": stt_words,
            "raw": raw, "final": final, "expected": clip["expected"],
        }
        rows.append(row)
        flag = "LLM " if row["used_llm"] else "FAST"
        wer_pct = (100.0 * errors / words) if words else (0.0 if errors == 0 else 100.0)
        print(f"{row['id']:22s} | {row['audio_s']:4.1f}s | STT {stt_s*1000:5.0f}ms | AI {llm_s*1000:5.0f}ms | {flag} | lang={str(row['detected']):4s} | WER {wer_pct:5.1f}% | {final[:55]}")

    speech = [r for r in rows if r["kind"] != "silence"]
    silence = [r for r in rows if r["kind"] == "silence"]
    tot_err = sum(r["errors"] for r in speech)
    tot_w = sum(r["words"] for r in speech)
    stt_err = sum(r["stt_errors"] for r in speech)
    stt_w = sum(r["stt_words"] for r in speech)
    lang_ok = sum(1 for r in speech if r["detected"] == r["lang"])
    fast_cnt = sum(1 for r in speech if not r["used_llm"])
    phantoms = sum(1 for r in silence if r["errors"] > 0)

    summary = {
        "engine": stt.active_model_label(),
        "ai_mode": args.ai_mode,
        "llm": args.llm,
        "load_s": round(load_s, 2),
        "median_stt_s": round(statistics.median(r["stt_s"] for r in speech), 3),
        "mean_stt_s": round(statistics.mean(r["stt_s"] for r in speech), 3),
        "median_total_s": round(statistics.median(r["total_s"] for r in speech), 3),
        "mean_total_s": round(statistics.mean(r["total_s"] for r in speech), 3),
        "wer_pct": round(100.0 * tot_err / max(1, tot_w), 2),
        "stt_wer_pct": round(100.0 * stt_err / max(1, stt_w), 2),
        "lang_acc_pct": round(100.0 * lang_ok / max(1, len(speech)), 1),
        "fast_path_pct": round(100.0 * fast_cnt / max(1, len(speech)), 1),
        "phantoms": f"{phantoms}/{len(silence)}",
        "by_lang": {},
    }
    for lg in ("en", "da", "de", "fr"):
        lr = [r for r in speech if r["lang"] == lg]
        if lr:
            summary["by_lang"][lg] = {
                "wer_pct": round(100.0 * sum(r["errors"] for r in lr) / max(1, sum(r["words"] for r in lr)), 2),
                "stt_wer_pct": round(100.0 * sum(r["stt_errors"] for r in lr) / max(1, sum(r["stt_words"] for r in lr)), 2),
                "median_stt_s": round(statistics.median(r["stt_s"] for r in lr), 3),
            }

    print("\n--- SUMMARY ---")
    print(json.dumps(summary, indent=2))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "clips": rows}, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
