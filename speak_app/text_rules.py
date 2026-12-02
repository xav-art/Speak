"""
Pure text rules shared by dictation, style transforms, snippets, and meetings.
No Windows, audio, or model calls: 100% deterministic and unit-tested.
"""

from collections import Counter
from difflib import SequenceMatcher
import re
import unicodedata

HARD_FILLERS = {
    "umm", "uh", "uhh", "uhm", "hmm", "hm", "erm", "ehm",
    "øh", "øhm", "øhh", "äh", "ähm", "ähh", "euh",
}

LANGUAGE_FILLERS = {"en": {"um", "er", "eh"}, "da": {"um"}, "fr": {"um"}, "de": set()}
_LEADING_ONLY = {"de": r"e(?=[ \t]*,)"}


def fillers_for(lang):
    if lang in LANGUAGE_FILLERS:
        return HARD_FILLERS | LANGUAGE_FILLERS[lang]
    return HARD_FILLERS | {"um"}


SOFT_FILLERS = {
    "en": {"like", "basically", "actually", "literally"},
    "da": {"altså", "sådan", "ikk", "nå"},
    "de": {"also", "quasi", "sozusagen", "halt", "eigentlich", "naja"},
    "fr": {"ben", "bah", "genre", "quoi", "bon"},
}

FILLER_PHRASES = {
    "en": {"you know", "i mean", "sort of", "kind of"},
    "da": {"du ved", "ikke også", "hvad hedder det", "hvad hedder han", "hvad hedder hun"},
    "de": {"weißt du", "sag ich mal", "na ja"},
    "fr": {"en fait", "du coup", "tu sais", "tu vois", "je veux dire"},
}

COMMAND_PHRASES = {
    "bullet point", "new line", "next line", "new paragraph", "next paragraph", "full stop", "period",
    "comma", "question mark", "exclamation mark", "exclamation point", "scratch that", "delete that",
    "no wait",
    "punkt", "linje", "ny linje", "afsnit", "nyt afsnit", "linjeskift", "punktum", "komma",
    "spørgsmålstegn", "udråbstegn", "slet det", "nej vent",
    "aufzählungspunkt", "zeile", "neue zeile", "absatz", "neuer absatz", "fragezeichen",
    "ausrufezeichen", "streich das", "nein warte",
    "puce", "point", "ligne", "à la ligne", "nouvelle ligne", "nouveau paragraphe", "virgule",
    "point d'interrogation", "point d'exclamation", "non attends",
}

FAST_PATH_MAX_WORDS = 8


def _filler_alternation(lang):
    return "|".join(sorted((re.escape(f) for f in fillers_for(lang)), key=len, reverse=True))


_LEADING_FILLER, _INNER_FILLER = {}, {}


def _leading_filler_re(lang):
    if lang not in _LEADING_FILLER:
        alternation = _filler_alternation(lang) + (f"|{_LEADING_ONLY[lang]}" if lang in _LEADING_ONLY else "")
        _LEADING_FILLER[lang] = re.compile(
            rf"^(?:(?:{alternation})(?=[\s,.…!?;:]|$)[\s,.…!?;:\-–]*)+", re.IGNORECASE
        )
    return _LEADING_FILLER[lang]


def _inner_filler_re(lang):
    if lang not in _INNER_FILLER:
        _INNER_FILLER[lang] = re.compile(
            rf"(?:,[ \t]*)?(?<![\w\-])(?:{_filler_alternation(lang)})(?![\w\-])(?:[ \t]*,)?", re.IGNORECASE
        )
    return _INNER_FILLER[lang]


def words_of(text):
    out = []
    for w in unicodedata.normalize("NFC", text or "").lower().split():
        w = w.strip(".,;:!?\"'()[]…-–")
        if w:
            out.append(w)
    return out


def _contains_phrase(words, phrases):
    joined = f" {' '.join(words)} "
    return any(f" {p} " in joined for p in phrases)


def _has_inner_capital(text):
    first = text.split(maxsplit=1)[0] if text.split() else ""
    return any(ch.isupper() for ch in first[1:])


def strip_leading_fillers(text, lang=None):
    parts = re.split(r"(?<=[.!?])(\s+)", (text or "").strip())
    out = []
    for i in range(0, len(parts), 2):
        sentence = parts[i]
        cleaned = _leading_filler_re(lang).sub("", sentence)
        if cleaned and (cleaned != sentence or (i > 0 and not out)) and not _has_inner_capital(cleaned):
            cleaned = cleaned[0].upper() + cleaned[1:]
        if cleaned:
            if out:
                out.append(parts[i - 1])
            out.append(cleaned)
    return "".join(out)


def has_soft_filler(text, lang):
    if _contains_phrase(words_of(text), FILLER_PHRASES.get(lang, ())):
        return True
    soft = SOFT_FILLERS.get(lang, set())
    if not soft:
        return False
    pattern = r"(?:^|[,.!?]\s*)(?:{0})(?=[\s,.!?]|$)|(?:^|\s)(?:{0}),".format(
        "|".join(re.escape(w) for w in soft)
    )
    return re.search(pattern, unicodedata.normalize("NFC", text).lower()) is not None


def has_disfluency(text, lang=None):
    words = words_of(text)
    fillers = fillers_for(lang)
    if any(w in fillers for w in words):
        return True
    return any(a == b for a, b in zip(words, words[1:]))


_GREETING_STARTERS = {"hello", "hi", "hey", "dear", "hej", "kære", "hallo", "guten", "bonjour", "bonsoir", "salut", "cher", "chère"}
_NON_STUTTER_SHORT = {
    "i", "a", "an", "to", "in", "on", "at", "of", "or", "as", "is", "it", "be", "by", "we", "he",
    "me", "my", "no", "so", "do", "go", "up", "if", "us", "the", "and", "for", "not", "but", "can",
    "all", "one", "out", "you", "our", "are", "was", "has", "had", "may", "now", "see", "who", "how",
    "og", "er", "en", "et", "vi", "du", "på", "af", "om", "de", "da", "nu", "ja", "jo", "se", "gå",
    "im", "am", "zu", "es", "in", "an", "um", "ob", "ja", "so", "da", "wo", "du", "er", "wir",
    "le", "la", "un", "du", "au", "ce", "se", "me", "te", "en", "et", "ou", "où", "je", "tu", "il", "on", "ne", "à", "å",
}


def needs_llm(text, lang=None, max_words=FAST_PATH_MAX_WORDS):
    words = words_of(text)
    if len(words) > max_words:
        return True
    if len(words) >= 3 and words[0] in _GREETING_STARTERS:
        return True
    if any(ch.isdigit() for ch in text):
        return True
    if _contains_phrase(words, COMMAND_PHRASES):
        return True
    return has_disfluency(text, lang) or has_soft_filler(text, lang)


def light_cleanup(text):
    lines = [" ".join(line.split()) for line in (text or "").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip("\n"))
    if text and text[0].islower() and not _has_inner_capital(text):
        text = text[0].upper() + text[1:]
    if text and text[-1] not in ".!?:,;":
        text += "."
    return text


def apply_style_postprocess(text, style="clean"):
    """Zero-latency deterministic style adjustments after cleanup."""
    if not text or style in ("clean", "verbatim", "formal", "technical"):
        return text
    if style == "casual":
        # Single short chat line: drop trailing full stop like natural chat messages
        if "\n" not in text and len(text.split()) <= 14 and text.endswith(".") and not text.endswith(".."):
            return text[:-1]
    return text


def apply_snippets(text, snippets):
    """Apply voice snippets deterministically (<1 ms).
    Returns (resulting_text, matched_trigger_or_empty)."""
    if not text or not snippets:
        return text, ""
    norm_full = " ".join(words_of(text))
    active = [s for s in snippets if s.get("enabled", 1) and s.get("trigger")]
    # Exact full-utterance match first
    for s in active:
        trig_norm = " ".join(words_of(s["trigger"]))
        if trig_norm and norm_full == trig_norm:
            return s["expansion"], s["trigger"]
    # Inline phrase replacement for inline snippets
    matched = ""
    out = text
    for s in sorted(active, key=lambda x: -len(x["trigger"])):
        if s.get("match_mode") != "inline":
            continue
        pat = re.compile(r"(?<!\w)" + re.escape(s["trigger"].strip()) + r"(?!\w)", re.IGNORECASE)
        if pat.search(out):
            out = pat.sub(lambda _: s["expansion"], out)
            if not matched:
                matched = s["trigger"]
    return out, matched


def keep_question_mark(before, after):
    tail = after.rstrip()
    if before.rstrip().endswith("?") and tail.endswith(".") and not tail.endswith(".."):
        after = after.rstrip()[:-1] + "?"
    return after


NEWLINE_COMMANDS = ("new line", "next line", "ny linje", "neue zeile", "à la ligne", "nouvelle ligne")
PARAGRAPH_COMMANDS = ("new paragraph", "next paragraph", "nyt afsnit", "neuer absatz", "nouveau paragraphe")
BULLET_COMMANDS = ("bullet point", "aufzählungspunkt")
SCRATCH_COMMANDS = ("scratch that", "delete that", "slet det", "streich das", "efface ça")
CORRECTION_CUES = (
    "no wait", "sorry", "i mean", "nej vent", "undskyld", "jeg mener", "nein warte",
    "entschuldigung", "ich meine", "non attends", "pardon", "je veux dire",
) + SCRATCH_COMMANDS


def _phrase_alternation(phrases):
    return "|".join(re.escape(p).replace(r"\ ", r"\s+") for p in sorted(phrases, key=len, reverse=True))


_AFTER_PAUSE = r"(?:^|(?<=[,.;:!?\n]))[ \t]*"
_NOT_A_NOUN = r"(?![ \t]+(?:of|af|von|for|til|für|de|du|des|der)\b)"


def _command_re(phrases):
    return re.compile(
        rf"{_AFTER_PAUSE}(?<!\w)(?:{_phrase_alternation(phrases)})(?!\w){_NOT_A_NOUN}[ \t,.;:]*",
        re.IGNORECASE,
    )


_PARAGRAPH_CMD = _command_re(PARAGRAPH_COMMANDS)
_NEWLINE_CMD = _command_re(NEWLINE_COMMANDS)
_BULLET_CMD = _command_re(BULLET_COMMANDS)
_SENTENCE_GAP = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"'”’»)]))[ \t]+|[ \t]*(?:\n[ \t]*)+")
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "st", "vs", "eg", "ie", "etc", "no", "hr", "fru", "frk", "nr",
    "ca", "bla", "evt", "kl", "fx", "jf", "dvs", "osv", "inkl", "ekskl", "tlf", "str", "zb", "bzw",
    "usw", "ggf", "m", "mme", "mlle", "env", "cf",
}
_MONTHS = {
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "januar", "februar", "märz", "mai", "juni", "juli", "oktober", "dezember",
    "marts", "maj", "januari", "janvier", "février", "mars", "avril", "juin", "juillet", "août",
    "septembre", "octobre", "novembre", "décembre",
}


def _starts_sentence(rest):
    if not rest:
        return False
    if rest[0].isupper() or rest[0].isdigit() or rest[0] in "\"'“”‘’„«»(":
        return True
    first = rest.split(maxsplit=1)[0]
    return any(ch.isupper() for ch in first[1:])


def _norm_word(word):
    return "".join(ch for ch in unicodedata.normalize("NFC", word).lower() if ch.isalnum())


def _norm_words(text):
    return [w for w in map(_norm_word, (text or "").split()) if w]


def _is_scratch(sentence):
    return " ".join(sentence.strip().rstrip(".!?").lower().split()) in SCRATCH_COMMANDS


def sentences(text, lang=None):
    out, start, sep = [], 0, ""
    for m in _SENTENCE_GAP.finditer(text):
        if "\n" not in m.group(0):
            sentence, rest = text[start:m.start()], text[m.end():]
            words = sentence.split()
            last = words[-1] if words else ""
            nxt = rest.split(maxsplit=1)[0] if rest.split() else ""
            date = re.fullmatch(r"\d+\.", last) and (lang == "de" or nxt[:1].islower() or _norm_word(nxt) in _MONTHS)
            ends = _starts_sentence(rest) and not date and _norm_word(last) not in _ABBREVIATIONS
            if not ends and not _is_scratch(sentence) and not _is_scratch(re.split(r"(?<=[.!?])\s", rest, maxsplit=1)[0]):
                continue
        out.append((sep, text[start:m.start()]))
        sep, start = m.group(0), m.end()
    out.append((sep, text[start:]))
    return out


_NOT_AN_ITEM = {
    "da": "en|et|to|tre|fire|fem|seks|syv|otte|ni|ti|elleve|tolv|nummer|for|og",
    "fr": "un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|numéro|par|électronique|pour|et",
}
_LIST_ITEM = {
    lang: re.compile(rf"^{word}[ \t,:]+(?!(?:\d|(?:{_NOT_AN_ITEM[lang]})(?!\w)))(?=\w)", re.IGNORECASE)
    for lang, word in (("da", "punkt"), ("fr", "puce"))
}


def _capitalize_lines(text):
    def cap(m):
        word = m.group(3)
        if any(ch.isupper() for ch in word[1:]):
            return m.group(0)
        return m.group(1) + (m.group(2) or "") + word[0].upper() + word[1:]
    return re.sub(r"(^|\n)(- )?(\w+)", cap, text)


def _more_breaks(own, dropped):
    return own if "\n" in own else max((own, dropped), key=lambda s: s.count("\n"))


def apply_spoken_commands(text, lang=None):
    item = _LIST_ITEM.get(lang)
    for command, replacement in ((_PARAGRAPH_CMD, "\n\n"), (_NEWLINE_CMD, "\n"), (_BULLET_CMD, "\n- ")):
        previous = None
        while previous != text:
            previous, text = text, command.sub(replacement, text)
    kept, dropped_sep = [], ""
    for sep, sentence in sentences(text, lang):
        if _is_scratch(sentence):
            if kept:
                dropped_sep = max((dropped_sep, kept.pop()[0], sep), key=lambda s: s.count("\n"))
            continue
        if item and item.match(sentence):
            sentence, sep = "- " + item.sub("", sentence), ("\n" if kept else "")
        kept.append((_more_breaks(sep, dropped_sep) if kept else "", sentence))
        dropped_sep = ""
    text = "".join(sep + s for sep, s in kept)
    return re.sub(r"\n\n(?=- )", "\n", text)


_CONTINUING = tuple(sorted({
    *NEWLINE_COMMANDS, *PARAGRAPH_COMMANDS, *BULLET_COMMANDS, *SCRATCH_COMMANDS,
    *CORRECTION_CUES, "punkt", "puce", "full stop", "question mark", "punktum", "komma",
    "spørgsmålstegn", "virgule",
}, key=len, reverse=True))
_CONTINUING_WITH_PAUSE = re.compile(
    r"^(?:no|wait|actually|period|comma|point|nej|vent|nein|warte|non|attends)[,.;:!?]",
    re.IGNORECASE,
)


def continues_previous(previous, text, lang=None):
    end = previous.rstrip() if previous else ""
    if end and (end[-1] not in ".!?" or end.endswith("...")):
        return True
    start = strip_leading_fillers(text, lang).lstrip(" \"'“„«(")
    if _CONTINUING_WITH_PAUSE.match(start):
        return True
    words = " ".join(words_of(start))
    return any(words == cue or words.startswith(cue + " ") for cue in _CONTINUING)


def remove_fillers(text, lang=None):
    return _inner_filler_re(lang).sub(" ", strip_leading_fillers(text, lang))


def tidy(text):
    text = re.sub(r"[ \t]+([,.])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    lines = [re.sub(r"^[,.;:]+[ \t]*", "", line.strip()) for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return _capitalize_lines(text)


def prepare_for_llm(text, lang=None, commands=True):
    if commands:
        text = apply_spoken_commands(text, lang)
    return tidy(remove_fillers(text, lang))


_DROPPABLE_BY_LANG = {
    "en": {"like", "basically", "actually", "literally", "ah", "eh", "oh"},
    "da": {"altså", "sådan", "ikk", "nå", "ah", "eh", "oh"},
    "de": {"also", "quasi", "sozusagen", "halt", "eigentlich", "naja", "ah", "eh", "oh"},
    "fr": {"ben", "bah", "genre", "quoi", "bon", "ah", "eh", "oh"},
}
_DROPPABLE = set().union(*_DROPPABLE_BY_LANG.values())
_DROPPABLE_PHRASES = set().union(*FILLER_PHRASES.values())


def droppable_for(lang):
    if lang in _DROPPABLE_BY_LANG:
        return _DROPPABLE_BY_LANG[lang]
    return {"ah", "eh", "oh"}


_NUMBER_WORDS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
    "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million",
    "nul", "en", "et", "to", "tre", "fire", "fem", "seks", "syv", "otte", "ni", "ti", "elleve", "tolv",
    "null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
    "zéro", "un", "une", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze",
}
_DISCOURSE_WORDS = {
    "so", "okay", "ok", "yeah", "well", "right", "ja", "jo", "nå", "nu", "altså", "bon",
    "voilà", "alors", "na", "naja", "gut",
}
_LINE_PHRASES = ("punkt", "puce") + NEWLINE_COMMANDS + PARAGRAPH_COMMANDS + BULLET_COMMANDS
_NEGATIONS = {
    "not", "no", "never", "dont", "doesnt", "didnt", "cant", "cannot", "wont", "isnt", "arent",
    "wasnt", "shouldnt", "couldnt", "wouldnt", "nothing", "nobody", "none", "neither", "hardly",
    "ikke", "aldrig", "nej", "intet", "ingen", "ingenting", "nicht", "kein", "keine", "keinen",
    "keiner", "nie", "niemals", "nein", "nichts", "niemand", "kaum", "pas", "ne", "jamais", "non",
    "rien", "personne", "aucun", "aucune",
}
_LEADING_DISCOURSE = _DISCOURSE_WORDS | {
    "ah", "oh", "eh", "hør", "also", "ben", "bah", "wait", "vent", "warte",
    "attends", "yes", "no", "nej", "nein", "non",
}


def _has_repeat(words):
    return any(
        words[i:i + k] == words[i + k:i + 2 * k]
        for k in (1, 2, 3, 4) for i in range(len(words) - 2 * k + 1)
    )


def is_clean_text(text, lang=None, meeting=False, _before_newline=False):
    s = (text or "").strip()
    if not s:
        return True
    if "\n" in s:
        lines = [line for line in s.split("\n") if line.strip()]
        if any(line.lstrip().startswith(("-", "•", "*")) for line in lines):
            return False
        return all(
            is_clean_text(line, lang, meeting, _before_newline=(i < len(lines) - 1))
            for i, line in enumerate(lines)
        )
    if s.lstrip().startswith(("-", "•", "*")):
        return False
    end_ok = (s[-1] in ".!?,") if _before_newline else (s[-1] in ".!?")
    if not (s[0].isupper() or _has_inner_capital(s)) or not end_ok:
        return False
    words = words_of(s)
    if _has_repeat(words) or has_disfluency(s, lang) or has_soft_filler(s, lang):
        return False
    if _contains_phrase(words, COMMAND_PHRASES) or _contains_phrase(words, CORRECTION_CUES):
        return False
    if (lang == "da" and "punkt" in words) or (lang == "fr" and "puce" in words):
        return False
    if words and words[0] in _LEADING_DISCOURSE and (meeting or re.match(r"^\w+,", s)):
        return False
    if len(words) > 12 and not any(p in s[:-1] for p in ",;:–-"):
        return False
    clauses = re.split(r"[,;:–-]\s*", s[:-1])
    if any(len(words_of(c)) > 20 for c in clauses):
        return False
    return True


def split_clean_sentences(text, lang=None, meeting=False):
    if is_clean_text(text, lang, meeting=meeting):
        return [("", text, True)]
    if any(line.lstrip().startswith(("-", "•", "*")) for line in text.split("\n")):
        return [("", text, False)]
    sents = sentences(text, lang)
    if len(sents) <= 1:
        return [("", text, False)]
    groups = []
    for sep, sent in sents:
        if not sent:
            continue
        if groups and ("\n" in sep or continues_previous(groups[-1][1], sent, lang)):
            prev_sep, prev_text = groups[-1]
            groups[-1] = (prev_sep, prev_text + sep + sent)
        else:
            groups.append((sep, sent))
    if len(groups) <= 1:
        return [("", text, False)]
    merged = []
    for sep, chunk in groups:
        clean = is_clean_text(chunk, lang, meeting=meeting)
        if merged and merged[-1][2] == clean:
            prev_sep, prev_chunk, _ = merged[-1]
            merged[-1] = (prev_sep, prev_chunk + sep + chunk, clean)
        else:
            merged.append((sep, chunk, clean))
    return merged


def _content_lines(text):
    return [line for line in text.split("\n") if line.strip()]


def _phrase_count(words, phrase):
    joined = f" {' '.join(words)} "
    return joined.count(f" {' '.join(_norm_words(phrase))} ")


_CUE_WORDS = {w for cue in CORRECTION_CUES for w in cue.split()}


def _taken_back(before, after_words, lang=None):
    taken = Counter()
    present = Counter(after_words)
    after_joined = f" {' '.join(after_words)} "
    parts = sentences(before, lang)
    for i, (_, sentence) in enumerate(parts):
        for cue in CORRECTION_CUES:
            if after_joined.count(f" {cue} ") >= f" {' '.join(_norm_words(sentence))} ".count(f" {cue} "):
                continue
            pattern = r"(?<!\w)" + r"[\s,]+".join(map(re.escape, cue.split())) + r"(?!\w)"
            for m in re.finditer(pattern, sentence, re.IGNORECASE):
                after_cue = _norm_words(re.split(r"[.;:!?]", sentence[m.end():], maxsplit=1)[0])
                if not after_cue and i + 1 < len(parts):
                    after_cue = _norm_words(re.split(r"[,.;:!?]", parts[i + 1][1], maxsplit=1)[0])
                extra_cues = []
                while after_cue and after_cue[0] in _CUE_WORDS:
                    extra_cues.append(after_cue.pop(0))
                if not after_cue:
                    continue
                head = _norm_words(sentence[:m.start()])
                if not head and i:
                    head = _norm_words(parts[i - 1][1])
                if all(not present[w] for w in head) and len(head) > len(after_cue) + 1:
                    continue
                gone = []
                for w in reversed(head):
                    if present[w]:
                        break
                    gone.append(w)
                window = head[-min(len(after_cue) + 2, 4):]
                gone += [w for w in window[:max(0, len(window) - len(gone))] if not present[w]]
                taken.update([w for w in gone if w not in _NEGATIONS] + cue.split() + extra_cues)
    return taken


def _levenshtein(s, t):
    if s == t:
        return 0
    if not s:
        return len(t)
    if not t:
        return len(s)
    prev = list(range(len(t) + 1))
    for i, cs in enumerate(s, 1):
        cur = [i]
        for j, ct in enumerate(t, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (cs != ct)))
        prev = cur
    return prev[-1]


def _phonetic_key(word):
    """Lightweight language-agnostic phonetic skeleton for spotting ASR mishearings."""
    w = unicodedata.normalize("NFKD", word or "").encode("ascii", "ignore").decode("ascii").lower()
    w = "".join(ch for ch in w if ch.isalpha())
    if not w:
        return ""
    for src, dst in (("ph", "f"), ("ck", "k"), ("gh", "f"), ("wh", "w"), ("kn", "n"), ("wr", "r")):
        w = w.replace(src, dst)
    table = str.maketrans({"c": "k", "q": "k", "x": "ks", "z": "s", "v": "f", "w": "f", "d": "t", "p": "b"})
    w = w.translate(table)
    # Collapse consecutive duplicates
    dedup = [w[0]]
    for ch in w[1:]:
        if ch != dedup[-1]:
            dedup.append(ch)
    # Keep first char + non-vowel consonants (keep vowels only if word is very short)
    head = dedup[0]
    cons = "".join(ch for ch in dedup[1:] if ch not in "aeiouy")
    return (head + cons) if len(cons) >= 2 else "".join(dedup)


def _is_phonetic_asr_fix(src_words, dst_words, vocab_norm=()):
    """True when an aligned 1-2 word replacement is a clear phonetic ASR mishearing fix
    (e.g. 'refront'->'refund', 'withpad'->'notepad', 'install'->'in store', 'stab'->'staff')
    and NOT a paraphrase, negation flip, or number change."""
    if not src_words or not dst_words or len(src_words) > 2 or len(dst_words) > 2:
        return False
    if any(w in _NEGATIONS or w in _NUMBER_WORDS or any(ch.isdigit() for ch in w) for w in src_words + dst_words):
        return False
    s = "".join(src_words)
    d = "".join(dst_words)
    max_len = max(len(s), len(d))
    min_len = min(len(s), len(d))
    if max_len < 3 or (min_len / float(max_len)) < 0.45:
        return False
    sim = 1.0 - (_levenshtein(s, d) / float(max_len))
    pk_s, pk_d = _phonetic_key(s), _phonetic_key(d)
    pk_max = max(len(pk_s), len(pk_d), 1)
    psim = 1.0 - (_levenshtein(pk_s, pk_d) / float(pk_max))
    dst_joined = " ".join(dst_words)
    in_vocab = (d in vocab_norm) or (dst_joined in vocab_norm)
    if in_vocab:
        return (sim >= 0.45 and psim >= 0.45) or psim >= 0.65
    return (sim >= 0.50 and psim >= 0.50) or psim >= 0.72


def _stutter_fragments(a, b_set):
    """Detect partial-word false starts and adjacent stem stutters in `a` that an LLM may
    cleanly drop without losing meaning (e.g. 'I w I would' -> 'w', 'sh should' -> 'sh',
    'formated format' -> one duplicate stem)."""
    stutters = Counter()
    n = len(a)
    for i, w in enumerate(a):
        if w in _NEGATIONS or w in _NUMBER_WORDS or any(ch.isdigit() for ch in w):
            continue
        # 1. Repeated-lead restart: "I w I would" / "we sh we should"
        if i > 0 and i + 2 < n and a[i - 1] == a[i + 1] and len(w) <= 4:
            nxt = a[i + 2]
            if len(nxt) > len(w) and nxt.startswith(w) and nxt in b_set:
                stutters[w] += 1
                continue
        # 2. Isolated single-consonant stutter followed shortly by a word with the same initial
        if len(w) == 1 and w not in _NON_STUTTER_SHORT and w not in "aeiouyæøåäöüéèà":
            if any(a[j].startswith(w) and len(a[j]) >= 2 for j in range(i + 1, min(n, i + 4))):
                stutters[w] += 1
                continue
        # 3. Adjacent non-word prefix stutter: "th thank", "sh should", "pr proper"
        if i + 1 < n and len(w) <= 4 and w not in _NON_STUTTER_SHORT:
            nxt = a[i + 1]
            if len(nxt) > len(w) and nxt.startswith(w) and nxt in b_set:
                stutters[w] += 1
                continue
        # 4. Adjacent stem stutter/echo: "formated format" -> "formatted" / "format formatted" -> "formatted"
        if i + 1 < n and len(w) >= 4 and len(a[i + 1]) >= 4:
            nxt = a[i + 1]
            prefix_len = 0
            for c1, c2 in zip(w, nxt):
                if c1 == c2:
                    prefix_len += 1
                else:
                    break
            if prefix_len >= 4 and w != nxt:
                stem = w[:prefix_len]
                if any(bw.startswith(stem) for bw in b_set):
                    if w not in b_set:
                        stutters[w] += 1
                    if nxt not in b_set:
                        stutters[nxt] += 1
    return stutters


def cleanup_is_faithful(before, after, lang=None, replacements=(), meeting=False, vocab=()):
    lines_added = len(_content_lines(after)) - len(_content_lines(before))
    if lines_added < 0:
        return False
    a, b = _norm_words(before), _norm_words(after)
    if not a or not b:
        return not a and not b
    removed, added = Counter(a) - Counter(b), Counter(b) - Counter(a)

    def credit(gone, new):
        if gone and new and all(removed[w] for w in gone) and all(added[w] for w in new):
            for w in gone:
                removed[w] -= 1
            for w in new:
                added[w] -= 1
            return True
        return False

    for heard, word in replacements:
        credit(_norm_words(heard), _norm_words(word))
    for x, y in zip(a, a[1:]):
        if added[x + y]:
            credit([x, y], [x + y])

    # Credit bounded, in-place phonetic ASR mishearing fixes (e.g. 'refront'->'refund', 'stab install'->'staff in store')
    vocab_norm = {" ".join(_norm_words(v)) for v in vocab if v} | {"".join(_norm_words(v)) for v in vocab if v}
    asr_budget = max(2, len(a) // 3)
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if asr_budget <= 0:
            break
        if tag != "replace":
            continue
        src_seg = a[i1:i2]
        dst_seg = b[j1:j2]
        si, dj = 0, 0
        while si < len(src_seg) and dj < len(dst_seg) and asr_budget > 0:
            matched_step = False
            # Try 1->1, 1->2, 2->1, 2->2 in order so adjacent fixes (e.g. 'stab install'->'staff in store') decompose cleanly
            for sl, dl in ((1, 1), (1, 2), (2, 1), (2, 2)):
                if si + sl <= len(src_seg) and dj + dl <= len(dst_seg):
                    s_part = src_seg[si:si + sl]
                    d_part = dst_seg[dj:dj + dl]
                    if _is_phonetic_asr_fix(s_part, d_part, vocab_norm=vocab_norm) and credit(s_part, d_part):
                        si += sl
                        dj += dl
                        asr_budget -= 1
                        matched_step = True
                        break
            if not matched_step:
                break

    removed, added = +removed, +added
    if any(w in _NEGATIONS for w in added):
        return False

    droppable = Counter(w for w in a if w in droppable_for(lang) or w in fillers_for(lang))
    lang_phrases = FILLER_PHRASES.get(lang, ()) if lang in FILLER_PHRASES else _DROPPABLE_PHRASES
    for phrase in lang_phrases:
        n = _phrase_count(a, phrase)
        for w in phrase.split():
            droppable[w] += n
    if meeting:
        sounds = fillers_for(lang)
        for _, sentence in sentences(before, lang):
            first = [w for w in _norm_words(sentence) if w not in sounds][:1]
            if first and first[0] in _DISCOURSE_WORDS:
                droppable[first[0]] += 1
    if lines_added:
        budget = lines_added
        for phrase in sorted(_LINE_PHRASES, key=len, reverse=True):
            n = min(_phrase_count(a, phrase) - _phrase_count(b, phrase), budget)
            if n <= 0:
                continue
            budget -= n
            for w in _norm_words(phrase):
                droppable[w] += n
    droppable.update(_taken_back(before, b, lang))
    droppable.update(_stutter_fragments(a, set(b)))
    # Never allow dropping a negation word unless explicitly taken back via self-correction
    if any(w in _NEGATIONS for w in +(removed - droppable)):
        return False
    content_removed = sum(n for w, n in (removed - droppable).items() if w not in b)
    return content_removed == 0 and sum(added.values()) <= max(1, len(a) // 10)


_INVENTED_ALONE = re.compile(
    r"^(?:(?:thanks|thank you)(?: (?:so|very) much)? for watching(?: (?:this|the) video)?"
    r"(?: and)?(?: i'll)?(?: see you (?:in the )?next (?:time|video))?"
    r"|(?:please )?(?:like and )?subscribe(?: to (?:my|our|the) channel)?"
    r"|tak fordi (?:du|i) (?:så|kiggede|lyttede) med"
    r"|tak for at (?:se|lytte) med"
    r"|(?:vielen )?dank (?:fürs|für das|für's|furs) zu(?:schauen|sehen|hören)(?: und bis zum nächsten mal)?"
    r"|merci d'avoir regardé(?: cette vidéo)?(?: à bientôt)?"
    r"|abonnez vous(?: à la chaîne)?)"
    r"(?: bye(?: bye)?| hej hej| tschüss| au revoir)?$"
)
_CREDIT_LIKE = re.compile(
    r"^(?:undertekst\w*|(?:danske )?tekst(?:er|et|ning)? (?:af|by|fra)|untertitel\w*|sous titr\w*"
    r"|(?:subtitles|captions|transcription|transcribed) (?:by|from))"
    r"|nordisk film|amara ?org|im auftrag des zdf"
)
_AMBIGUOUS_SIGNOFFS = {
    "thank you", "thanks", "thank you very much", "bye", "you", "tak", "tak skal du have",
    "danke", "danke schön", "tschüss", "merci", "au revoir",
}
AMBIGUOUS_NO_SPEECH = 0.4


def _norm_segment(text):
    text = unicodedata.normalize("NFC", text or "").lower().replace("-", " ").replace("’", "'")
    text = re.sub(r"[^\w\s']", " ", text)
    return " ".join(text.split())


def is_hallucination(text, no_speech_prob=0.0):
    norm = _norm_segment(text)
    if not norm:
        return True
    if _INVENTED_ALONE.match(norm):
        return True
    if no_speech_prob < AMBIGUOUS_NO_SPEECH or len(norm.split()) > 12:
        return False
    return bool(_CREDIT_LIKE.search(norm)) or norm in _AMBIGUOUS_SIGNOFFS
