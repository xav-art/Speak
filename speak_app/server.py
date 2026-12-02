"""
Localhost-only (127.0.0.1) HTTP REST + Server-Sent Events (SSE) server for Speak Studio,
plus standalone Windows desktop app window launcher (Microsoft Edge --app mode, zero tabs/address bar).
"""

import ctypes
import ctypes.wintypes as wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import queue
import secrets
import subprocess
import threading
import urllib.parse

from .desktop_window import (
    apply_dwm_chrome,
    find_studio_hwnd,
    force_foreground,
    style_edge_window_async,
)
from .llm_engine import (
    CLOUD_PROVIDERS,
    cloud_key_storage_label,
    cloud_keys_summary,
    gemini_key_storage_label,
    get_cloud_api_key,
    get_gemini_api_key,
    normalize_cloud_provider,
    set_cloud_api_key,
    set_user_gemini_api_key,
)
from .paths import DATA_DIR, UI_DIR, WEBVIEW_PROFILE_DIR, _user32, log

PORT_FILE = os.path.join(DATA_DIR, "runtime.json")

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _find_app_browser():
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def focus_existing_studio_window():
    """Bring an already-open Speak Studio window to the foreground."""
    hwnd = find_studio_hwnd("Speak")
    if hwnd:
        return force_foreground(hwnd)
    return False


def launch_studio_window(url, dark=True):
    """Open Speak Studio as a standalone Windows desktop app window (fallback when native host unavailable)."""
    if focus_existing_studio_window():
        return True
    browser = _find_app_browser()
    os.makedirs(WEBVIEW_PROFILE_DIR, exist_ok=True)
    if browser:
        try:
            subprocess.Popen(
                [
                    browser,
                    f"--app={url}",
                    f"--user-data-dir={WEBVIEW_PROFILE_DIR}",
                    "--window-size=1280,820",
                    "--start-maximized",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                creationflags=0x00000008,  # DETACHED_PROCESS
            )
            style_edge_window_async(dark=dark)
            return True
        except Exception as e:
            log(f"[Studio] Could not launch standalone app window ({e}); opening default browser.", level="warning")
    import webbrowser
    webbrowser.open(url)
    return True


def signal_running_instance():
    """If another Speak V2 instance is already running, ask it to open/focus Speak Studio."""
    if not os.path.isfile(PORT_FILE):
        return False
    try:
        with open(PORT_FILE, "r", encoding="utf-8") as f:
            info = json.load(f)
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{info['port']}/api/actions/focus-studio",
            data=b"{}",
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Speak-Token": info["token"],
            },
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


class StudioServer:
    """Embedded localhost HTTP + SSE server backing Speak Studio."""

    def __init__(self, controller, port=38472, token=None):
        self.ctrl = controller
        self.port = 38472 if port is None else int(port)
        self.token = token or secrets.token_urlsafe(24)
        self.httpd = None
        self.thread = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/?token={self.token}"

    def start(self):
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _check_auth(self, parsed):
                hdr = self.headers.get("X-Speak-Token", "")
                qs = urllib.parse.parse_qs(parsed.query)
                qtok = qs.get("token", [""])[0]
                return secrets.compare_digest(hdr, server_ref.token) or secrets.compare_digest(qtok, server_ref.token)

            def _send_json(self, data, status=200):
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.close_connection = True
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(min(length, 2 * 1024 * 1024))
                return json.loads(raw.decode("utf-8"))

            def _serve_static(self, rel_path):
                rel = rel_path.lstrip("/") or "index.html"
                norm = os.path.normpath(os.path.join(UI_DIR, rel))
                if not os.path.abspath(norm).startswith(os.path.abspath(UI_DIR)):
                    self.send_error(403)
                    return
                if not os.path.isfile(norm):
                    self.send_error(404)
                    return
                ctype, _ = mimetypes.guess_type(norm)
                if norm.endswith(".svg"):
                    ctype = "image/svg+xml"
                elif norm.endswith(".js"):
                    ctype = "application/javascript; charset=utf-8"
                elif norm.endswith(".css"):
                    ctype = "text/css; charset=utf-8"
                elif norm.endswith(".html"):
                    ctype = "text/html; charset=utf-8"
                with open(norm, "rb") as f:
                    body = f.read()
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _handle_sse(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = server_ref.ctrl.events.subscribe()
                try:
                    # Initial snapshot immediately on connect
                    init_payload = json.dumps({"type": "state", "data": server_ref.ctrl.get_state()})
                    self.wfile.write(f"data: {init_payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while server_ref.ctrl.running:
                        try:
                            msg = q.get(timeout=15.0)
                            chunk = f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    server_ref.ctrl.events.unsubscribe(q)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                if not path.startswith("/api/"):
                    self._serve_static(path)
                    return
                if not self._check_auth(parsed):
                    self._send_json({"error": "Unauthorized"}, 401)
                    return

                ctrl = server_ref.ctrl
                qs = urllib.parse.parse_qs(parsed.query)
                try:
                    if path == "/api/events":
                        self._handle_sse()
                        return
                    if path == "/api/state":
                        self._send_json(ctrl.get_state())
                    elif path == "/api/analytics":
                        self._send_json(ctrl.storage.get_analytics())
                    elif path == "/api/history":
                        self._send_json(ctrl.storage.list_dictations(
                            limit=int(qs.get("limit", ["100"])[0]),
                            offset=int(qs.get("offset", ["0"])[0]),
                            search=qs.get("search", [""])[0],
                            language=qs.get("language", [""])[0],
                            app=qs.get("app", [""])[0],
                            mode=qs.get("mode", [""])[0],
                        ))
                    elif path == "/api/dictionary":
                        self._send_json(ctrl.dictionary.snapshot())
                    elif path == "/api/snippets":
                        self._send_json({"items": ctrl.storage.list_snippets()})
                    elif path == "/api/styles":
                        self._send_json({"items": ctrl.storage.list_app_styles()})
                    elif path == "/api/models":
                        self._send_json(ctrl.get_models_state())
                    elif path == "/api/meetings":
                        self._send_json({
                            "recording": ctrl.meetings.is_recording,
                            "progress": dict(ctrl.meetings.processing_status),
                            "profile": ctrl.meetings.profile_info(),
                            "enroll": dict(ctrl.meetings.enroll_progress),
                            "folder": ctrl.meetings.output_folder(),
                            "items": ctrl.meetings.list_transcripts(),
                        })
                    elif path.startswith("/api/meetings/item/"):
                        fname = urllib.parse.unquote(path[len("/api/meetings/item/"):])
                        item = ctrl.meetings.get_transcript(fname)
                        if item:
                            self._send_json(item)
                        else:
                            self._send_json({"error": "Meeting transcript not found."}, 404)
                    else:
                        self._send_json({"error": "Endpoint not found."}, 404)
                except Exception as e:
                    self._send_json({"error": str(e)}, 500)

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                if not self._check_auth(parsed):
                    self._send_json({"error": "Unauthorized"}, 401)
                    return
                ctrl = server_ref.ctrl
                try:
                    body = self._read_json()
                    if path == "/api/settings":
                        updated = ctrl.update_settings(body)
                        if "theme" in body:
                            hwnd = find_studio_hwnd("Speak")
                            if hwnd:
                                apply_dwm_chrome(hwnd, dark=(str(updated.get("theme", "dark")).lower() != "light"))
                        self._send_json({"ok": True, "config": updated})
                    elif path == "/api/hotkeys/save":
                        items = list(ctrl.config.get("custom_hotkeys") or [])
                        hk_str = str(body.get("hotkey") or "").strip().upper()
                        if not hk_str:
                            raise ValueError("Press or enter a key combination.")
                        if ctrl._parse_combo(hk_str) is None:
                            raise ValueError(f"Unsupported key combination: {hk_str}")
                        hid = str(body.get("id") or f"hk-{secrets.token_hex(4)}")
                        entry = {
                            "id": hid,
                            "name": str(body.get("name") or hk_str).strip(),
                            "hotkey": hk_str,
                            "action": str(body.get("action") or "dictate").strip().lower(),
                            "param": str(body.get("param") or "").strip(),
                            "enabled": bool(body.get("enabled", True)),
                        }
                        items = [x for x in items if x.get("id") != hid] + [entry]
                        ctrl.update_settings({"custom_hotkeys": items})
                        self._send_json({"ok": True, "item": entry, "items": items})
                    elif path == "/api/hotkeys/delete":
                        hid = str(body.get("id") or "")
                        items = [x for x in (ctrl.config.get("custom_hotkeys") or []) if x.get("id") != hid]
                        ctrl.update_settings({"custom_hotkeys": items})
                        self._send_json({"ok": True, "items": items})
                    elif path == "/api/actions/dictate/toggle":
                        ctrl.toggle_recording()
                        self._send_json({"ok": True, "recording": ctrl.audio.is_recording})
                    elif path == "/api/actions/dictate/cancel":
                        ctrl.cancel_recording()
                        self._send_json({"ok": True})
                    elif path == "/api/actions/mic-test":
                        ok = ctrl.audio.set_mic_test(bool(body.get("active")))
                        ctrl.refresh_status()
                        self._send_json({"ok": ok, "active": ctrl.audio.is_testing, "active_mic": ctrl.audio.active_device_info()})
                    elif path == "/api/devices/refresh":
                        res = ctrl.refresh_audio_devices(announce=False)
                        self._send_json({
                            "ok": res is not None,
                            "devices": (res or {}).get("devices") if res is not None else ctrl.get_state().get("devices", []),
                            "active_mic": ctrl.audio.active_device_info(),
                            "added": (res or {}).get("added", []),
                            "removed": (res or {}).get("removed", []),
                        })
                    elif path == "/api/actions/focus-studio":
                        threading.Thread(target=ctrl.open_studio, daemon=True).start()
                        self._send_json({"ok": True})
                    elif path == "/api/actions/copy":
                        ok = ctrl.inserter.copy_to_clipboard(str(body.get("text", "")))
                        self._send_json({"ok": ok})
                    elif path == "/api/actions/reinsert":
                        text = str(body.get("text", ""))
                        ok = ctrl.inserter.copy_to_clipboard(text)
                        self._send_json({"ok": ok})
                    elif path == "/api/playground":
                        res = ctrl.run_playground(
                            body.get("text", ""),
                            language=body.get("language"),
                            style=body.get("style", "clean"),
                        )
                        self._send_json(res)
                    elif path == "/api/history/teach":
                        item_id = int(body["id"])
                        new_text = str(body.get("final_text", "")).strip()
                        orig = ctrl.storage.get_dictation(item_id)
                        if not orig:
                            self._send_json({"error": "Dictation not found."}, 404)
                            return
                        learned = ctrl.dictionary.learn_from_correction(orig["final_text"], new_text)
                        updated = ctrl.storage.update_dictation_text(item_id, new_text)
                        ctrl.emit("dictionary_updated", ctrl.dictionary.snapshot())
                        self._send_json({"ok": True, "item": updated, "learned": learned})
                    elif path == "/api/history/delete":
                        ok = ctrl.storage.delete_dictation(int(body["id"]))
                        self._send_json({"ok": ok})
                    elif path == "/api/history/clear":
                        ctrl.storage.clear_dictations()
                        self._send_json({"ok": True})
                    elif path == "/api/dictionary/add":
                        raw = str(body.get("words", ""))
                        added = [w.strip() for w in raw.replace("\n", ",").split(",") if w.strip() and ctrl.dictionary.add(w.strip())]
                        snap = ctrl.dictionary.snapshot()
                        ctrl.emit("dictionary_updated", snap)
                        self._send_json({"ok": True, "added": added, "dictionary": snap})
                    elif path == "/api/dictionary/remove":
                        ok = ctrl.dictionary.remove(body.get("word", ""))
                        snap = ctrl.dictionary.snapshot()
                        ctrl.emit("dictionary_updated", snap)
                        self._send_json({"ok": ok, "dictionary": snap})
                    elif path == "/api/dictionary/correction/add":
                        ok = ctrl.dictionary.add_manual_correction(body.get("heard", ""), body.get("word", ""))
                        snap = ctrl.dictionary.snapshot()
                        ctrl.emit("dictionary_updated", snap)
                        self._send_json({"ok": ok, "dictionary": snap})
                    elif path == "/api/dictionary/correction/remove":
                        ok = ctrl.dictionary.remove_correction(body.get("heard", ""))
                        snap = ctrl.dictionary.snapshot()
                        ctrl.emit("dictionary_updated", snap)
                        self._send_json({"ok": ok, "dictionary": snap})
                    elif path == "/api/snippets/save":
                        item = ctrl.storage.upsert_snippet(
                            trigger=body.get("trigger", ""),
                            expansion=body.get("expansion", ""),
                            category=body.get("category", "General"),
                            match_mode=body.get("match_mode", "exact"),
                            enabled=body.get("enabled", True),
                            snippet_id=body.get("id"),
                        )
                        self._send_json({"ok": True, "item": item, "items": ctrl.storage.list_snippets()})
                    elif path == "/api/snippets/delete":
                        ok = ctrl.storage.delete_snippet(int(body["id"]))
                        self._send_json({"ok": ok, "items": ctrl.storage.list_snippets()})
                    elif path == "/api/styles/save":
                        item = ctrl.storage.upsert_app_style(body)
                        self._send_json({"ok": True, "item": item, "items": ctrl.storage.list_app_styles()})
                    elif path == "/api/styles/delete":
                        ok = ctrl.storage.delete_app_style(body.get("id", ""))
                        self._send_json({"ok": ok, "items": ctrl.storage.list_app_styles()})
                    elif path == "/api/meetings/toggle":
                        ctrl.meetings.toggle_recording()
                        self._send_json({"ok": True, "recording": ctrl.meetings.is_recording})
                    elif path == "/api/meetings/enroll":
                        ok = ctrl.meetings.start_enrollment(int(body.get("seconds", 18)))
                        self._send_json({"ok": ok})
                    elif path == "/api/meetings/profile/delete":
                        ok = ctrl.meetings.delete_profile()
                        self._send_json({"ok": ok})
                    elif path == "/api/meetings/transcribe-file":
                        fpath = str(body.get("path", "")).strip().strip('"')
                        if not os.path.exists(fpath):
                            self._send_json({"error": "File path not found."}, 400)
                            return
                        ctrl.meetings.submit(fpath)
                        self._send_json({"ok": True})
                    elif path == "/api/meetings/rename-speaker":
                        res = ctrl.meetings.rename_speaker(
                            body.get("filename", ""), body.get("old_name", ""), body.get("new_name", "")
                        )
                        if res:
                            self._send_json({"ok": True, "meeting": res})
                        else:
                            self._send_json({"error": "Meeting transcript not found."}, 404)
                    elif path == "/api/meetings/open-folder":
                        folder = ctrl.meetings.output_folder()
                        os.makedirs(folder, exist_ok=True)
                        os.startfile(folder)
                        self._send_json({"ok": True})
                    elif path == "/api/ai/cloud-key":
                        prov = normalize_cloud_provider(body.get("provider", ctrl.llm.cloud_provider))
                        if body.get("clear"):
                            ok = set_cloud_api_key(prov, "")
                        else:
                            key_val = str(body.get("api_key") or "").strip()
                            if not key_val:
                                raise ValueError(f"Enter an API key for {CLOUD_PROVIDERS[prov]['name']}.")
                            ok = set_cloud_api_key(prov, key_val)
                        ctrl.refresh_status()
                        self._send_json({
                            "ok": ok,
                            "provider": prov,
                            "key_set": bool(get_cloud_api_key(prov)),
                            "key_storage": cloud_key_storage_label(prov),
                            "cloud_keys": cloud_keys_summary(),
                        })
                    elif path == "/api/ai/test-cloud":
                        prov = normalize_cloud_provider(body.get("provider", ctrl.llm.cloud_provider))
                        res = ctrl.llm.test_cloud_connection(prov)
                        if res.get("ok") and res.get("model"):
                            ctrl.update_settings({"cloud_provider": prov, "cloud_model": res["model"]})
                        else:
                            ctrl.refresh_status()
                        self._send_json(res)
                    elif path == "/api/ai/gemini-key":
                        if body.get("clear"):
                            ok = set_user_gemini_api_key("")
                        else:
                            key_val = str(body.get("api_key") or "").strip()
                            if not key_val:
                                raise ValueError("Enter a Gemini API key from Google AI Studio.")
                            ok = set_user_gemini_api_key(key_val)
                        ctrl.refresh_status()
                        self._send_json({
                            "ok": ok,
                            "gemini_key_set": bool(get_gemini_api_key()),
                            "gemini_key_storage": gemini_key_storage_label(),
                            "cloud_keys": cloud_keys_summary(),
                        })
                    elif path == "/api/ai/test-gemini":
                        res = ctrl.llm.test_gemini_connection()
                        if res.get("ok") and res.get("model"):
                            ctrl.update_settings({"cloud_provider": "gemini", "cloud_model": res["model"]})
                        else:
                            ctrl.refresh_status()
                        self._send_json(res)
                    elif path == "/api/actions/quit":
                        self._send_json({"ok": True})
                        threading.Timer(0.2, ctrl._quit_from_tray).start()
                    else:
                        self._send_json({"error": "Endpoint not found."}, 404)
                except ValueError as e:
                    self._send_json({"error": str(e)}, 400)
                except Exception as e:
                    self._send_json({"error": str(e)}, 500)

        # Bind strictly to loopback; if configured port is busy, fall back to ephemeral port
        for p in (self.port, 0):
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", p), Handler)
                self.port = self.httpd.server_address[1]
                break
            except OSError:
                continue
        if not self.httpd:
            raise RuntimeError("Could not bind localhost Studio server.")

        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PORT_FILE, "w", encoding="utf-8") as f:
            json.dump({"port": self.port, "token": self.token, "pid": os.getpid()}, f)

        self.thread = threading.Thread(target=self.httpd.serve_forever, name="speak-http", daemon=True)
        self.thread.start()
        log(f"[Studio] Local server running on http://127.0.0.1:{self.port}")
        return self.url

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
        try:
            if os.path.isfile(PORT_FILE):
                os.remove(PORT_FILE)
        except OSError:
            pass
