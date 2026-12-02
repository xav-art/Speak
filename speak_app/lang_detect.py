"""
Fast (<0.2 ms) offline language detector for English, Danish, German, and French.
Used by Parakeet TDT v3, which transcribes 25 European languages natively
without emitting a language tag.
"""

import re
import unicodedata

# Unique / high-signal characters per language
_CHAR_WEIGHTS = {
    "da": {"æ": 4.0, "ø": 4.0, "å": 4.0},
    "de": {"ß": 5.0, "ä": 2.5, "ö": 2.5, "ü": 2.5},
    "fr": {
        "é": 2.2, "è": 2.5, "ê": 2.5, "à": 3.0, "ç": 4.0,
        "ù": 3.5, "î": 2.5, "ô": 2.2, "û": 2.5, "œ": 4.0, "ë": 1.8, "ï": 1.8,
    },
    "en": {},
}

# High-frequency distinctive function words per language (strictly non-overlapping where possible)
_STOPWORDS = {
    "en": {
        "the", "and", "that", "have", "with", "this", "from", "they", "would", "there",
        "their", "what", "about", "which", "when", "make", "could", "should", "into",
        "your", "please", "thanks", "thank", "yes", "hello", "okay", "need", "will",
        "are", "was", "were", "been", "not", "you", "for", "our", "can", "just",
        "think", "also", "going", "know", "want", "today", "tomorrow", "meeting",
        "bullet", "point", "line", "paragraph", "wait", "sorry", "scratch", "delete",
        "check", "send", "before", "after", "morning", "week", "don't", "can't", "i'm",
        "we're", "it's", "that's", "let's", "haven't", "won't", "isn't", "doesn't",
    },
    "da": {
        "og", "det", "den", "der", "jeg", "ikke", "til", "med", "han", "hun", "var",
        "kan", "skal", "vil", "har", "havde", "blev", "bliver", "som", "men", "også",
        "hvis", "når", "hvor", "hvad", "hvem", "hvordan", "noget", "nogen", "alle",
        "ingen", "meget", "mere", "lidt", "dig", "mig", "vores", "jeres", "deres",
        "denne", "dette", "disse", "være", "bare", "kun", "tak", "hej", "fint", "godt",
        "nej", "vent", "undskyld", "mødet", "klokken", "morgen", "fredag", "mandag",
        "tirsdag", "onsdag", "torsdag", "linje", "afsnit", "punkt", "altså", "øh",
        "tilbuddet", "hjælpen", "bruge", "sendt", "sende", "tjekke", "snakke", "gøre",
        "fra", "efter", "før", "på", "af", "om", "er", "et", "en", "vi", "du",
    },
    "de": {
        "und", "der", "die", "das", "ist", "nicht", "ein", "eine", "einen", "einem",
        "einer", "sie", "wir", "ihr", "mit", "von", "auf", "für", "aber", "auch",
        "wenn", "dann", "noch", "schon", "nur", "sehr", "mehr", "kann", "muss", "soll",
        "wird", "wurde", "haben", "hatte", "sind", "war", "bitte", "danke", "hallo",
        "guten", "nein", "warte", "glaube", "brauchen", "neue", "zeile", "absatz",
        "morgen", "heute", "montag", "dienstag", "mittwoch", "donnerstag", "freitag",
        "ich", "du", "es", "zu", "im", "am", "den", "dem", "des", "als", "bei", "nach",
        "wie", "was", "wer", "hier", "oder", "weil", "dass", "sehr", "gut", "können",
        "möchte", "sollen", "werden", "bitte", "vielen", "dank", "äh", "ähm",
    },
    "fr": {
        "les", "des", "une", "est", "pas", "que", "qui", "dans", "pour", "avec", "sur",
        "mais", "aussi", "tout", "tous", "très", "plus", "sont", "ont", "été", "fait",
        "être", "avoir", "cette", "ces", "son", "ses", "leur", "nous", "vous", "elle",
        "ils", "elles", "bonjour", "merci", "oui", "non", "attends", "pardon", "demain",
        "matin", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "ligne", "puce",
        "paragraphe", "pouvez", "voulez", "je", "tu", "il", "on", "ne", "le", "la",
        "un", "du", "au", "aux", "ce", "se", "me", "te", "en", "et", "ou", "où",
        "est-ce", "qu'il", "c'est", "j'ai", "d'accord", "s'il", "n'est", "l'équipe",
        "rappeler", "envoyer", "colis", "arrive", "euh", "alors", "donc", "bien",
    },
}

_APOSTROPHE_FR = re.compile(r"\b(?:l|d|j|c|n|s|m|t|qu)'[a-zà-ÿ]", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-zA-ZæøåÆØÅäöüßÄÖÜéèêëàâçùûôîœÉÈÊËÀÂÇÙÛÔÎŒ'-]+")


def detect_language(text, prior="en", allowed=("en", "da", "de", "fr")):
    """Return (lang_code, confidence) among allowed languages."""
    if not text or not text.strip():
        lang = prior if prior in allowed else allowed[0]
        return lang, 0.5

    norm = unicodedata.normalize("NFC", text).lower()
    scores = {lang: 0.0 for lang in allowed}

    # 1. Character diacritic signals
    for ch in norm:
        for lang in allowed:
            w = _CHAR_WEIGHTS.get(lang, {}).get(ch)
            if w:
                scores[lang] += w

    # 2. French elision signal (l', d', c', j', qu')
    if "fr" in scores:
        scores["fr"] += 2.5 * len(_APOSTROPHE_FR.findall(norm))

    # 3. Function word matches
    words = [w.strip("'-") for w in _WORD_RE.findall(norm)]
    words = [w for w in words if w]
    for w in words:
        hits = [lang for lang in allowed if w in _STOPWORDS.get(lang, ())]
        if len(hits) == 1:
            scores[hits[0]] += 2.0
        elif len(hits) > 1:
            for lang in hits:
                scores[lang] += 0.6

    # 4. German capitalized mid-sentence nouns hint (only when text has casing)
    if "de" in scores and len(words) >= 3:
        raw_words = _WORD_RE.findall(unicodedata.normalize("NFC", text))
        mid_caps = sum(1 for rw in raw_words[1:] if len(rw) >= 4 and rw[0].isupper() and rw[1:].islower())
        if mid_caps >= 2:
            scores["de"] += min(3.0, mid_caps * 0.7)

    # 5. Mild prior bonus for tie-breaking very short phrases (e.g. "OK", "Jira")
    if prior in scores:
        scores[prior] += 0.45

    best = max(scores, key=scores.get)
    total = sum(scores.values())
    if total <= 0.5:
        fallback = prior if prior in allowed else allowed[0]
        return fallback, 0.55

    sorted_vals = sorted(scores.values(), reverse=True)
    margin = sorted_vals[0] - (sorted_vals[1] if len(sorted_vals) > 1 else 0.0)
    conf = min(0.99, max(0.55, 0.55 + (margin / max(2.0, total)) * 0.44))
    return best, round(conf, 3)
