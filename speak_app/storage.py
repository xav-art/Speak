"""
Local SQLite storage for Speak:
- Dictation history with full stage timings, target app, style profile, and audio duration
- Voice Snippets (spoken trigger -> instant expansion)
- App-Aware Style Profiles (app exe/title match -> tone/format profile)
- Aggregated analytics (words, time saved, median latency, fast-path ratio, language split)
"""

from contextlib import contextmanager
import datetime
import json
import os
import sqlite3
import statistics
import threading

from .paths import DATA_DIR, DB_PATH

DEFAULT_STYLES = [
    {
        "id": "outlook",
        "name": "Outlook Mail",
        "match_exe": "olk.exe,outlook.exe,hxmail.exe",
        "match_title": "outlook,mail",
        "style": "formal",
        "custom_note": "Format as clear, polite professional email prose with clean paragraph breaks.",
        "enabled": 1,
    },
    {
        "id": "teams",
        "name": "Microsoft Teams",
        "match_exe": "ms-teams.exe,teams.exe",
        "match_title": "microsoft teams",
        "style": "casual",
        "custom_note": "Keep chat messages direct and natural.",
        "enabled": 1,
    },
    {
        "id": "slack",
        "name": "Slack",
        "match_exe": "slack.exe",
        "match_title": "slack",
        "style": "casual",
        "custom_note": "Keep chat messages concise and natural.",
        "enabled": 1,
    },
    {
        "id": "vscode",
        "name": "VS Code & Terminals",
        "match_exe": "code.exe,cursor.exe,windowsterminal.exe,wt.exe,pwsh.exe,powershell.exe",
        "match_title": "visual studio code,powershell,terminal",
        "style": "technical",
        "custom_note": "Preserve technical identifiers, acronyms, file paths, and code terms.",
        "enabled": 1,
    },
    {
        "id": "word",
        "name": "Word & Confluence",
        "match_exe": "winword.exe",
        "match_title": "word,confluence,notion",
        "style": "formal",
        "custom_note": "Use crisp document punctuation and structured lists.",
        "enabled": 1,
    },
    {
        "id": "crm_support",
        "name": "CRM & Support Portals",
        "match_exe": "",
        "match_title": "salesforce,service portal,submit a ticket,case |,zendesk,freshdesk",
        "style": "formal",
        "custom_note": "Format as clear, polite customer or support correspondence with a blank line after the greeting, neat paragraph breaks, and the sign-off on its own line.",
        "enabled": 1,
    },
]

DEFAULT_SNIPPETS = [
    {
        "trigger": "my signature",
        "expansion": "Best regards,\nYour Name",
        "category": "Email",
        "match_mode": "exact",
    },
    {
        "trigger": "standup update",
        "expansion": "Yesterday:\n- \n\nToday:\n- \n\nBlockers:\n- None",
        "category": "Work",
        "match_mode": "exact",
    },
]


class Storage:
    """Thread-safe local SQLite store for history, snippets, and app styles."""

    def __init__(self, db_path=None):
        self.db_path = db_path or DB_PATH
        os.makedirs(os.path.dirname(self.db_path) or DATA_DIR, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA cache_size=-4000;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS dictations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'dictation',
                    raw_text TEXT NOT NULL,
                    final_text TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    lang_prob REAL NOT NULL DEFAULT 1.0,
                    engine TEXT NOT NULL DEFAULT 'parakeet',
                    model TEXT NOT NULL DEFAULT '',
                    style TEXT NOT NULL DEFAULT 'clean',
                    target_app TEXT NOT NULL DEFAULT '',
                    target_title TEXT NOT NULL DEFAULT '',
                    audio_s REAL NOT NULL DEFAULT 0.0,
                    stt_ms INTEGER NOT NULL DEFAULT 0,
                    llm_ms INTEGER NOT NULL DEFAULT 0,
                    insert_ms INTEGER NOT NULL DEFAULT 0,
                    total_ms INTEGER NOT NULL DEFAULT 0,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    used_llm INTEGER NOT NULL DEFAULT 0,
                    snippet_trigger TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_dictations_created ON dictations(created_at DESC);

                CREATE TABLE IF NOT EXISTS snippets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    expansion TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'General',
                    match_mode TEXT NOT NULL DEFAULT 'exact',
                    uses INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_styles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    match_exe TEXT NOT NULL DEFAULT '',
                    match_title TEXT NOT NULL DEFAULT '',
                    style TEXT NOT NULL DEFAULT 'clean',
                    custom_note TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            seeded = conn.execute("SELECT value FROM meta WHERE key = 'seeded_defaults'").fetchone()
            if not seeded:
                now = datetime.datetime.now().isoformat(timespec="seconds")
                for st in DEFAULT_STYLES:
                    conn.execute(
                        """INSERT OR IGNORE INTO app_styles
                           (id, name, match_exe, match_title, style, custom_note, enabled)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (st["id"], st["name"], st["match_exe"], st["match_title"],
                         st["style"], st["custom_note"], st["enabled"]),
                    )
                for sn in DEFAULT_SNIPPETS:
                    conn.execute(
                        """INSERT OR IGNORE INTO snippets
                           (trigger, expansion, category, match_mode, uses, enabled, created_at)
                           VALUES (?, ?, ?, ?, 0, 1, ?)""",
                        (sn["trigger"], sn["expansion"], sn["category"], sn["match_mode"], now),
                    )
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('seeded_defaults', '1')")
            seeded_sf = conn.execute("SELECT value FROM meta WHERE key = 'seeded_salesforce_style'").fetchone()
            if not seeded_sf:
                sf_rule = next((s for s in DEFAULT_STYLES if s["id"] == "salesforce_support"), None)
                if sf_rule:
                    conn.execute(
                        """INSERT OR IGNORE INTO app_styles
                           (id, name, match_exe, match_title, style, custom_note, enabled)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (sf_rule["id"], sf_rule["name"], sf_rule["match_exe"], sf_rule["match_title"],
                         sf_rule["style"], sf_rule["custom_note"], sf_rule["enabled"]),
                    )
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('seeded_salesforce_style', '1')")

    # ---- Dictations --------------------------------------------------------

    def record_dictation(self, entry):
        now = entry.get("created_at") or datetime.datetime.now().isoformat(timespec="seconds")
        final_text = entry.get("final_text", "")
        words = entry.get("word_count")
        if words is None:
            words = len(final_text.split())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO dictations
                   (created_at, mode, raw_text, final_text, language, lang_prob,
                    engine, model, style, target_app, target_title,
                    audio_s, stt_ms, llm_ms, insert_ms, total_ms,
                    word_count, used_llm, snippet_trigger)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    now,
                    entry.get("mode", "dictation"),
                    entry.get("raw_text", ""),
                    final_text,
                    entry.get("language", "en"),
                    float(entry.get("lang_prob", 1.0)),
                    entry.get("engine", "parakeet"),
                    entry.get("model", ""),
                    entry.get("style", "clean"),
                    entry.get("target_app", ""),
                    entry.get("target_title", ""),
                    round(float(entry.get("audio_s", 0.0)), 2),
                    int(entry.get("stt_ms", 0)),
                    int(entry.get("llm_ms", 0)),
                    int(entry.get("insert_ms", 0)),
                    int(entry.get("total_ms", 0)),
                    int(words),
                    1 if entry.get("used_llm") else 0,
                    entry.get("snippet_trigger", ""),
                ),
            )
            row_id = cur.lastrowid
            row = conn.execute("SELECT * FROM dictations WHERE id = ?", (row_id,)).fetchone()
            return dict(row)

    def list_dictations(self, limit=100, offset=0, search="", language="", app="", mode=""):
        clauses, params = [], []
        if search:
            like = f"%{search}%"
            clauses.append("(final_text LIKE ? OR raw_text LIKE ? OR target_app LIKE ? OR target_title LIKE ?)")
            params.extend([like, like, like, like])
        if language:
            clauses.append("language = ?")
            params.append(language)
        if app:
            clauses.append("target_app = ?")
            params.append(app)
        if mode:
            clauses.append("mode = ?")
            params.append(mode)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock, self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM dictations {where}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM dictations {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                params + [int(limit), int(offset)],
            ).fetchall()
            return {"total": total, "items": [dict(r) for r in rows]}

    def get_dictation(self, item_id):
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM dictations WHERE id = ?", (int(item_id),)).fetchone()
            return dict(row) if row else None

    def update_dictation_text(self, item_id, final_text):
        words = len((final_text or "").split())
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE dictations SET final_text = ?, word_count = ? WHERE id = ?",
                (final_text, words, int(item_id)),
            )
            row = conn.execute("SELECT * FROM dictations WHERE id = ?", (int(item_id),)).fetchone()
            return dict(row) if row else None

    def delete_dictation(self, item_id):
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM dictations WHERE id = ?", (int(item_id),))
            return cur.rowcount > 0

    def clear_dictations(self):
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM dictations")

    # ---- Analytics ---------------------------------------------------------

    def get_analytics(self):
        today = datetime.date.today().isoformat()
        week_ago = (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT created_at, word_count, audio_s, stt_ms, llm_ms, total_ms,
                          used_llm, language, target_app, engine
                   FROM dictations ORDER BY id DESC LIMIT 2000"""
            ).fetchall()

        total_count = len(rows)
        total_words = sum(r["word_count"] for r in rows)
        today_words = sum(r["word_count"] for r in rows if r["created_at"][:10] == today)
        today_count = sum(1 for r in rows if r["created_at"][:10] == today)
        total_audio_s = sum(r["audio_s"] for r in rows)
        # Typing average 42 WPM vs speaking: net minutes saved
        typing_minutes = total_words / 42.0
        speaking_minutes = total_audio_s / 60.0
        minutes_saved = max(0.0, typing_minutes - speaking_minutes)
        wpm = round((total_words / speaking_minutes), 1) if speaking_minutes > 0.05 else 0.0

        totals_ms = [r["total_ms"] for r in rows if r["total_ms"] > 0]
        stt_list = [r["stt_ms"] for r in rows if r["stt_ms"] > 0]
        llm_list = [r["llm_ms"] for r in rows if r["used_llm"] and r["llm_ms"] > 0]
        median_total_ms = int(statistics.median(totals_ms)) if totals_ms else 0
        median_stt_ms = int(statistics.median(stt_list)) if stt_list else 0
        median_llm_ms = int(statistics.median(llm_list)) if llm_list else 0
        fast_path_pct = round(
            100.0 * sum(1 for r in rows if not r["used_llm"]) / total_count, 1
        ) if total_count else 0.0

        by_lang = {}
        by_app = {}
        daily = {}
        for i in range(7):
            d = (datetime.date.today() - datetime.timedelta(days=6 - i)).isoformat()
            daily[d] = {"date": d, "words": 0, "count": 0}
        for r in rows:
            lg = r["language"] or "en"
            by_lang[lg] = by_lang.get(lg, 0) + r["word_count"]
            app = r["target_app"] or "Other"
            by_app[app] = by_app.get(app, 0) + 1
            day = r["created_at"][:10]
            if day >= week_ago and day in daily:
                daily[day]["words"] += r["word_count"]
                daily[day]["count"] += 1

        recent_latencies = [
            {"stt_ms": r["stt_ms"], "llm_ms": r["llm_ms"], "total_ms": r["total_ms"], "engine": r["engine"]}
            for r in reversed(rows[:20])
        ]

        return {
            "total_dictations": total_count,
            "total_words": total_words,
            "today_words": today_words,
            "today_dictations": today_count,
            "minutes_saved": round(minutes_saved, 1),
            "speaking_wpm": wpm,
            "median_total_ms": median_total_ms,
            "median_stt_ms": median_stt_ms,
            "median_llm_ms": median_llm_ms,
            "fast_path_pct": fast_path_pct,
            "by_language": sorted(
                [{"language": k, "words": v} for k, v in by_lang.items()],
                key=lambda x: -x["words"],
            ),
            "top_apps": sorted(
                [{"app": k, "count": v} for k, v in by_app.items()],
                key=lambda x: -x["count"],
            )[:6],
            "daily_7d": list(daily.values()),
            "recent_latencies": recent_latencies,
        }

    # ---- Snippets ----------------------------------------------------------

    def list_snippets(self):
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM snippets ORDER BY uses DESC, trigger COLLATE NOCASE ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_snippet(self, trigger, expansion, category="General", match_mode="exact", enabled=True, snippet_id=None):
        trigger = str(trigger or "").strip()
        expansion = str(expansion or "")
        if not trigger or not expansion:
            raise ValueError("Trigger phrase and expansion text are required.")
        if match_mode not in ("exact", "inline"):
            match_mode = "exact"
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            if snippet_id:
                conn.execute(
                    """UPDATE snippets SET trigger = ?, expansion = ?, category = ?,
                       match_mode = ?, enabled = ? WHERE id = ?""",
                    (trigger, expansion, category or "General", match_mode, 1 if enabled else 0, int(snippet_id)),
                )
                row = conn.execute("SELECT * FROM snippets WHERE id = ?", (int(snippet_id),)).fetchone()
            else:
                conn.execute(
                    """INSERT INTO snippets (trigger, expansion, category, match_mode, uses, enabled, created_at)
                       VALUES (?, ?, ?, ?, 0, ?, ?)
                       ON CONFLICT(trigger) DO UPDATE SET
                         expansion = excluded.expansion,
                         category = excluded.category,
                         match_mode = excluded.match_mode,
                         enabled = excluded.enabled""",
                    (trigger, expansion, category or "General", match_mode, 1 if enabled else 0, now),
                )
                row = conn.execute("SELECT * FROM snippets WHERE trigger = ? COLLATE NOCASE", (trigger,)).fetchone()
            return dict(row)

    def delete_snippet(self, snippet_id):
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM snippets WHERE id = ?", (int(snippet_id),))
            return cur.rowcount > 0

    def note_snippet_use(self, trigger):
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE snippets SET uses = uses + 1 WHERE trigger = ? COLLATE NOCASE", (trigger,))

    # ---- App Styles --------------------------------------------------------

    def list_app_styles(self):
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM app_styles ORDER BY name COLLATE NOCASE ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_app_style(self, rule):
        rid = str(rule.get("id") or "").strip().lower()
        name = str(rule.get("name") or "").strip()
        if not name:
            raise ValueError("Profile name is required.")
        if not rid:
            rid = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-") or f"app-{int(datetime.datetime.now().timestamp())}"
        style = str(rule.get("style") or "clean").strip().lower()
        if style not in ("clean", "casual", "formal", "technical", "verbatim"):
            style = "clean"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO app_styles (id, name, match_exe, match_title, style, custom_note, enabled)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     name = excluded.name,
                     match_exe = excluded.match_exe,
                     match_title = excluded.match_title,
                     style = excluded.style,
                     custom_note = excluded.custom_note,
                     enabled = excluded.enabled""",
                (
                    rid,
                    name,
                    str(rule.get("match_exe") or "").strip().lower(),
                    str(rule.get("match_title") or "").strip().lower(),
                    style,
                    str(rule.get("custom_note") or "").strip(),
                    1 if rule.get("enabled", True) else 0,
                ),
            )
            row = conn.execute("SELECT * FROM app_styles WHERE id = ?", (rid,)).fetchone()
            return dict(row)

    def delete_app_style(self, rule_id):
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM app_styles WHERE id = ?", (str(rule_id),))
            return cur.rowcount > 0

    def match_app_style(self, exe, title, default_style="clean"):
        """Return (style_name, profile_name, custom_note) for the active foreground window."""
        exe_l = (exe or "").lower().strip()
        title_l = (title or "").lower().strip()
        for rule in self.list_app_styles():
            if not rule.get("enabled"):
                continue
            exes = [x.strip() for x in (rule.get("match_exe") or "").split(",") if x.strip()]
            titles = [x.strip() for x in (rule.get("match_title") or "").split(",") if x.strip()]
            if exe_l and any(e == exe_l for e in exes):
                return rule["style"], rule["name"], rule.get("custom_note", "")
            if title_l and any(t in title_l for t in titles):
                return rule["style"], rule["name"], rule.get("custom_note", "")
        return default_style, "Default", ""
