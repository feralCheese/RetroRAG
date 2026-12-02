"""Which language a document is in, and which documents are the same one in another language.

A library often has a manual in several languages (an accelerator card's 'First steps' in eight). Search would
hand the AI the Italian copy as readily as the English one, so each document gets a language - from its text's
common words, or from its name ('manual DE', 'Troubleshooting french') when it has no text - and search holds back
a hit from a document that the library also has in the language the owner reads (LibrarySettings.language).
A document only in German isn't held back: it may be the only place something is written down."""
from __future__ import annotations

import re
import threading
from collections import Counter
from pathlib import Path

LANGS = {"en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese",
         "nl": "Dutch", "pl": "Polish", "cs": "Czech", "sv": "Swedish", "da": "Danish", "no": "Norwegian",
         "fi": "Finnish", "hu": "Hungarian"}

# common words: enough of each language's to tell manuals apart, few shared between languages
_STOP = {
    "en": "the and of to is in that it for you with on as are this be by or from at your can if will not which "
          "an have has when then there these into must should would all any each only also how what does "
          "where why my",
    "de": "der die und das ist nicht ein eine zu den mit von sich des auf für im dem werden wird sie auch es "
          "oder bei wenn dann kann nur noch einer einen wie aus diese dieser über sind wurde ihre",
    "fr": "le la les et des est une un pour que dans pas sur qui vous avec sont ce cette au aux du par plus "
          "être ou mais si ne votre peut tous elle leur ces comme",
    "es": "el la los las y que es en un una para por con del se no su al lo como más pero sus este esta "
          "puede usted también hay está ser entre cuando muy",
    "it": "il di che la è per un una non sono della del le gli con si dei alla nel come anche questo questa "
          "può più delle ma sul degli nella essere",
    "pt": "o os de que é um uma para com não do da dos das em no na ao se por mais como você pode também "
          "esta este ser são está nas nos",
    "nl": "de het een en van is dat niet op te zijn met voor als bij door er aan ook wordt worden kan deze "
          "naar dan om uit maar nog wel",
    "pl": "i w nie na się z do to że jest jak co od po o za ale lub tak jest być może przez dla są jego "
          "jej ten ta też tylko już",
    "cs": "a v se na je že to s z do o k jako ale by pro jsou po co jeho není nebo tak když jen už také "
          "byl této tento může při",
    "sv": "och att det som en på är av för med till den har inte de om ett var jag men så kan eller ska "
          "från vid när",
    "da": "og at det i en på er af for med til den har ikke de om et som var men så kan eller skal fra "
          "ved når også",
    "no": "og at det i en på er av for med til den har ikke de om et som var men så kan eller skal fra "
          "ved når også ikkje",
    "fi": "ja on ei se että oli kun mutta niin tai kuin sen hän myös ovat voi jos tämä joka mitä kanssa",
    "hu": "a az és hogy nem is egy van meg de csak ez el mint már ha volt vagy még kell lesz ki",
}
_SETS = {k: set(v.split()) for k, v in _STOP.items()}
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)

# in a name: 'Firststeps english', 'manual_de', 'SALAMANDER manualDE', 'Troubleshooting french'
_NAME_WORDS = {"english": "en", "german": "de", "deutsch": "de", "french": "fr", "francais": "fr", "français": "fr",
               "spanish": "es", "espanol": "es", "español": "es", "italian": "it", "italiano": "it",
               "portuguese": "pt", "portugues": "pt", "português": "pt", "portueges": "pt", "dutch": "nl",
               "nederlands": "nl", "polish": "pl", "polski": "pl", "czech": "cs", "cesky": "cs", "česky": "cs",
               "swedish": "sv", "svenska": "sv", "danish": "da", "dansk": "da", "norwegian": "no", "norsk": "no",
               "finnish": "fi", "suomi": "fi", "hungarian": "hu", "magyar": "hu"}
_CODES = {"en": "en", "eng": "en", "uk": "en", "de": "de", "ger": "de", "fr": "fr", "es": "es", "it": "it", "pt": "pt",
          "nl": "nl", "pl": "pl", "cz": "cs", "cs": "cs", "se": "sv", "sv": "sv", "dk": "da", "da": "da",
          "no": "no", "fi": "fi", "hu": "hu"}
NO_LANGUAGE = {"Source", "Firmware & ROMs", "Disk & Tape Images"}


def name(code: str) -> str:
    return LANGS.get(code or "", code or "")


def code_for(s: str | None) -> str:
    """'de', 'DE', 'German', 'deutsch' -> 'de'; '' if it isn't a language."""
    t = (s or "").strip().lower()
    if not t:
        return ""
    if t in LANGS:
        return t
    if t in _CODES:
        return _CODES[t]
    if t in _NAME_WORDS:
        return _NAME_WORDS[t]
    return next((k for k, v in LANGS.items() if v.lower() == t), "")


def detect(text: str) -> tuple[str, float]:
    """(language code, share of the words that are its common words) - ('', 0) if it can't tell."""
    words = [w.lower() for w in _WORD.findall(text or "") if len(w) > 1]   # OCR noise is full of lone letters
    if len(words) < 20:
        return "", 0.0
    counts = Counter(words)
    score = {k: sum(counts[w] for w in s) for k, s in _SETS.items()}
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    (best, n1), (_, n2) = ranked[0], ranked[1]
    share = n1 / len(words)
    if n1 < 15 or share < 0.06 or n1 < n2 * 1.3:
        return "", share
    return best, round(share, 3)


def query_language(query: str) -> str:
    """The language of a search, if it clearly has one ('wie formatiere ich eine Diskette' -> 'de'); most searches
    are a few technical words, which don't."""
    words = [w.lower() for w in _WORD.findall(query or "") if len(w) > 1]
    if len(words) < 4:
        return ""
    score = {k: sum(w in s for w in words) for k, s in _SETS.items()}
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    (best, n1), (_, n2) = ranked[0], ranked[1]
    return best if n1 >= 2 and n1 >= 2 * max(1, n2) else ""


def from_name(*names: str) -> str:
    """A language a document's name gives: 'Firststeps czech' -> 'cs', 'SALAMANDER manualDE' -> 'de',
    'MANTICORE manual de' -> 'de', 'VampireV4manualEN' -> 'en'."""
    for nm in names:
        s = Path(nm or "").stem if re.search(r"\.\w{2,4}$", nm or "") else (nm or "")
        toks = re.split(r"[\s_\-.()\[\]]+", s.strip())
        toks = [t for t in toks if t]
        for t in toks:
            if t.lower() in _NAME_WORDS:
                return _NAME_WORDS[t.lower()]
        if toks:
            last = toks[-1]
            if len(toks) > 1 and last.lower() in _CODES and (last.isupper() or last.islower()):
                return _CODES[last.lower()]
            m = re.search(r"[a-z]([A-Z]{2})$", last)              # manualDE, manualEN
            if m and m.group(1).lower() in _CODES:
                return _CODES[m.group(1).lower()]
    return ""


def doc_language(lib, d) -> str:
    """A document's language: from its text if that's clear, else from its name; '?' if neither says."""
    if d.category in NO_LANGUAGE or d.kind in ("code", "binary"):
        return ""
    from .textutil import strip_markers
    try:
        text = strip_markers(lib.read_text(d))[:60000]
    except Exception:
        text = ""
    code, _ = detect(text)
    return code or from_name(d.title, Path(d.path).name) or "?"


def detect_missing(lib, log=print) -> int:
    """Give a language to documents that haven't been looked at (libraries from before languages)."""
    q = ",".join("?" * len(NO_LANGUAGE))
    docs = lib.documents(where=f"coalesce(lang,'')='' AND kind IN ('pdf','text','image') AND category NOT IN ({q})",
                         params=sorted(NO_LANGUAGE))
    for d in docs:
        lib.update_document(d.id, lang=doc_language(lib, d))
    if docs:
        found = Counter(lib.document(d.id).lang for d in docs)
        log(f"Noted the language of {len(docs)} document(s): " +
            ", ".join(f"{n} {name(k) if k != '?' else 'unknown'}" for k, n in found.most_common()))
    return len(docs)


# ---------------------------------------------------------------------- the same document in other languages
def base_title(title: str) -> str:
    """A title without its language: 'Firststeps english' and 'Firststeps german' -> 'firststeps',
    'SALAMANDER manual EN' and 'SALAMANDER manualDE' -> 'salamander manual'."""
    s = re.sub(r"(?<=[a-z])(?:EN|DE|FR|ES|IT|PL|CZ|PT|NL)$", "", (title or "").strip())
    toks = [t for t in re.split(r"[\s_\-.()\[\]]+", s) if t]
    if len(toks) > 1 and (toks[-1].lower() in _CODES):
        toks = toks[:-1]
    toks = [t for t in toks if t.lower() not in _NAME_WORDS]
    return " ".join(t.lower() for t in toks)


_cache: dict[str, tuple] = {}
_lock = threading.Lock()


def translations(lib) -> dict[int, dict[int, str]]:
    """doc_id -> {other doc_id: its language} for each document the library has in more than one language: linked
    as translations, or of the same system with the same title apart from the language."""
    key = (lib.get_meta("index_version", "0"), lib.get_meta("data_version", "0"))
    with _lock:
        hit = _cache.get(str(lib.db_path))
        if hit and hit[0] == key:
            return hit[1]
    c = lib.conn()
    langs = {r[0]: r[1] or "" for r in c.execute("SELECT id, lang FROM documents")}
    out: dict[int, dict[int, str]] = {}

    def pair(a, b):
        if a != b:
            out.setdefault(a, {})[b] = langs.get(b, "")
            out.setdefault(b, {})[a] = langs.get(a, "")
    groups: dict[tuple, list[int]] = {}
    for r in c.execute("SELECT id, system_id, title, lang FROM documents WHERE coalesce(lang,'') NOT IN ('', '?')"):
        b = base_title(r["title"])
        if b:
            groups.setdefault((r["system_id"], b), []).append(r["id"])
    for ids in groups.values():
        if len({langs[i] for i in ids}) > 1:
            for a in ids:
                for b in ids:
                    if langs[a] != langs[b]:
                        pair(a, b)
    for r in c.execute("SELECT src_doc_id, dst_doc_id FROM relations WHERE kind='translation_of'"):
        pair(r[0], r[1])
    with _lock:
        _cache[str(lib.db_path)] = (key, out)
    return out


def held_back(lib, doc_id: int, lang: str, prefer: str) -> bool:
    """Is this a copy in another language of a document the library also has in the preferred one?"""
    if not prefer or lang in ("", "?", prefer):
        return False
    return prefer in translations(lib).get(doc_id, {}).values()
