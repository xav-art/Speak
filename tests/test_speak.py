"""Comprehensive unit and API integration tests for Speak."""

import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from speak_app import audio, config, hud_overlay, lang_detect, live_pipeline, llm_engine, meeting, paths, storage, text_rules, tray, vault
from speak_app.app import SpeakController
from speak_app.dictionary import Dictionary
from speak_app.server import StudioServer


class TestLanguageDetect(unittest.TestCase):
    def test_detects_four_languages(self):
        self.assertEqual(lang_detect.detect_language("Please send the report before Friday morning.")[0], "en")
        self.assertEqual(lang_detect.detect_language("Kan du sende tilbuddet til Lars på fredag?")[0], "da")
        self.assertEqual(lang_detect.detect_language("Ich glaube, wir brauchen vier neue Kassen für die Filiale.")[0], "de")
        self.assertEqual(lang_detect.detect_language("Est-ce que vous pouvez me rappeler demain matin ?")[0], "fr")

    def test_short_ambiguous_respects_prior(self):
        self.assertEqual(lang_detect.detect_language("OK", prior="da")[0], "da")
        self.assertEqual(lang_detect.detect_language("Jira", prior="de")[0], "de")


class TestTextRules(unittest.TestCase):
    def test_fillers_and_commands(self):
        self.assertEqual(text_rules.strip_leading_fillers("Um, yes please.", "en"), "Yes please.")
        self.assertEqual(text_rules.strip_leading_fillers("Øh, det er fint.", "da"), "Det er fint.")
        # German 'um' is a word, never stripped
        self.assertEqual(text_rules.strip_leading_fillers("Um zehn Uhr.", "de"), "Um zehn Uhr.")
        cmd = text_rules.apply_spoken_commands("Hi Anna, new line Please review this. Scratch that. Thanks.", "en")
        self.assertIn("\n", cmd)
        self.assertNotIn("Please review this", cmd)
        self.assertIn("Thanks.", cmd)
        # "Next line" command works after a pause, but not as a noun phrase ("next line of code")
        cmd2 = text_rules.apply_spoken_commands("With your order. Next line The only thing we can do.", "en")
        self.assertEqual(cmd2, "With your order.\nThe only thing we can do.")
        noun = text_rules.apply_spoken_commands("Check the next line of code.", "en")
        self.assertNotIn("\n", noun)

    def test_snippets_exact_and_inline(self):
        snippets = [
            {"trigger": "my signature", "expansion": "Best regards,\nXavier", "match_mode": "exact", "enabled": 1},
            {"trigger": "my email", "expansion": "xavier@example.com", "match_mode": "inline", "enabled": 1},
        ]
        out, trig = text_rules.apply_snippets("My signature.", snippets)
        self.assertEqual(trig, "my signature")
        self.assertEqual(out, "Best regards,\nXavier")

        out2, trig2 = text_rules.apply_snippets("Send it to my email today.", snippets)
        self.assertEqual(trig2, "my email")
        self.assertEqual(out2, "Send it to xavier@example.com today.")

    def test_casual_style_drops_trailing_period(self):
        self.assertEqual(text_rules.apply_style_postprocess("Sounds good, see you soon.", "casual"), "Sounds good, see you soon")
        self.assertEqual(text_rules.apply_style_postprocess("Sounds good, see you soon.", "formal"), "Sounds good, see you soon.")

    def test_faithfulness_guard(self):
        self.assertTrue(text_rules.cleanup_is_faithful("Um I think we should send it.", "I think we should send it.", "en"))
        self.assertFalse(text_rules.cleanup_is_faithful("Send it today.", "Do not send it today.", "en"))
        self.assertFalse(text_rules.cleanup_is_faithful("We cannot help you today.", "We can help you today.", "en"))
        self.assertFalse(text_rules.cleanup_is_faithful("I think we should ask Sarah first.", "Ask Sarah.", "en"))
        # Regression: English "also" must never be dropped (only German "also" is a filler)
        self.assertFalse(text_rules.cleanup_is_faithful("Maybe it's also much better.", "Maybe it's much better.", "en"))
        self.assertTrue(text_rules.cleanup_is_faithful("Also, wir fangen jetzt an.", "Wir fangen jetzt an.", "de"))
        # Phonetic ASR mishearing fixes must be accepted while semantic rewrites & number changes stay blocked
        self.assertTrue(text_rules.cleanup_is_faithful(
            "Making a new test in the withpad right now.",
            "Making a new test in the notepad right now.",
            "en",
        ))
        self.assertTrue(text_rules.cleanup_is_faithful(
            "You need to go back install so the stab install can refront the order.",
            "You need to go back in store so the staff in store can refund the order.",
            "en",
        ))
        self.assertTrue(text_rules.cleanup_is_faithful(
            "En direction du centre ville d'Aus demain.",
            "En direction du centre ville d'Aarhus demain.",
            "fr",
            vocab=["Aarhus"],
        ))
        self.assertFalse(text_rules.cleanup_is_faithful(
            "Please check the stock levels today.",
            "Please verify the inventory today.",
            "en",
        ))
        self.assertFalse(text_rules.cleanup_is_faithful(
            "We need fifty chairs in the room.",
            "We need sixty chairs in the room.",
            "en",
        ))
        # Partial-word stutters ("I w I would") and stem stutters ("formated format") + greeting spacing pass
        self.assertTrue(text_rules.cleanup_is_faithful(
            "hello Thank you for coming in. I w I would like a more formated format as an output.",
            "Hello,\n\nThank you for coming in.\n\nI would like a more formatted format as an output.",
            "en",
        ))
        self.assertTrue(text_rules.cleanup_is_faithful(
            "We sh we should send a more formated format today.",
            "We should send a more formatted today.",
            "en",
        ))
        # Short real words must still NEVER be dropped silently
        self.assertFalse(text_rules.cleanup_is_faithful(
            "I can help you tomorrow.",
            "I help you tomorrow.",
            "en",
        ))


class TestDictionary(unittest.TestCase):
    def test_add_learn_and_apply_casing(self):
        with tempfile.TemporaryDirectory() as td:
            d = Dictionary(os.path.join(td, "dict.json"))
            self.assertTrue(d.add("Øresund Bridge"))
            self.assertTrue(d.add("PowerBI"))
            self.assertEqual(d.apply_casing("Check øresund bridge in powerbi."), "Check Øresund Bridge in PowerBI.")

            learned = d.learn_from_correction("Please message Anika about the budget.", "Please message Annika about the budget.")
            self.assertEqual(learned, [("Anika", "Annika")])
            # Confirmed in same context ("about")
            text, _, applied, _ = d.prepare("Ask Anika about the release.", "en")
            self.assertEqual(text, "Ask Annika about the release.")
            self.assertEqual(applied, [("Anika", "Annika")])


class TestStorage(unittest.TestCase):
    def test_dictations_analytics_snippets_and_styles(self):
        with tempfile.TemporaryDirectory() as td:
            st = storage.Storage(os.path.join(td, "test.db"))
            row = st.record_dictation({
                "raw_text": "um hello teams",
                "final_text": "Hello Teams",
                "language": "en",
                "engine": "parakeet",
                "style": "casual",
                "target_app": "ms-teams.exe",
                "audio_s": 2.0,
                "stt_ms": 310,
                "llm_ms": 0,
                "insert_ms": 40,
                "total_ms": 350,
                "used_llm": False,
            })
            self.assertEqual(row["word_count"], 2)
            listed = st.list_dictations(search="Teams")
            self.assertEqual(listed["total"], 1)

            analytics = st.get_analytics()
            self.assertEqual(analytics["total_dictations"], 1)
            self.assertEqual(analytics["median_stt_ms"], 310)
            self.assertEqual(analytics["fast_path_pct"], 100.0)

            style, prof, _ = st.match_app_style("ms-teams.exe", "Chat | Microsoft Teams")
            self.assertEqual(style, "casual")
            self.assertEqual(prof, "Microsoft Teams")

            # CRM & Support Portal Chrome tabs match formal; generic Chrome tabs stay clean
            sf_style, sf_prof, _ = st.match_app_style("chrome.exe", "Submit a ticket : Customer Service Portal - Google Chrome")
            self.assertEqual(sf_style, "formal")
            self.assertEqual(sf_prof, "CRM & Support Portals")
            sf_case_style, _, _ = st.match_app_style("chrome.exe", "00412891 | Case | Salesforce - Google Chrome")
            self.assertEqual(sf_case_style, "formal")
            gen_style, gen_prof, _ = st.match_app_style("chrome.exe", "Google Docs - Google Chrome")
            self.assertEqual(gen_style, "clean")
            self.assertEqual(gen_prof, "Default")

            sn = st.upsert_snippet("test trigger", "Expanded text", category="Work", match_mode="exact")
            self.assertEqual(sn["trigger"], "test trigger")
            self.assertTrue(st.delete_snippet(sn["id"]))


class TestMeetingHelpers(unittest.TestCase):
    def test_parse_and_rename_speaker(self):
        md = (
            "# Meeting 2026-11-24 10:00\n\n"
            "**Date:** Tuesday 24 November 2026, 10:00\n"
            "**Duration:** 12 min\n"
            "**Speakers:** Me, Person 1\n"
            "**Languages:** English\n\n"
            "## Summary\n\nReviewed rollout.\n\n"
            "## Action items\n\n- **Person 1:** Send updated schedule.\n\n"
            "## Transcript\n\n"
            "**[00:00:05] Me:** Can you send the schedule?\n\n"
            "**[00:00:12] Person 1:** Yes, I will send it today.\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "2026-11-24 10-00 Meeting.md")
            with open(p, "w", encoding="utf-8") as f:
                f.write(md)
            parsed = meeting.parse_meeting_markdown(p)
            self.assertEqual(parsed["turn_count"], 2)
            self.assertEqual(parsed["speakers"], ["Me", "Person 1"])
            self.assertEqual(len(parsed["action_items"]), 1)

            self.assertTrue(meeting.rename_speaker_in_markdown(p, "Person 1", "Mette"))
            after = meeting.parse_meeting_markdown(p)
            self.assertEqual(after["speakers"], ["Me", "Mette"])
            self.assertIn("Mette", after["action_items"][0])


class TestHUDAndAudioAndTray(unittest.TestCase):
    def test_hud_renders_all_states(self):
        bars = [0.2 + (i % 5) * 0.15 for i in range(18)]
        for st in ("idle", "recording", "command", "processing", "success", "error"):
            img = hud_overlay.render_hud_image(st, bars, elapsed_s=4.2, label="CLEAN", sublabel="0.34s", hovered=(st == "idle"))
            self.assertEqual(img.mode, "RGBA")
            self.assertGreater(img.width, 40)
            self.assertGreater(img.height, 8)

    def test_hud_window_lifecycle_with_tray(self):
        """Regression test: FloatingHUD and TrayIcon must share WNDCLASSEXW without ctypes clash."""
        cfg = dict(config.DEFAULT_CONFIG)
        cfg["hud_enabled"] = True
        cfg["hud_idle_bar"] = False
        hud = hud_overlay.FloatingHUD(cfg)
        hud.start()
        import time
        deadline = time.monotonic() + 2.0
        while hud._hwnd is None and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            self.assertIsNotNone(hud._hwnd, "FloatingHUD failed to create its Win32 layered window")
        finally:
            hud.stop()

    def test_spectrum_bars(self):
        t512 = np.linspace(0, 512 / 16000.0, 512, dtype=np.float32)
        wave_512 = 0.25 * np.sin(2 * np.pi * 440 * t512)
        bars, level = audio.compute_spectrum_bars(wave_512, 18)
        self.assertEqual(len(bars), 18)
        self.assertGreater(level, 0.0)
        self.assertTrue(all(0.0 <= b <= 1.0 for b in bars))

        # Small 160-sample WASAPI callback block must match 512-sample MME sensitivity
        t160 = np.linspace(0, 160 / 16000.0, 160, dtype=np.float32)
        wave_160 = 0.25 * np.sin(2 * np.pi * 440 * t160)
        bars_small, level_small = audio.compute_spectrum_bars(wave_160, 18)
        self.assertAlmostEqual(level_small, level, delta=0.05)
        self.assertGreater(max(bars_small), 0.5 * max(bars))

    def test_device_hotplug_watcher_triggers_on_signature_change(self):
        from unittest.mock import patch
        import time

        sigs = [
            (("Mic A", 2),),
            (("Mic A", 2),),
            (("Mic A", 2), ("Headset B", 1)),
            (("Mic A", 2), ("Headset B", 1)),
        ]
        idx = {"i": 0}
        def _fake_sig():
            val = sigs[min(idx["i"], len(sigs) - 1)]
            idx["i"] += 1
            return val

        fired = __import__("threading").Event()
        with patch.object(audio, "get_live_windows_capture_signature", side_effect=_fake_sig), \
             patch.object(audio, "_WINMM", object()):
            w = audio.DeviceHotplugWatcher(on_change=fired.set, poll_seconds=0.02)
            w.start()
            try:
                self.assertTrue(fired.wait(timeout=1.5), "Hotplug watcher did not fire when a new mic appeared")
            finally:
                w.stop()

    def test_tray_icon_assets_and_dots(self):
        ico = tray.ensure_app_icons()
        self.assertTrue(os.path.isfile(ico))
        px = tray.dot_pixels(16, (122, 160, 224, 255))
        self.assertEqual(px.shape, (16, 16, 4))


class TestLivePipelineAndGeminiCloud(unittest.TestCase):
    def test_find_cut_sample_valley_on_long_audio(self):
        sr = 16000
        # 8 seconds of signal with a quiet valley around 6.0 s
        t = np.linspace(0, 8.0, 8 * sr, dtype=np.float32)
        sig = 0.25 * np.sin(2 * np.pi * 220 * t)
        sig[int(5.9 * sr):int(6.15 * sr)] *= 0.01
        cut = live_pipeline._find_cut_sample(sig, sr=sr, force_s=7.5)
        self.assertGreaterEqual(cut, int(5.0 * sr))
        self.assertLessEqual(cut, int(7.5 * sr))

    def test_gemini_payload_builder_and_cloud_mode(self):
        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "cloud"
        cfg["cloud_model"] = "gemini-2.5-flash-lite"
        with tempfile.TemporaryDirectory() as td:
            eng = llm_engine.LLMEngine(cfg, Dictionary(os.path.join(td, "d.json")))
            payload = eng.build_gemini_payload("Clean text.", "Uh hello world", max_tokens=128, temperature=0.1)
            self.assertEqual(payload["generationConfig"]["thinkingConfig"]["thinkingBudget"], 0)
            self.assertEqual(payload["contents"][0]["parts"][0]["text"], "Uh hello world")
            self.assertEqual(payload["systemInstruction"]["parts"][0]["text"], "Clean text.")

    def test_windows_credential_vault_roundtrip(self):
        target = "Speak:UnitTestTemp"
        try:
            self.assertTrue(vault.write_secret("unit-test-placeholder-value", target=target))
            self.assertEqual(vault.read_secret(target=target), "unit-test-placeholder-value")
            self.assertTrue(vault.delete_secret(target=target))
            self.assertEqual(vault.read_secret(target=target), "")
        finally:
            vault.delete_secret(target=target)

    def test_cloud_ai_switches_off_when_offline(self):
        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "cloud"
        with tempfile.TemporaryDirectory() as td:
            eng = llm_engine.LLMEngine(cfg, Dictionary(os.path.join(td, "d.json")))
            llm_engine.note_network_offline(10.0)
            try:
                stats = {}
                out = eng.clean_text("Uh hello world, new line test.", "en", stats=stats)
                self.assertFalse(stats["llm"], "Cloud AI must switch off automatically when offline")
                self.assertIn("Hello world", out)
            finally:
                llm_engine.clear_network_cache()

    def test_live_pipeline_never_drops_uncommitted_audio_on_stop(self):
        """Regression test: if stop fires before a chunk commits, consumed_samples must NOT advance
        so finish() returns 100% of remaining audio in the tail for full decoding before paste."""
        sr = 16000
        full_audio = 0.2 * np.ones(4 * sr, dtype=np.float32)

        class _DummyCtrl:
            engine_lock = __import__("threading").RLock()
            audio = type("A", (), {"is_recording": False})()
            def emit(self, *a, **kw):
                pass

        pipe = live_pipeline.LiveDictationPipeline(_DummyCtrl(), [full_audio], {"style": "clean"})
        pipe.stop_event.set()
        # Attempt to process a chunk AFTER stop_event was set: must return False and keep consumed=0
        ok = pipe._process_chunk(full_audio[:2 * sr], 2 * sr)
        self.assertFalse(ok)
        chunks, tail, merged_raw, tail_overlap = pipe.finish(full_audio)
        self.assertEqual(chunks, [])
        self.assertEqual(merged_raw, "")
        self.assertFalse(tail_overlap)
        self.assertEqual(len(tail), len(full_audio))

    def test_overlap_transcript_merger_heals_cut_edge_and_punctuation(self):
        # 1. Heals bogus mid-sentence period at chunk cut boundary
        merged = live_pipeline.merge_overlapping_transcripts(
            "The mug is no longer available and our collection is changing.",
            "collection is changing every season.",
            overlap_used=True,
        )
        self.assertEqual(merged, "The mug is no longer available and our collection is changing every season.")

        # 2. Heals corrupted cut-edge word ("has to" -> "has dropped") using overlapped anchor
        healed = live_pipeline.merge_overlapping_transcripts(
            "Making a new test in the notepad, I'm not sure why the quality has to",
            "not sure why the quality has dropped so much and I suspect Gemini.",
            overlap_used=True,
        )
        self.assertEqual(
            healed,
            "Making a new test in the notepad, I'm not sure why the quality has dropped so much and I suspect Gemini.",
        )

        # 3. Also heals when next chunk starts mid-word
        healed2 = live_pipeline.merge_overlapping_transcripts(
            "I'm not sure why the quality has to",
            "ot sure why the quality has dropped so much.",
            overlap_used=True,
        )
        self.assertEqual(healed2, "I'm not sure why the quality has dropped so much.")

        # 4. Does not duplicate a short tail already contained in previous chunk
        nodup = live_pipeline.merge_overlapping_transcripts(
            "Everything looks good to me today.",
            "to me today.",
            overlap_used=True,
        )
        self.assertEqual(nodup, "Everything looks good to me today.")

        # 5. Fuzzy proper-noun spelling drift across overlap still deduplicates cleanly
        fuzzy = live_pipeline.merge_overlapping_transcripts(
            "Please send the report to Annika and Mikel in Arceus.",
            "Mikkel in Ars. No, thank you.",
            overlap_used=True,
        )
        self.assertEqual(fuzzy, "Please send the report to Annika and Mikkel in Ars. No, thank you.")

    def test_live_pipeline_rewinds_tail_and_defers_audible_empty_stt(self):
        sr = 16000
        full_audio = 0.25 * np.sin(2 * np.pi * 300 * np.arange(8 * sr, dtype=np.float32) / sr)

        class _DummySTT:
            def __init__(self, reply):
                self.reply = reply
            def transcribe(self, audio_data, language=None, skip_vad=False):
                return self.reply, "en", 0.99

        class _DummyCtrl:
            def __init__(self, reply):
                self.engine_lock = __import__("threading").RLock()
                self.audio = type("A", (), {"is_recording": True})()
                self.stt = _DummySTT(reply)
            def emit(self, *a, **kw):
                pass

        # 1. Audible chunk returning empty STT must NOT advance consumed_samples (no silent drop!)
        pipe_empty = live_pipeline.LiveDictationPipeline(_DummyCtrl(""), [full_audio], {"style": "clean"})
        ok = pipe_empty._process_chunk(full_audio[:4 * sr], 4 * sr)
        self.assertFalse(ok)
        self.assertTrue(pipe_empty._stalled)
        self.assertEqual(pipe_empty.consumed_samples, 0)

        # 2. Committed chunk + short 0.8s tail must rewind tail by TAIL_CONTEXT_S (1.6s)
        pipe_ok = live_pipeline.LiveDictationPipeline(_DummyCtrl("Hello world from Speak."), [full_audio], {"style": "clean"})
        ok2 = pipe_ok._process_chunk(full_audio[:int(7.2 * sr)], int(7.2 * sr))
        self.assertTrue(ok2)
        chunks, tail, merged_raw, tail_overlap = pipe_ok.finish(full_audio)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(merged_raw, "Hello world from Speak.")
        self.assertTrue(tail_overlap)
        self.assertAlmostEqual(len(tail) / sr, 0.8 + live_pipeline.LiveDictationPipeline.TAIL_CONTEXT_S, places=2)

    def test_streaming_resampler_anti_aliasing_and_stale_device_guard(self):
        for sr in (48000, 44100):
            t = np.arange(sr, dtype=np.float32) / sr
            sig = 0.5 * np.sin(2 * np.pi * 1000 * t) + 0.5 * np.sin(2 * np.pi * 12000 * t)
            res = audio._StreamingResampler(sr, 16000)
            out = np.concatenate([res.process(sig[i:i + 960]) for i in range(0, len(sig), 960)])
            self.assertEqual(len(out), 16000)
            body = out[1600:]
            spec = np.abs(np.fft.rfft(body))
            freqs = np.fft.rfftfreq(len(body), d=1 / 16000)
            p_1k = spec[np.argmin(np.abs(freqs - 1000))]
            p_alias = spec[np.argmin(np.abs(freqs - 4000))]
            self.assertLess(p_alias / max(p_1k, 1e-9), 0.05, f"Alias tone leaked for sr={sr}")

        # Out-of-range / invalid int device index must safely resolve to None
        self.assertIsNone(audio.resolve_input_device(99999))
        self.assertEqual(audio.resolve_input_candidates(99999), [])

        # Multi-API candidate resolution returns WASAPI -> DirectSound -> MME for the same physical mic
        from unittest.mock import patch
        fake_devs = [
            {"name": "Headset (ACCENTUM Plus)", "hostapi": 0, "max_input_channels": 1, "default_samplerate": 44100.0},
            {"name": "Headset (ACCENTUM Plus)", "hostapi": 1, "max_input_channels": 1, "default_samplerate": 44100.0},
            {"name": "Headset (ACCENTUM Plus)", "hostapi": 2, "max_input_channels": 2, "default_samplerate": 48000.0},
        ]
        fake_apis = [{"name": "MME"}, {"name": "Windows DirectSound"}, {"name": "Windows WASAPI"}]
        with patch.object(audio.sd, "query_devices", side_effect=lambda *a, **kw: fake_devs[a[0]] if a else fake_devs), \
             patch.object(audio.sd, "query_hostapis", side_effect=lambda i: fake_apis[i]):
            cands = audio.resolve_input_candidates("Headset (ACCENTUM Plus)")
            self.assertEqual(cands, [2, 1, 0])

    def test_cloud_payload_includes_fewshot_and_personal_vocab(self):
        from unittest.mock import patch
        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "cloud"
        cfg["cloud_model"] = "gemini-3.5-flash-lite"
        with tempfile.TemporaryDirectory() as td:
            d = Dictionary(os.path.join(td, "d.json"))
            d.add("Aarhus")
            d.add("Nordic Craft")
            eng = llm_engine.LLMEngine(cfg, d)
            payload = eng.build_gemini_payload(
                "Clean text.", "Raw input", examples=llm_engine.CLOUD_FEWSHOT_EXAMPLES
            )
            # 5 examples * 2 turns + 1 user turn = 11 content items
            self.assertEqual(len(payload["contents"]), len(llm_engine.CLOUD_FEWSHOT_EXAMPLES) * 2 + 1)
            self.assertEqual(payload["contents"][-1]["parts"][0]["text"], "Raw input")

            captured = {}
            def _fake_call(system_text, user_text, **kwargs):
                captured["system"] = system_text
                captured["examples"] = kwargs.get("examples")
                return "You need to go back in store so we can refund the order in Aarhus."

            with patch.object(eng, "_call_gemini", side_effect=_fake_call):
                out = eng._format_chunk_cloud(
                    "You need to go back install so we can refront the order in Aus.", "en"
                )
            self.assertIn("Aarhus", captured["system"])
            self.assertIn("Nordic Craft", captured["system"])
            self.assertEqual(captured["examples"], llm_engine.CLOUD_FEWSHOT_EXAMPLES)
            self.assertEqual(out, "You need to go back in store so we can refund the order in Aarhus.")

            # Technical / casual styles use compact examples without email-style greeting breaks
            captured.clear()
            with patch.object(eng, "_call_gemini", side_effect=lambda s, u, **kw: captured.update(examples=kw.get("examples"), system=s) or u):
                eng._format_chunk_gemini("Check the deploy logs.", "en", style="technical")
            self.assertEqual(captured["examples"], llm_engine.CLOUD_COMPACT_EXAMPLES)

            # Standard formatting settings shape both guidance and few-shot examples dynamically
            cfg_custom = dict(config.DEFAULT_CONFIG)
            cfg_custom["format_greeting_breaks"] = False
            cfg_custom["format_auto_paragraphs"] = True
            cfg_custom["format_signoff_breaks"] = False
            cfg_custom["default_style_note"] = "Use concise British English."
            guidance = llm_engine.build_style_guidance(cfg_custom, style="clean")
            self.assertIn("Keep opening greetings inline", guidance)
            self.assertIn("neat paragraphs", guidance)
            self.assertIn("Keep closing sign-offs inline", guidance)
            self.assertIn("Use concise British English.", guidance)
            ex = llm_engine._cloud_examples_for(cfg_custom, style="clean")
            self.assertTrue(ex[0][1].startswith("Hello, Thank you"))
            self.assertIn("this morning.\n\nPlease let me know", ex[0][1])
            self.assertTrue(ex[0][1].endswith("anything else. Have a nice day."))


class TestStudioServerAPI(unittest.TestCase):
    def test_rest_api_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = dict(config.DEFAULT_CONFIG)
            cfg["ai_mode"] = "off"
            cfg["warm_up"] = False
            ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False, persist_config=False)
            ctrl.storage = storage.Storage(os.path.join(td, "api.db"))
            ctrl.dictionary = Dictionary(os.path.join(td, "dict.json"))
            ctrl.llm.dictionary = ctrl.dictionary

            srv = StudioServer(ctrl, port=0, token="test-secret-token")
            srv.start()
            base = f"http://127.0.0.1:{srv.port}"
            try:
                # 1. Unauthorized without token
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/api/state", timeout=3)
                self.assertEqual(ctx.exception.code, 401)

                # 2. Authorized state & analytics
                req = urllib.request.Request(f"{base}/api/state", headers={"X-Speak-Token": "test-secret-token"})
                with urllib.request.urlopen(req, timeout=3) as r:
                    st = json.loads(r.read().decode("utf-8"))
                self.assertIn("engine", st)

                # 3. Playground test with spoken command & filler removal (deterministic offline)
                payload = json.dumps({
                    "text": "Uh hello team, new line bullet point check metrics.",
                    "language": "en",
                    "style": "clean",
                }).encode("utf-8")
                req2 = urllib.request.Request(
                    f"{base}/api/playground",
                    data=payload,
                    method="POST",
                    headers={"Content-Type": "application/json", "X-Speak-Token": "test-secret-token"},
                )
                with urllib.request.urlopen(req2, timeout=3) as r:
                    pg = json.loads(r.read().decode("utf-8"))
                self.assertIn("- Check metrics.", pg["final_text"])

                # 4. Custom hotkey save & delete
                hk_payload = json.dumps({
                    "name": "Dictate Danish",
                    "hotkey": "CTRL+ALT+D",
                    "action": "dictate_lang",
                    "param": "da",
                }).encode("utf-8")
                req3 = urllib.request.Request(
                    f"{base}/api/hotkeys/save",
                    data=hk_payload,
                    method="POST",
                    headers={"Content-Type": "application/json", "X-Speak-Token": "test-secret-token"},
                )
                with urllib.request.urlopen(req3, timeout=3) as r:
                    hk_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(hk_res["ok"])
                self.assertEqual(len(hk_res["items"]), 1)

                # 5. Static HTML serves cleanly
                with urllib.request.urlopen(f"{base}/index.html", timeout=3) as r:
                    html = r.read().decode("utf-8")
                self.assertIn("<title>Speak</title>", html)
                self.assertIn("set-cloud-provider", html)

                # 6. Hot-plug device refresh endpoint responds cleanly
                from unittest.mock import patch
                with patch.object(ctrl.audio, "refresh_devices", return_value={
                    "devices": [{"id": 24, "name": "Headset (ACCENTUM Plus)", "api": "Windows WASAPI", "is_default": False}],
                    "added": ["Headset (ACCENTUM Plus)"],
                    "removed": [],
                    "active_mic": {"id": 24, "name": "Headset (ACCENTUM Plus)", "api": "Windows WASAPI", "is_default": False, "fallback": False},
                }):
                    req4 = urllib.request.Request(
                        f"{base}/api/devices/refresh",
                        data=b"{}",
                        method="POST",
                        headers={"Content-Type": "application/json", "X-Speak-Token": "test-secret-token"},
                    )
                    with urllib.request.urlopen(req4, timeout=3) as r:
                        ref = json.loads(r.read().decode("utf-8"))
                self.assertTrue(ref["ok"])
                self.assertEqual(ref["added"], ["Headset (ACCENTUM Plus)"])
            finally:
                srv.stop()
                ctrl.shutdown()

    def test_live_pipeline_incremental_snapshot_exactness(self):
        """O(new) incremental _snapshot_pending matches full-slice across multiple frames."""
        import numpy as np
        from speak_app.live_pipeline import LiveDictationPipeline

        f1 = np.arange(0, 1000, dtype=np.float32)
        f2 = np.arange(1000, 2500, dtype=np.float32)
        f3 = np.arange(2500, 4000, dtype=np.float32)
        frames = [f1, f2]

        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "off"
        cfg["warm_up"] = False
        ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False, persist_config=False)
        try:
            pipe = LiveDictationPipeline(ctrl, frames, {"style": "clean"}, overrides={"lang": "en"})
            # Initial snapshot: full 2500 samples
            s1, total1 = pipe._snapshot_pending()
            self.assertEqual(total1, 2500)
            self.assertEqual(len(s1), 2500)
            self.assertEqual(float(s1[0]), 0.0)
            self.assertEqual(float(s1[-1]), 2499.0)

            # Advance consumed_samples into middle of frame 2 (1400 samples)
            pipe.consumed_samples = 1400
            frames.append(f3)
            s2, total2 = pipe._snapshot_pending()
            self.assertEqual(total2, 4000)
            self.assertEqual(len(s2), 2600)
            self.assertEqual(float(s2[0]), 1400.0)
            self.assertEqual(float(s2[-1]), 3999.0)

            # Advance past all frames -> empty
            pipe.consumed_samples = 4000
            s3, total3 = pipe._snapshot_pending()
            self.assertEqual(total3, 4000)
            self.assertEqual(len(s3), 0)
        finally:
            ctrl.shutdown()

    def test_meeting_cloud_summary_opt_in_and_offline_skip(self):
        """Meeting Studio stays local when meeting_cloud_ai is False and uses active Cloud provider only when opted in."""
        from unittest.mock import patch

        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "cloud"
        cfg["cloud_provider"] = "claude"
        cfg["meeting_cloud_ai"] = False
        cfg["warm_up"] = False
        ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False, persist_config=False)
        try:
            turns = [
                {"label": "Alex", "start": 0.0, "end": 4.0, "text": "Let's ship Speak v2 on Friday."},
                {"label": "Clara", "start": 4.5, "end": 8.0, "text": "Agreed, I will run final QA Thursday."},
            ]
            # 1. Default privacy: meeting_cloud_ai=False NEVER calls cloud, even when online
            with patch("speak_app.llm_engine.is_internet_available", return_value=True), \
                 patch.object(ctrl.llm, "summarize_meeting_cloud") as mock_cloud, \
                 patch.object(ctrl.llm, "load_separate_instance", return_value=None) as mock_local:
                out_default = ctrl.meetings._summarize_turns(turns)
            mock_cloud.assert_not_called()
            mock_local.assert_called_once()
            self.assertEqual(out_default, "")

            # 2. Opted in + Offline -> returns empty cleanly without calling cloud
            ctrl.config["meeting_cloud_ai"] = True
            with patch("speak_app.llm_engine.is_internet_available", return_value=False):
                out_off = ctrl.meetings._summarize_turns(turns)
            self.assertEqual(out_off, "")

            # 3. Opted in + Online -> invokes active Cloud provider and returns Markdown minutes
            cloud_reply = (
                "## Summary\nTeam aligned on shipping Speak v2.\n\n"
                "## Decisions\n- Ship Speak v2 on Friday\n\n"
                "## Action items\n- Clara: Run final QA Thursday"
            )
            with patch("speak_app.llm_engine.is_internet_available", return_value=True), \
                 patch("speak_app.llm_engine.get_cloud_api_key", return_value="unit-test-key"), \
                 patch.object(ctrl.llm, "_call_cloud", return_value=cloud_reply) as mock_call:
                out_on = ctrl.meetings._summarize_turns(turns)
            mock_call.assert_called_once()
            self.assertIn("## Summary", out_on)
            self.assertIn("Ship Speak v2 on Friday", out_on)
            self.assertIn("Clara: Run final QA Thursday", out_on)
        finally:
            ctrl.shutdown()

    def test_multi_provider_cloud_payloads_routing_and_custom_validation(self):
        """Verify OpenAI, Anthropic Claude, DeepSeek, and Custom OpenAI-compatible adapters & security guards."""
        from unittest.mock import patch

        # 1. URL scheme validation rejects file:// and bad URLs, normalizes trailing /chat/completions
        with self.assertRaises(ValueError):
            llm_engine.validate_custom_base_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            llm_engine.validate_custom_base_url("not-a-url")
        self.assertEqual(
            llm_engine.validate_custom_base_url("https://api.groq.com/openai/v1/chat/completions"),
            "https://api.groq.com/openai/v1",
        )
        self.assertTrue(llm_engine.is_local_url("http://127.0.0.1:11434/v1"))
        self.assertTrue(llm_engine.is_internet_available(provider="custom", custom_base_url="http://localhost:11434/v1"))

        # 2. Reasoning <think> tags stripped cleanly
        self.assertEqual(
            llm_engine._strip_reasoning_tags("<think>planning...</think>\nHello team."),
            "Hello team.",
        )

        with tempfile.TemporaryDirectory() as td:
            d = Dictionary(os.path.join(td, "d.json"))

            # 3. OpenAI payload + max_completion_tokens variant
            cfg = dict(config.DEFAULT_CONFIG)
            cfg["ai_mode"] = "cloud"
            cfg["cloud_provider"] = "openai"
            cfg["cloud_model"] = "gpt-4.1-mini"
            eng = llm_engine.LLMEngine(cfg, d)
            oai_p = eng.build_openai_payload("gpt-4.1-mini", "Sys", "Raw", max_tokens=200, temperature=0.1, examples=[("a", "b")])
            self.assertEqual(oai_p["model"], "gpt-4.1-mini")
            self.assertEqual(len(oai_p["messages"]), 4)
            self.assertEqual(oai_p["max_tokens"], 200)
            oai_r = eng.build_openai_payload("gpt-5-mini", "Sys", "Raw", max_tokens=200, use_max_completion_tokens=True)
            self.assertIn("max_completion_tokens", oai_r)
            self.assertNotIn("temperature", oai_r)

            # 4. Anthropic Claude payload + routing
            ant_p = eng.build_anthropic_payload("claude-haiku-4-5", "Sys", "Raw", max_tokens=256, examples=[("a", "b")])
            self.assertEqual(ant_p["system"], "Sys")
            self.assertEqual(ant_p["messages"][-1], {"role": "user", "content": "Raw"})

            cfg["cloud_provider"] = "claude"
            cfg["cloud_model"] = "claude-haiku-4-5"
            eng.load()
            with patch.object(eng, "_call_anthropic", return_value="Cleaned by Claude.") as mock_claude:
                out = eng._call_cloud("Sys", "Raw")
            mock_claude.assert_called_once()
            self.assertEqual(out, "Cleaned by Claude.")

            # 5. DeepSeek routing uses OpenAI-compatible transport
            cfg["cloud_provider"] = "deepseek"
            cfg["cloud_model"] = "deepseek-chat"
            eng.load()
            with patch.object(eng, "_call_openai_compatible", return_value="Cleaned by DeepSeek.") as mock_ds:
                out_ds = eng._call_cloud("Sys", "Raw")
            mock_ds.assert_called_once()
            self.assertEqual(mock_ds.call_args[0][0], "deepseek")
            self.assertEqual(out_ds, "Cleaned by DeepSeek.")

            # 6. Custom localhost Ollama endpoint works without an API key
            cfg["cloud_provider"] = "custom"
            cfg["cloud_custom_base_url"] = "http://localhost:11434/v1"
            cfg["cloud_provider_models"] = {"custom": "llama3.2"}
            eng.load()
            self.assertTrue(eng.cloud_ready("custom"))

            # 7. Meeting cleanup respects meeting_cloud_ai privacy gate
            cfg["cloud_provider"] = "openai"
            cfg["meeting_cloud_ai"] = False
            eng.load()
            with patch("speak_app.llm_engine.get_cloud_api_key", return_value="unit-test-key"), \
                 patch("speak_app.llm_engine.is_internet_available", return_value=True), \
                 patch.object(eng, "_call_cloud") as mock_cloud:
                stats = {}
                eng.clean_text("Uh we need to check the schedule today.", "en", meeting=True, stats=stats)
            mock_cloud.assert_not_called()
            self.assertFalse(stats["llm"])

    def test_cloud_key_and_test_api_endpoints(self):
        """Verify /api/ai/cloud-key and /api/ai/test-cloud handle provider switching safely."""
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            cfg = dict(config.DEFAULT_CONFIG)
            cfg["ai_mode"] = "off"
            cfg["warm_up"] = False
            ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False, persist_config=False)
            ctrl.storage = storage.Storage(os.path.join(td, "cloud_api.db"))
            ctrl.dictionary = Dictionary(os.path.join(td, "dict.json"))
            ctrl.llm.dictionary = ctrl.dictionary
            srv = StudioServer(ctrl, port=0, token="tok-cloud")
            srv.start()
            base = f"http://127.0.0.1:{srv.port}"
            headers = {"Content-Type": "application/json", "X-Speak-Token": "tok-cloud"}
            try:
                # Invalid custom URL is rejected with HTTP 400
                bad_req = urllib.request.Request(
                    f"{base}/api/settings",
                    data=json.dumps({"cloud_custom_base_url": "file:///C:/Windows"}).encode("utf-8"),
                    method="POST",
                    headers=headers,
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_req, timeout=3)
                self.assertEqual(ctx.exception.code, 400)

                # Switch provider to DeepSeek and test connection via mocked adapter
                with patch.object(ctrl.llm, "test_cloud_connection", return_value={
                    "ok": True,
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "models": [{"id": "deepseek-chat", "name": "deepseek-chat"}],
                    "elapsed_ms": 142,
                    "message": "Connected to DeepSeek / deepseek-chat (142 ms).",
                }):
                    req = urllib.request.Request(
                        f"{base}/api/ai/test-cloud",
                        data=json.dumps({"provider": "deepseek"}).encode("utf-8"),
                        method="POST",
                        headers=headers,
                    )
                    with urllib.request.urlopen(req, timeout=3) as r:
                        res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(res["ok"])
                self.assertEqual(res["provider"], "deepseek")
                self.assertEqual(ctrl.config["cloud_provider"], "deepseek")
                self.assertEqual(ctrl.config["cloud_model"], "deepseek-chat")
            finally:
                srv.stop()
                ctrl.shutdown()

    def test_end_to_end_live_chunked_job_runs_single_llm_pass_and_heals_boundary(self):
        """Full _process_job test with live chunks + overlapped tail verifies single LLM call and merged text."""
        from unittest.mock import patch

        sr = 16000
        full_audio = 0.25 * np.sin(2 * np.pi * 260 * np.arange(8 * sr, dtype=np.float32) / sr)

        cfg = dict(config.DEFAULT_CONFIG)
        cfg["ai_mode"] = "cloud"
        cfg["cloud_provider"] = "gemini"
        cfg["cloud_model"] = "gemini-2.5-flash-lite"
        cfg["warm_up"] = False
        cfg["sound_cues"] = False
        with tempfile.TemporaryDirectory() as td:
            ctrl = SpeakController(config=cfg, load_models=False, enable_desktop=False, persist_config=False)
            ctrl.storage = storage.Storage(os.path.join(td, "e2e.db"))
            ctrl.dictionary = Dictionary(os.path.join(td, "d.json"))
            ctrl.llm.dictionary = ctrl.dictionary
            try:
                fake_pipe = type("P", (), {
                    "finish": lambda self, audio: (
                        [{"raw": "Making a new test in the withpad, I'm not sure why the quality has to", "lang": "en", "prob": 0.99}],
                        full_audio[int(5.6 * sr):],
                        "Making a new test in the withpad, I'm not sure why the quality has to",
                        True,
                    )
                })()

                inserted = []
                llm_calls = []

                def _fake_transcribe(audio_data, language=None, skip_vad=False):
                    return "why the quality has dropped so much. Maybe it's also much faster.", "en", 0.99

                def _fake_gemini(system_text, user_text, **kwargs):
                    llm_calls.append(user_text)
                    return "Making a new test in the notepad, I'm not sure why the quality has dropped so much. Maybe it's also much faster."

                with patch.object(ctrl.stt, "transcribe", side_effect=_fake_transcribe), \
                     patch.object(ctrl.inserter, "insert_text", side_effect=lambda t: inserted.append(t) or True), \
                     patch("speak_app.llm_engine.get_cloud_api_key", return_value="unit-test-placeholder-key"), \
                     patch("speak_app.llm_engine.is_internet_available", return_value=True), \
                     patch.object(ctrl.llm, "_call_gemini", side_effect=_fake_gemini):
                    ctrl._process_job({
                        "audio": full_audio,
                        "duration": 8.0,
                        "mode": "dictation",
                        "target": {"exe": "Notepad.exe", "title": "Notepad", "style": "clean", "note": ""},
                        "selection": "",
                        "overrides": {},
                        "live_pipeline": fake_pipe,
                    })

                self.assertEqual(len(llm_calls), 1, "Gemini must be called ONCE on the full merged transcript")
                self.assertIn("why the quality has dropped so much", llm_calls[0])
                self.assertEqual(
                    inserted,
                    ["Making a new test in the notepad, I'm not sure why the quality has dropped so much. Maybe it's also much faster."],
                )
            finally:
                ctrl.shutdown()


if __name__ == "__main__":
    unittest.main()
