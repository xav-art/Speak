"""
Personal dictionary and auto-learning for Speak V2.
Preserves full format compatibility with Speak v1's speak_dictionary.json.
"""

import functools
import json
import os
import re
import threading
import time
import unicodedata

from .paths import DATA_DIR, DICTIONARY_PATH, log

MAX_PROMPT_WORDS = 60
AUTO_REPLACE_AFTER = 3

COMMON_WORDS = set("""
the and for not with you this but his from they say her she will one all would
there their what out about who get which when make can like time just him know
take into year your good some could them see other than then now look only come
over think also back after use two how our work first well way even new want
because any these give day most are was were been has had did does said went
made got came took saw knew thought where why here very much many still too again
off down never every own same another both each few more less last next while
before through under between should might must being have that its yes okay
og det den der jeg ikke til med han hun var kan skal vil har havde blev bliver
som men også hvis når hvor hvad hvem hvordan noget nogen alle ingen meget mere
mest lidt dem dig mig sig vores jeres deres denne dette disse være bare kun
und der die das ist nicht ein eine sie wir ihr mit von auf für aber auch wenn
dann noch schon nur sehr mehr kann muss soll wird wurde haben hatte sind war
les des une est pas que qui dans pour avec sur mais aussi tout tous très plus
sont ont été fait être avoir cette ces son ses leur nous vous elle ils elles
""".split())

_WORD_EDGE = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)


def tokenize(text):
    out = []
    for w in re.split(r"\s+", text or ""):
        w = _WORD_EDGE.sub("", w)
        if w:
            out.append(w)
    return out


def edit_distance(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _fold(s):
    return unicodedata.normalize("NFC", s).casefold()


@functools.lru_cache(maxsize=512)
def _word_pattern(word):
    return re.compile(r"(?<!\w)" + re.escape(word).replace(r"\ ", r"\s+") + r"(?!\w)", re.IGNORECASE)


_OPENERS = "\"'\u201c\u201d\u2018\u2019\u201e\u00ab\u00bb([{-\u2013\u2022*\u00b7"
_CLOSERS = "\"'\u201c\u201d\u2018\u2019\u00ab\u00bb)]}"


def _at_sentence_start(text, pos):
    before = text[:pos]
    core = before.rstrip().rstrip(_OPENERS).rstrip()
    if not core or "\n" in before[len(core):]:
        return True
    closed = core.rstrip(_CLOSERS)
    return bool(closed) and closed[-1] in ".!?:\u2026"


def find_edited_region(original, field_value):
    if len(field_value) <= len(original) * 1.5:
        return field_value
    if original in field_value:
        return original
    orig_words = tokenize(original)
    field_words = tokenize(field_value)
    window = len(orig_words)
    if field_words and len(field_words) <= window:
        return field_value
    best_start, best_score = 0, -1
    for i in range(len(field_words) - window + 1):
        matches = sum(1 for j in range(window) if _fold(field_words[i + j]) == _fold(orig_words[j]))
        if matches > best_score:
            best_score, best_start = matches, i
    if best_score < window * 0.3:
        return field_value
    return " ".join(field_words[best_start:best_start + window])


def find_substitutions(orig_words, edited_words):
    m, n = len(orig_words), len(edited_words)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        oi = _fold(orig_words[i - 1])
        for j in range(1, n + 1):
            if oi == _fold(edited_words[j - 1]):
                dp[i][j] = dp[i - 1][j - 1] + 1
            else:
                dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
    aligned = []
    i, j = m, n
    while i > 0 or j > 0:
        if i > 0 and j > 0 and _fold(orig_words[i - 1]) == _fold(edited_words[j - 1]):
            aligned.append((orig_words[i - 1], edited_words[j - 1], i - 1))
            i -= 1
            j -= 1
        elif j > 0 and (i == 0 or dp[i][j - 1] >= dp[i - 1][j]):
            aligned.append((None, edited_words[j - 1], None))
            j -= 1
        else:
            aligned.append((orig_words[i - 1], None, i - 1))
            i -= 1
    aligned.reverse()

    def context_for(idx):
        if idx is None:
            return None
        if idx + 1 < len(orig_words):
            return _fold(orig_words[idx + 1])
        if idx > 0:
            return _fold(orig_words[idx - 1])
        return None

    subs = []
    for k in range(len(aligned)):
        o, e, oi = aligned[k]
        if o is not None and e is not None and o != e:
            subs.append((o, e, context_for(oi)))
            continue
        if k + 1 < len(aligned):
            no, ne, _ = aligned[k + 1]
            if o is not None and e is None and no is None and ne is not None:
                subs.append((o, ne, context_for(oi)))
    return subs


def extract_corrections(original_text, corrected_text, existing_words=()):
    if not original_text or not corrected_text:
        return []
    if original_text.strip() == corrected_text.strip():
        return []
    region = find_edited_region(original_text, corrected_text)
    if region == original_text:
        return []
    orig_words = tokenize(original_text)
    edited_words = tokenize(region)
    if not orig_words or not edited_words:
        return []
    subs = find_substitutions(orig_words, edited_words)
    if len(subs) > len(orig_words) * 0.5:
        return []
    seen = set()
    results = []
    for orig, corrected, context in subs:
        key = _fold(corrected)
        if key in seen or len(corrected) < 3 or key in COMMON_WORDS:
            continue
        if _fold(orig) == key:
            if corrected == orig or not any(c.isupper() for c in corrected):
                continue
        else:
            dist = edit_distance(_fold(orig), key)
            if dist / max(len(orig), len(corrected)) > 0.65:
                continue
        results.append((orig, corrected, context))
        seen.add(key)
    return results


class Dictionary:
    """Thread-safe personal dictionary and learned mishearings store."""

    def __init__(self, path=None):
        self.path = path or DICTIONARY_PATH
        self.lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._read_failed = False
        self.entries = {}
        self.corrections = {}
        self.load()

    def load(self):
        if not os.path.exists(self.path):
            return
        for attempt in range(5):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    entries, corrections = self._parse(json.load(f))
                self.entries, self.corrections = entries, corrections
                return
            except FileNotFoundError:
                return
            except OSError as e:
                if attempt < 4:
                    time.sleep(0.1)
                    continue
                self._read_failed = True
                log(f"[Dictionary] Could not open {self.path} ({e}).", level="warning")
                return
            except (ValueError, TypeError, AttributeError, KeyError) as e:
                backup = f"{self.path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
                try:
                    os.replace(self.path, backup)
                except OSError:
                    self._read_failed = True
                log(f"[Dictionary] Could not parse dictionary ({e}).", level="warning")
                return

    @staticmethod
    def _parse(data):
        if not isinstance(data, dict):
            raise ValueError("not a dictionary file")
        if not isinstance(data.get("words", []), list) or not isinstance(data.get("corrections", []), list):
            raise ValueError("'words' and 'corrections' must be lists")
        entries, corrections = {}, {}
        for e in data.get("words", []):
            if isinstance(e, str):
                e = {"word": e}
            w = str(e.get("word", "")).strip()
            if w:
                entries[_fold(w)] = {
                    "word": w,
                    "source": e.get("source", "manual"),
                    "uses": int(e.get("uses", 0)),
                    "added": e.get("added", time.strftime("%Y-%m-%d")),
                }
        for c in data.get("corrections", []):
            heard = str(c.get("heard", "")).strip()
            word = str(c.get("word", "")).strip()
            if heard and word and _fold(heard) != _fold(word):
                corrections[_fold(heard)] = {
                    "heard": heard,
                    "word": word,
                    "count": int(c.get("count", 1)),
                    "contexts": [str(x) for x in c.get("contexts", []) if x],
                }
        return entries, corrections

    @property
    def read_only(self):
        return self._read_failed

    def save(self):
        os.makedirs(os.path.dirname(self.path) or DATA_DIR, exist_ok=True)
        with self._save_lock:
            with self.lock:
                words = sorted((dict(e) for e in self.entries.values()), key=lambda e: _fold(e["word"]))
                corrections = sorted(
                    (dict(c, contexts=list(c["contexts"])) for c in self.corrections.values()),
                    key=lambda c: _fold(c["heard"]),
                )
            if self._read_failed:
                return
            tmp = self.path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"words": words, "corrections": corrections}, f, indent=2, ensure_ascii=False)
                for attempt in range(10):
                    try:
                        os.replace(tmp, self.path)
                        return
                    except PermissionError:
                        if attempt == 9:
                            raise
                        time.sleep(0.05)
            except Exception as e:
                log(f"[Dictionary] Could not save dictionary ({e}).", level="warning")
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def snapshot(self):
        with self.lock:
            return {
                "words": sorted((dict(e) for e in self.entries.values()), key=lambda e: (-e["uses"], _fold(e["word"]))),
                "corrections": sorted(
                    (dict(c, contexts=list(c["contexts"])) for c in self.corrections.values()),
                    key=lambda c: (-c["count"], _fold(c["heard"])),
                ),
            }

    def add(self, word, source="manual"):
        word = str(word).strip().strip(",;")
        if not word:
            return False
        key = _fold(word)
        with self.lock:
            existing = self.entries.get(key)
            if existing and existing["word"] == word:
                return False
            self.entries[key] = {
                "word": word,
                "source": source,
                "uses": existing["uses"] if existing else 0,
                "added": existing["added"] if existing else time.strftime("%Y-%m-%d"),
            }
        self.save()
        return True

    def remove(self, word):
        key = _fold(str(word).strip())
        with self.lock:
            removed = self.entries.pop(key, None) is not None
            for k in [k for k, c in self.corrections.items() if _fold(c["word"]) == key]:
                del self.corrections[k]
                removed = True
        if removed:
            self.save()
        return removed

    def remove_correction(self, heard):
        key = _fold(str(heard).strip())
        with self.lock:
            removed = self.corrections.pop(key, None) is not None
        if removed:
            self.save()
        return removed

    def clear(self):
        with self.lock:
            self.entries = {}
            self.corrections = {}
        self.save()

    def words(self):
        with self.lock:
            return [e["word"] for e in self.entries.values()]

    def __len__(self):
        return len(self.entries)

    def record_correction(self, heard, word, context=None, count_increment=1):
        key = _fold(heard)
        if key == _fold(word):
            return
        with self.lock:
            c = self.corrections.get(key)
            if c is None:
                c = {"heard": heard, "word": word, "count": 0, "contexts": []}
                self.corrections[key] = c
            c["word"] = word
            c["count"] += count_increment
            if context and context not in c["contexts"]:
                c["contexts"].append(context)

    def add_manual_correction(self, heard, word):
        heard, word = str(heard).strip(), str(word).strip()
        if not heard or not word or _fold(heard) == _fold(word):
            return False
        self.add(word, source="manual")
        self.record_correction(heard, word, count_increment=AUTO_REPLACE_AFTER)
        self.save()
        return True

    def learn_from_correction(self, original_text, corrected_text):
        triples = extract_corrections(original_text, corrected_text, self.words())
        learned = []
        for heard, corrected, context in triples:
            self.add(corrected, source="learned")
            self.record_correction(heard, corrected, context)
            learned.append((heard, corrected))
        if learned:
            self.save()
        return learned

    def note_usage(self, text):
        if not text or not self.entries:
            return
        changed = False
        with self.lock:
            for e in self.entries.values():
                if _word_pattern(e["word"]).search(text):
                    e["uses"] += 1
                    changed = True
        if changed:
            self.save()

    def prompt_words(self, limit=MAX_PROMPT_WORDS):
        with self.lock:
            ranked = sorted(
                self.entries.values(),
                key=lambda e: (-e["uses"], e["added"], _fold(e["word"])),
            )
        return [e["word"] for e in ranked[:limit]]

    def whisper_prompt(self):
        words = self.prompt_words()
        return (", ".join(words) + ".") if words else None

    def correction_pairs(self):
        with self.lock:
            return [(c["heard"], c["word"]) for c in self.corrections.values()]

    @staticmethod
    def casing_is_enforced(word):
        return " " in word or word[1:] != word[1:].lower()

    @staticmethod
    def _expected_form(word, found, text, pos):
        if word == word.lower() and _at_sentence_start(text, pos):
            return found[0] + word[1:]
        return word

    def prepare(self, raw_text, lang):
        if not raw_text:
            return raw_text, "", [], False
        with self.lock:
            corrections = list(self.corrections.values())
            entries = list(self.entries.values())

        text = raw_text
        applied = []
        pending = []
        tokens = [_fold(t) for t in tokenize(text)]
        for c in corrections:
            pat = _word_pattern(c["heard"])
            if not pat.search(text):
                continue
            confirmed = c["count"] >= AUTO_REPLACE_AFTER
            if not confirmed and c["contexts"]:
                heard_tokens = [_fold(t) for t in tokenize(c["heard"])]
                for i, t in enumerate(tokens):
                    if t != heard_tokens[0]:
                        continue
                    end = i + len(heard_tokens)
                    neighbours = set()
                    if end < len(tokens):
                        neighbours.add(tokens[end])
                    if i > 0:
                        neighbours.add(tokens[i - 1])
                    if neighbours & set(c["contexts"]):
                        confirmed = True
                        break
            if confirmed:
                text = pat.sub(c["word"], text)
                applied.append((c["heard"], c["word"]))
            else:
                pending.append((c["heard"], c["word"]))

        keep, respell = [], []
        needs_llm = bool(pending)
        claimed = set()
        for e in sorted(entries, key=lambda e: -len(e["word"])):
            word = e["word"]
            wrong, right = None, []
            for m in _word_pattern(word).finditer(text):
                if m.start() in claimed and m.end() - 1 in claimed:
                    continue
                claimed.update(range(m.start(), m.end()))
                expected = self._expected_form(word, m.group(0), text, m.start())
                if m.group(0) == expected:
                    if expected not in right:
                        right.append(expected)
                elif wrong is None:
                    wrong = (m.group(0), expected)
            keep.extend(f for f in right if wrong is None or f == word)
            if wrong is not None:
                respell.append(wrong)
                if not self.casing_is_enforced(word) and word != word.lower():
                    needs_llm = True

        hint = self._build_hint(lang, pending + respell, keep)
        return text, hint, applied, needs_llm

    @staticmethod
    def _build_hint(lang, pairs, keep):
        if not pairs and not keep:
            return ""
        if lang == "da":
            label, spelled, keep_label, tail = "Personlig ordbog", "staves", "behold", "Brug præcis disse stavemåder."
        elif lang == "de":
            label, spelled, keep_label, tail = "Persönliches Wörterbuch", "wird geschrieben", "behalte", "Verwende genau diese Schreibweisen."
        elif lang == "fr":
            label, spelled, keep_label, tail = "Dictionnaire personnel", "s'écrit", "garde", "Utilise exactement ces orthographes."
        else:
            label, spelled, keep_label, tail = "Personal dictionary", "is spelled", "keep", "Use exactly these spellings."
        parts = [f"'{a}' {spelled} '{b}'" for a, b in pairs[:12]]
        if keep:
            parts.append(f"{keep_label} " + ", ".join(f"'{w}'" for w in keep[:12]))
        return f"\n{label}: " + "; ".join(parts) + f". {tail}"

    def apply_casing(self, text):
        if not text or not self.entries:
            return text
        with self.lock:
            words = [e["word"] for e in self.entries.values()]
        for w in words:
            if not w or not self.casing_is_enforced(w):
                continue
            text = _word_pattern(w).sub(
                lambda m, w=w: self._expected_form(w, m.group(0), m.string, m.start()), text
            )
        return text
