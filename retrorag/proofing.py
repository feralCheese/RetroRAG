"""Clearing flagged OCR words in bulk: accepting words read clearly elsewhere, deleting marks read as words.

A flagged word that the OCR read clearly (90%+) at least three times elsewhere in the same book is very likely right
as read - unless the book also has a look-alike spelling of it (CHRS beside CHR$, move.1 beside move.l): then the OCR
may be mixing the two up, and it's left for the user. So is a word with one digit among letters or one letter among
digits ('movem.1' for movem.l, 'C0PY'), and a word of fewer than three letters or digits: dots, dashes, asterisks and
specks are too often read as "we", "on", "as".

Tried on five OCR'd books: about 98% of the words these rules pick are right as read.

Marks on the page that OCR read as words (dotted rules, stars, bullets) are found from their boxes - see stray_marks.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .textutil import MARKER_RE, split_pages

PUNCT = ".,;:!?()[]{}\"'`"
CLEAR = 90          # confidence that counts as read clearly
MIN_CLEAR = 3       # times read clearly elsewhere in the book
MIN_CHARS = 3       # letters / digits a word needs
SPOTS = 3           # places on the scan kept per word, to show

# characters OCR confuses: each maps to what it can be mistaken for
LOOKALIKE = {"l": "1I|", "1": "lI|", "I": "1l|", "|": "lI1", "O": "0QD", "0": "OoD", "o": "0", "Q": "O", "D": "O0",
             "S": "$5", "$": "S", "5": "S", "B": "8", "8": "B", "Z": "2", "2": "Z", "G": "6", "6": "G", "g": "9",
             "9": "g", "e": "c", "c": "e", "u": "v", "v": "u", "rn": "m", "m": "rn", "cl": "d", "d": "cl", "h": "b",
             "b": "h"}


def core(word: str) -> str:
    """The word without the punctuation around it: '(printf' -> 'printf', 'works.' -> 'works'."""
    return word.strip(PUNCT)


def odd_one_out(word: str) -> bool:
    """One digit among letters, or one letter among digits, that OCR could have got from the other kind: 'movem.1'
    (movem.l), 'C0PY', '1O24' - a misread even when the book never shows the right spelling."""
    digits = [ch for ch in word if ch.isdigit()]
    letters = [ch for ch in word if ch.isalpha()]
    for few, many, other in ((digits, letters, str.isalpha), (letters, digits, str.isdigit)):
        if len(few) == 1 and len(many) >= 2 and any(other(s) for s in LOOKALIKE.get(few[0], "")):
            return True
    return False


def lookalikes(word: str) -> set[str]:
    """Spellings one OCR confusion away: 'move.1' -> {'move.l', 'move.I', ...}."""
    out = set()
    for i in range(len(word)):
        for k, subs in LOOKALIKE.items():
            if word.startswith(k, i):
                out.update(word[:i] + s + word[i + len(k):] for s in subs)
    out.discard(word)
    return out


@dataclass
class Candidate:
    word: str                    # as read (without the punctuation around it, for words to accept)
    flagged: int = 0             # times flagged in the text now
    lowest: int = 100            # lowest confidence among those
    clear: int = 0               # times read clearly elsewhere
    pages: list[int] = field(default_factory=list)              # pages where it's flagged
    spots: list[tuple[int, list[float]]] = field(default_factory=list)   # (page, word box) on the scan
    why: str = ""                # for marks to delete: why it isn't text
    spans: list[tuple[int, int]] = field(default_factory=list)  # for marks to delete: where the markers are
    fix: str = ""                # for numbers read with a letter: what it should say
    edits: list[tuple[int, int, str]] = field(default_factory=list)   # ... and the changes that make it so


def confirmable(text: str, ocr: dict | None, threshold: int = 70) -> list[Candidate]:
    """Flagged words in `text` that the rules above say are right as read, most frequent first.
    `ocr` is the document's OCR record (word boxes and confidences); without one, the text's own unflagged words
    count as read clearly."""
    pages = (ocr or {}).get("pages") or {}
    plain = MARKER_RE.sub(" ", text).split()
    seen = {core(t) for t in plain} | {core(m.group(1)) for m in MARKER_RE.finditer(text)}
    clear: Counter = Counter()
    spots: dict[str, list] = {}
    for n, pj in sorted(pages.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
        for line in pj.get("lines", []):
            for w in line.get("words", []):
                k = core(w.get("t", ""))
                seen.add(k)
                if w.get("c", 0) >= CLEAR:
                    clear[k] += 1
                elif w.get("c", 100) < threshold and len(spots.setdefault(k, [])) < SPOTS \
                        and all(p != int(n) for p, _ in spots[k]):
                    spots[k].append((int(n), w["b"]))
    if not pages:
        clear = Counter(core(t) for t in plain)
    found: dict[str, Candidate] = {}
    for n, body in split_pages(text):
        for m in MARKER_RE.finditer(body):
            k = core(m.group(1))
            c = found.get(k)
            if c is None:
                if sum(ch.isalnum() for ch in k) < MIN_CHARS or clear[k] < MIN_CLEAR or odd_one_out(k) \
                        or lookalikes(k) & seen:
                    found[k] = c = Candidate(k, clear=-1)          # remembered as not confirmable
                else:
                    found[k] = c = Candidate(k, clear=clear[k], spots=spots.get(k, []))
            if c.clear < 0:
                continue
            c.flagged += 1
            c.lowest = min(c.lowest, int(m.group(2)))
            if n is not None and (not c.pages or c.pages[-1] != n):
                c.pages.append(n)
    return sorted((c for c in found.values() if c.clear >= 0), key=lambda c: (-c.flagged, c.word.lower()))


# ---------------------------------------------------------------------- marks on the page read as words
# Dotted and dashed rules, rows of stars, bullets and quote marks often come back from OCR as "eee", "cece", "IKK",
# "OOo". Their boxes give them away: far flatter or shorter than the letters of the page (lowercase words without
# ascenders are ~0.75 of the page's text height, and fewer than 1 in 200 of those read clearly is under 0.58).
FLAT = 0.4       # box under this x the page's text height: a dot, a dash, a rule - whatever it was read as
SHORT = 0.6      # under this, with letters never read clearly anywhere in the book: stars, bullets, quote marks


def mark_reason(word: dict, ref_h: float, page_h: int, threshold: int, clear: Counter) -> str:
    """Why this flagged OCR word (from the OCR record) is a mark on the page rather than text, or ''."""
    from .ocr import is_graphic_word
    t = word.get("t", "")
    k = core(t)
    alnum = sum(ch.isalnum() for ch in k)
    # leader dots can end in a page number; one letter stuck to a sign ('N=', 'M+') is often a real letter
    if not alnum or "..." in t or (alnum == 1 and len(t) > 1):
        return ""
    if is_graphic_word(word, ref_h, page_h, threshold):
        return "too big: part of a drawing"
    if not ref_h:
        return ""
    h = (word["b"][3] - word["b"][1]) / ref_h
    if h < FLAT:
        return "too flat for letters"
    if h < SHORT and any(ch.isalpha() for ch in k) and not clear[k]:
        return "too short for letters"
    return ""


def stray_marks(text: str, ocr: dict | None, threshold: int = 70) -> list[Candidate]:
    """Flagged 'words' in `text` that are marks on the scan (see mark_reason), grouped by how they were read, most
    frequent first. Each carries the spans of its markers in `text`. A flagged word the user has changed since OCR is
    left alone."""
    from .align import align, page_tokens
    from .ocr import reference_height
    from .textutil import PAGE_RE
    pages = (ocr or {}).get("pages") or {}
    if not pages:
        return []
    clear = Counter(core(w.get("t", "")) for pj in pages.values() for line in pj.get("lines", [])
                    for w in line.get("words", []) if w.get("c", 0) >= CLEAR)
    found: dict[str, Candidate] = {}
    ms = list(PAGE_RE.finditer(text))
    for i, m in enumerate(ms):
        n = int(m.group(1))
        pj = pages.get(str(n))
        lo, hi = m.start(), (ms[i + 1].start() if i + 1 < len(ms) else len(text))
        if not pj or not pj.get("lines") or "{?" not in text[lo:hi]:
            continue
        ref_h = reference_height([w for line in pj["lines"] for w in line["words"]], threshold)
        for tok in align(page_tokens(text, lo, hi), pj):
            if not tok.marker or tok.ref is None:
                continue
            w = pj["lines"][tok.ref[0]]["words"][tok.ref[1]]
            if tok.text != w.get("t"):
                continue
            why = mark_reason(w, ref_h, pj.get("height", 0), threshold, clear)
            if not why:
                continue
            c = found.setdefault(tok.text, Candidate(tok.text))
            if why not in c.why:
                c.why = f"{c.why}; {why}" if c.why else why
            c.flagged += 1
            c.lowest = min(c.lowest, int(round(w.get("c", 0))))
            if not c.pages or c.pages[-1] != n:
                c.pages.append(n)
                if len(c.spots) < SPOTS:
                    c.spots.append((n, w["b"]))
            c.spans.append((tok.start, tok.end))
    return sorted(found.values(), key=lambda c: (-c.flagged, c.word.lower()))


def deletion_edits(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """Edits (start, end, replacement), last first, that delete the markers at `spans` - each with a space beside
    it - and drop lines left with nothing on them."""
    lines: dict[int, list] = {}
    for a, b in spans:
        lines.setdefault(text.rfind("\n", 0, a) + 1, []).append((a, b))
    edits = []
    for ls, sp in lines.items():
        le = text.find("\n", ls)
        le = len(text) if le < 0 else le
        line = text[ls:le]
        for a, b in sorted(sp, reverse=True):
            a, b = a - ls, b - ls
            if b < len(line) and line[b] == " ":
                b += 1
            elif a > 0 and line[a - 1] == " ":
                a -= 1
            line = line[:a] + line[b:]
        edits.append((ls, le, line) if line.strip() else (ls, min(len(text), le + 1), ""))
    return sorted(edits, reverse=True)


# ---------------------------------------------------------------------- numbers read with a letter in them
# An address or a number is what matters most in a retro manual, and OCR misreads its digits as look-alike letters:
# '$D4l8' for $D418, '$DO20' for $D020, '53O80' for 53080, 'SD020' for $D020. Inside a number such a letter can only
# be a misread. Part names (Z80, 74LS00, 6502A) keep their letters: a decimal number is only fixed inside, never at
# its ends, and one with letters that aren't look-alikes is left alone.
# Some books print zero with a slash through it (Ø: Acorn's, and many German ones), which the English model has
# never seen: it comes out as G, ¢, O - or 6, 8, 9, which no rule can tell from real digits. In such a book a G or ¢
# in a number is a 0, not a 6 (see zeros_slashed).
_AS_DIGIT = {"l": "1", "I": "1", "|": "1", "i": "1", "O": "0", "o": "0", "Q": "0", "S": "5", "s": "5", "G": "6",
             "Z": "2", "z": "2", "g": "9", "B": "8", "Ø": "0", "ø": "0"}
_AS_DIGIT_SLASHED = dict(_AS_DIGIT, G="0", **{"¢": "0"})
_HEX_PREFIX = re.compile(r"^(\$|&|0x)([0-9A-Za-z|Øø¢]{2,8})$")
_DOLLAR_AS_S = re.compile(r"^S([0-9A-FOlI]{4})$")
_DECIMAL = re.compile(r"^\d[\dlIOoSZGØø¢]{1,6}\d$")         # not |: 2|16 is C
_DECIMAL_SLASHED = re.compile(r"^\d[\dlIOoSZGØø¢]{1,6}[\dGØø¢]$")   # 256Ø read as 256G
_SEP = r"\s{},;:()=+*/<>\[\]-"                     # BASIC and assembler: POKE 53280,0  PEEK(53280)  $D400-$D41C
_PART = re.compile(rf"[^{_SEP}]+")
_TOKEN = re.compile(rf"\{{\?(?P<m>.+?)\|(?P<c>\d+)\?\}}|(?P<p>[^{_SEP}]+)")
_EDGE = ".,;:!?()[]\"'`"


def number_fix(word: str, zero_slashed: bool = False) -> str | None:
    """What a number OCR read with a letter in it should say, or None if it isn't one: '$D4l8' -> '$D418',
    '53O80' -> '53080', 'SD020' -> '$D020', '&FFEl' -> '&FFE1'; 'Z80', '$FFD2', '74LS00', 'SAVE' -> None.
    zero_slashed: the book prints zero as Ø, so '&COG' -> '&C00' (else G is a 6)."""
    digit = _AS_DIGIT_SLASHED if zero_slashed else _AS_DIGIT
    m = _HEX_PREFIX.match(word)
    if m:
        pre, body = m.groups()
        fixed = "".join(ch if ch in "0123456789abcdefABCDEF" else digit.get(ch, "?") for ch in body)
        if "?" in fixed or fixed == body:
            return None
        if body.isalpha() and len(body) > 4:          # '$Sales' - a word, not a number
            return None
        if not any(ch.isdigit() for ch in body) and any(ch.islower() and ch not in "lø" for ch in body):
            return None                               # '&base', '&fi' (C), '$CasS' - words; '$Dl', '$EO' are numbers
        if body[-1] == "s" and all(ch in "0123456789abcdefABCDEF" for ch in body[:-1]):
            return None                               # '$80s' - a plural
        if pre == "$" and body[0] == "S" and len(body) >= 5:
            return None                               # '$SFFC3': '$5FFC3', or '$FFC3' with the $ read twice?
        return pre + fixed
    m = _DOLLAR_AS_S.match(word)
    if m and sum(ch.isdigit() for ch in m.group(1)) >= 2:
        return "$" + "".join(_AS_DIGIT.get(ch, ch) if ch in "OlI" else ch for ch in m.group(1))
    if (_DECIMAL_SLASHED if zero_slashed else _DECIMAL).match(word):
        fixed = "".join(digit.get(ch, ch) for ch in word)
        if fixed != word and fixed.isdigit() and sum(ch.isdigit() for ch in word) >= 3 \
                and sum(not ch.isdigit() for ch in word) <= 2:
            return fixed
    return None


def _fix_in(s: str, zero_slashed: bool = False):
    """(the first number in `s` read with a letter, its fix, `s` with every such number fixed), or None."""
    first, out, pos = None, [], 0
    for p in _PART.finditer(s):
        word = p.group().strip(_EDGE)
        fix = number_fix(word, zero_slashed) if word else None
        if not fix:
            continue
        a = p.start() + p.group().index(word)
        out.append(s[pos:a] + fix)
        pos = a + len(word)
        first = first or (word, fix)
    return (first[0], first[1], "".join(out) + s[pos:]) if first else None


def zeros_slashed(text: str, ocr: dict | None) -> bool:
    """Does this book print zero with a slash (Ø)? What the user said (the OCR record's "zero_slashed"); else the
    corrections already made in it (G -> 0 in a number, or G -> 6); else whether OCR read G (or Ø) inside its hex
    numbers - which in an ordinary book it hardly ever does - more than now and then."""
    if ocr and "zero_slashed" in ocr:
        return bool(ocr["zero_slashed"])
    pages = (ocr or {}).get("pages") or {}
    g0 = g6 = 0
    tok = re.compile(r"\{\?.+?\|\d+\?\}|\S+")
    for n, body in split_pages(text):                 # corrections: the OCR record's words against the text now
        pj = pages.get(str(n)) if n is not None else None
        if not pj:
            continue
        jl = [ln["words"] for ln in pj.get("lines", []) if ln.get("words")]
        tl = [ln for ln in body.splitlines() if ln.strip()]
        if len(jl) != len(tl):
            continue
        for ws, line in zip(jl, tl):
            now = tok.findall(line)
            if len(now) != len(ws):
                continue
            for w, t in zip(ws, now):
                read, t = w.get("t", "").strip(_EDGE), t.strip(_EDGE)
                if MARKER_RE.fullmatch(t) or read == t or len(read) != len(t) or not re.search(r"\d", t):
                    continue
                g0 += sum(a == "G" and b == "0" for a, b in zip(read, t))
                g6 += sum(a == "G" and b == "6" for a, b in zip(read, t))
    if g0 != g6:
        return g0 > g6
    words = [w.get("t", "") for pj in pages.values() for ln in pj.get("lines", []) for w in ln.get("words", [])] \
        if pages else MARKER_RE.sub(lambda m: m.group(1), text).split()
    hexes = [w.strip(_EDGE) for w in words if re.match(r"^[$&][0-9A-Za-z|Øø¢]{2,8}[.,;:)]*$", w)]
    g = sum(h[1:].count("G") + h.count("Ø") + h.count("ø") for h in hexes)
    zeros = sum(h[1:].count("0") for h in hexes)
    return g >= 2 and g >= 0.1 * zeros


def misread_numbers(text: str, ocr: dict | None, threshold: int = 70,
                    zero_slashed: bool | None = None) -> list[Candidate]:
    """Numbers and addresses in `text` with a letter OCR read for a digit (see number_fix), flagged or not, grouped
    by how they were read, most frequent first. Each carries the edits that fix it. Pages with no OCR record (a PDF's
    own text) only have their flagged words looked at. zero_slashed: None works it out (zeros_slashed)."""
    from .textutil import PAGE_RE
    if zero_slashed is None:
        zero_slashed = zeros_slashed(text, ocr)
    pages = (ocr or {}).get("pages") or {}
    found: dict[str, Candidate] = {}
    ms = list(PAGE_RE.finditer(text))
    segs = [(None, 0, ms[0].start() if ms else len(text))] + \
           [(int(m.group(1)), m.end(), ms[i + 1].start() if i + 1 < len(ms) else len(text)) for i, m in enumerate(ms)]
    for n, lo, hi in segs:
        scanned = n is not None and str(n) in pages
        for m in _TOKEN.finditer(text, lo, hi):
            if m.group("m") is None and not scanned:
                continue
            got = _fix_in(m.group("m") if m.group("m") is not None else m.group("p"), zero_slashed)
            if not got:
                continue
            word, fix, new = got                      # a flagged word's marker goes: the doubt was the number
            c = found.setdefault(word, Candidate(word, fix=fix))
            c.flagged += 1
            if m.group("c") is not None:
                c.lowest = min(c.lowest, int(m.group("c")))
            if n is not None and (not c.pages or c.pages[-1] != n):
                c.pages.append(n)
            c.edits.append((m.start(), m.end(), new))
    for c in found.values():                          # where each is on the scan
        for pn, pj in sorted(pages.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
            if len(c.spots) >= SPOTS:
                break
            if int(pn) not in c.pages:
                continue
            for line in pj.get("lines", []):
                w = next((w for w in line.get("words", []) if c.word in
                          [p.group().strip(_EDGE) for p in _PART.finditer(w.get("t", ""))]), None)
                if w:
                    c.spots.append((int(pn), w["b"]))
                    break
    return sorted(found.values(), key=lambda c: (-c.flagged, c.word.lower()))


# ---------------------------------------------------------------------- spellings read with look-alike letters
# A name a book uses again and again - a QL drive like flp1_, a keyword like COPY_O, an Amiga call like DoIO - comes
# back from OCR spelt several ways: flpl_, fip1_, flp1__ (a wide underscore read as two), DolO. The right one is the
# spelling the system's documents with real text use (digital PDFs, text files, source code), or for an ordinary
# word, the one the book mostly has. A book's own majority isn't enough on its own: OCR can misread a name the same
# way every time (move.1 for move.l).
_LOOK = str.maketrans({"l": "1", "I": "1", "|": "1", "i": "1", "!": "1", "O": "0", "o": "0", "Q": "0"})
_WSEP = r"\s{},;:()=+*<>\[\]-"                  # '/' and '.' stay inside a word: I/O, move.l, he11o.c
_WPART = re.compile(rf"[^{_WSEP}]+")
_WTOKEN = re.compile(rf"\{{\?(?P<m>.+?)\|(?P<c>\d+)\?\}}|(?P<p>[^{_WSEP}]+)")
_SEG = re.compile(r"[A-Za-z0-9|!]+_*")
MIN_EXACT = 2                                   # times the right spelling must be in the system's exact text


def lookalike_key(s: str) -> str:
    """Spellings that differ only by look-alike letters share a key: flp1_, flpl_, fip1_, flp1__ -> f1p1_."""
    return re.sub(r"_+", "_", s.replace("rn", "m")).translate(_LOOK)


def _units(word: str) -> list[tuple[int, int, str]]:
    """(start, end, unit): the word itself and, when it joins names with underscores, each name:
    'flp2_fred' -> flp2_fred, flp2_, fred."""
    out = [(0, len(word), word)]
    if "_" in word.strip("_"):
        out += [(m.start(), m.end(), m.group(0)) for m in _SEG.finditer(word)]
    return out


def _words(s: str):
    """(start, end, word) for each word in `s`, the punctuation around it left out."""
    for m in _WPART.finditer(s):
        w = m.group().strip(_EDGE)
        if len(w) >= 3:
            a = m.start() + m.group().index(w)
            yield a, a + len(w), w


def count_spellings(texts) -> Counter:
    """How often each word and name is spelt each way in `texts` (exact text: digital documents, source code)."""
    out: Counter = Counter()
    for t in texts:
        for _, _, w in _words(t):
            for _, _, u in _units(w):
                if len(u.strip("_")) >= 3:
                    out[u] += 1
    return out


def spelling_fixes(text: str, exact: Counter, known: Counter) -> dict[str, tuple[str, str]]:
    """{spelling: (fix, why)} for the spellings in `text` that are look-alike misreads of a better-attested one.
    `exact`: count_spellings of the system's documents with exact text; `known`: lowercase words of the library's
    exact prose, so a real word ('ill', 'Walt') isn't 'fixed' into another ('111', 'Wait')."""
    n_text: Counter = Counter()
    for _, _, w in _words(MARKER_RE.sub(lambda m: f" {m.group(1)} ", text)):
        for _, _, u in _units(w):
            if len(u.strip("_")) >= 3:
                n_text[u] += 1
    classes: dict[str, set] = {}
    for u in n_text:
        classes.setdefault(lookalike_key(u), set()).add(u)
    for u, n in exact.items():                  # the right spelling may only be in the exact documents (COPY_O)
        if n >= MIN_EXACT:
            k = lookalike_key(u)
            if k in classes:
                classes[k].add(u)

    def backed(s):
        return exact[s] >= MIN_EXACT or (s.isalpha() and known[s.lower()] >= 2 and n_text[s] >= 3)

    out: dict[str, tuple[str, str]] = {}
    for spellings in classes.values():
        if len(spellings) < 2:
            continue
        score = {s: 3 * exact[s] + n_text[s] for s in spellings}
        t = max(spellings, key=lambda s: (backed(s), score[s], exact[s], s))
        if not backed(t):
            continue                            # nothing outside this book says it's right
        for s in [s for s in spellings if s != t and not n_text[s]]:
            spellings.discard(s)                # exact spellings this book doesn't have: nothing to fix
        for s in spellings:
            if s == t or s.lower() == t.lower() or exact[s] * 10 > exact[t] or score[t] < 3 * score[s]:
                continue
            if (s.isalpha() and known[s.lower()] >= 2) or s.isdigit() or number_fix(s):
                continue                        # a real word, a number ('111' isn't 'III'); Fix numbers does $D4l8
            why = (f"{t} {n_text[t]} time{'s' if n_text[t] != 1 else ''} in this book" if n_text[t] else "") + \
                  (", " if n_text[t] and exact[t] else "") + \
                  (f"{exact[t]} in the system's documents with exact text" if exact[t] else "")
            out[s] = (t, why)
    return out


def _fixed_word(word: str, fixes: dict[str, str]) -> str | None:
    """`word` with its look-alike spellings fixed (the whole word, else each name in it), or None if none is."""
    if word in fixes:
        return fixes[word]
    parts, pos, changed = [], 0, False
    for a, b, u in _units(word)[1:]:
        if u in fixes:
            parts.append(word[pos:a] + fixes[u])
            pos, changed = b, True
    return "".join(parts) + word[pos:] if changed else None


def spelling_edits(text: str, ocr: dict | None, fixes: dict[str, str]) -> list[tuple[int, int, str]]:
    """The edits (last first) that make `fixes` ({spelling: fix}) in `text`: flagged words anywhere (their marker
    goes), and words read confidently on OCR'd pages - a misread you accepted earlier is found again. A PDF's own
    text on other pages is left alone."""
    from .textutil import PAGE_RE
    pages = (ocr or {}).get("pages") or {}
    ms = list(PAGE_RE.finditer(text))
    segs = [(None, 0, ms[0].start() if ms else len(text))] + \
           [(int(m.group(1)), m.end(), ms[i + 1].start() if i + 1 < len(ms) else len(text)) for i, m in enumerate(ms)]
    edits = []
    for n, lo, hi in segs:
        scanned = n is not None and str(n) in pages
        for m in _WTOKEN.finditer(text, lo, hi):
            if m.group("m") is not None:
                inner = m.group("m")
                out, pos, changed = [], 0, False
                for a, b, w in _words(inner):
                    f = _fixed_word(w, fixes)
                    if f is not None:
                        out.append(inner[pos:a] + f)
                        pos, changed = b, True
                if changed:
                    edits.append((m.start(), m.end(), "".join(out) + inner[pos:]))
            elif scanned:
                for a, b, w in _words(m.group("p")):
                    f = _fixed_word(w, fixes)
                    if f is not None:
                        edits.append((m.start() + a, m.start() + b, f))
    return sorted(edits, reverse=True)


def misread_spellings(text: str, ocr: dict | None, exact: Counter, known: Counter,
                      threshold: int = 70) -> list[Candidate]:
    """The look-alike misreads in `text` (see spelling_fixes) that spelling_edits would fix, one per spelling, most
    frequent first, each with its fix, why, where it's flagged and where it is on the scan."""
    fixes = spelling_fixes(text, exact, known)
    if not fixes:
        return []
    from .textutil import PAGE_RE
    pages = (ocr or {}).get("pages") or {}
    found: dict[str, Candidate] = {}
    ms = list(PAGE_RE.finditer(text))
    segs = [(None, 0, ms[0].start() if ms else len(text))] + \
           [(int(m.group(1)), m.end(), ms[i + 1].start() if i + 1 < len(ms) else len(text)) for i, m in enumerate(ms)]
    for n, lo, hi in segs:
        scanned = n is not None and str(n) in pages
        for m in _WTOKEN.finditer(text, lo, hi):
            flagged = m.group("m") is not None
            if not flagged and not scanned:
                continue
            for _, _, w in _words(m.group("m") if flagged else m.group("p")):
                hits = [w] if w in fixes else [u for _, _, u in _units(w)[1:] if u in fixes]
                for s in hits:
                    c = found.setdefault(s, Candidate(s, fix=fixes[s][0], why=fixes[s][1]))
                    c.flagged += 1
                    if flagged:
                        c.lowest = min(c.lowest, int(m.group("c")))
                    if n is not None and (not c.pages or c.pages[-1] != n):
                        c.pages.append(n)
    for c in found.values():                          # where each is on the scan
        for pn, pj in sorted(pages.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
            if len(c.spots) >= SPOTS:
                break
            if int(pn) not in c.pages:
                continue
            for line in pj.get("lines", []):
                w = next((w for w in line.get("words", []) if any(
                    c.word == x or c.word in [u for _, _, u in _units(x)[1:]] for _, _, x in _words(w.get("t", "")))),
                    None)
                if w:
                    c.spots.append((int(pn), w["b"]))
                    break
    return sorted(found.values(), key=lambda c: (-c.flagged, c.word.lower()))


_SPELL_CACHE: dict = {}


def spelling_evidence(lib, d) -> tuple[Counter, Counter]:
    """(exact spellings of the document's system - with its family, variants and, for a peripheral, its hosts -,
    lowercase words of the library's exact prose). Exact text is what didn't come from OCR: digital PDFs, text and
    source files. Kept until the index changes."""
    ver = (str(lib.root), lib.get_meta("index_version", "0"))
    scope = set(lib.system_scope(d.system_id)) if d.system_id else set()
    for r in lib.conn().execute("SELECT host_id FROM system_hosts WHERE system_id=?", (d.system_id,)).fetchall():
        scope |= set(lib.system_scope(r[0]))
    key = (ver, tuple(sorted(scope)))
    if key not in _SPELL_CACHE:
        if len(_SPELL_CACHE) > 8:
            _SPELL_CACHE.clear()
        rows = lib.conn().execute(
            f"SELECT c.text FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE d.text_status = 'extracted' "
            f"AND d.id != ? AND d.system_id IN ({','.join('?' * len(scope)) or 'NULL'})", (d.id, *sorted(scope)))
        _SPELL_CACHE[key] = count_spellings(r[0] for r in rows)
    if (ver, "known") not in _SPELL_CACHE:
        known: Counter = Counter()
        for r in lib.conn().execute("SELECT c.text FROM chunks c JOIN documents d ON d.id = c.doc_id "
                                    "WHERE d.text_status = 'extracted' AND d.kind != 'code'"):
            known.update(w.lower() for w in re.findall(r"[A-Za-z]{3,}", r[0]))
        _SPELL_CACHE[(ver, "known")] = known
    return _SPELL_CACHE[key], _SPELL_CACHE[(ver, "known")]


def apply_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return text


def accept_spans(text: str, words: set[str]) -> list[tuple[int, int, str]]:
    """(start, end, word) for each marker in `text` whose word is in `words`: replace the span with the word."""
    return [(m.start(), m.end(), m.group(1)) for m in MARKER_RE.finditer(text) if core(m.group(1)) in words]


def accept_words(text: str, words: set[str]) -> tuple[str, int]:
    """`text` with the markers of `words` removed (the words kept as read), and how many were removed."""
    spans = accept_spans(text, words)
    out, pos = [], 0
    for a, b, w in spans:
        out += [text[pos:a], w]
        pos = b
    out.append(text[pos:])
    return "".join(out), len(spans)


# ---------------------------------------------------------------------- fixes an AI suggested (suggest_correction)
def page_span(text: str, page: int | None) -> tuple[int, int] | None:
    """Where a page's body is in a document's text (between its page marker and the next); the whole text for a
    text without pages (page None). None if there's no such page."""
    from .textutil import PAGE_RE
    if page is None:
        return 0, len(text)
    marks = list(PAGE_RE.finditer(text))
    for i, m in enumerate(marks):
        if int(m.group(1)) == page:
            return m.end(), marks[i + 1].start() if i + 1 < len(marks) else len(text)
    return None


def clean_quote(s: str) -> str:
    """What an AI quotes, as the text has it: no [?] marks (search results add them), no stray spaces."""
    return " ".join((s or "").replace("[?]", "").split())


def _quote_rx(wrong: str) -> re.Pattern | None:
    """The quoted words with any spacing or line breaks between them, not part of longer words."""
    toks = clean_quote(wrong).split()
    if not toks:
        return None
    pre = r"(?<![A-Za-z0-9_])" if toks[0][:1].isalnum() else ""
    post = r"(?![A-Za-z0-9_])" if toks[-1][-1:].isalnum() else ""
    return re.compile(pre + r"\s+".join(re.escape(t) for t in toks) + post)


def find_text(text: str, wrong: str, page: int | None) -> tuple[int, int] | None:
    """Where `wrong` (as the AI read it: OCR markers gone) is on the page, in `text` with its markers; a marker
    the quote starts or ends inside is taken whole. None if it isn't there."""
    span, rx = page_span(text, page), _quote_rx(wrong)
    if not span or not rx:
        return None
    a, b = span
    plain, raw_at, owner, last = [], [], [], a
    for m in MARKER_RE.finditer(text, a, b):        # the page as the AI sees it, each character's place in `text`
        for i in range(last, m.start()):
            plain.append(text[i]); raw_at.append(i); owner.append(None)
        for i in range(m.start(1), m.end(1)):
            plain.append(text[i]); raw_at.append(i); owner.append((m.start(), m.end()))
        last = m.end()
    for i in range(last, b):
        plain.append(text[i]); raw_at.append(i); owner.append(None)
    f = rx.search("".join(plain))
    if not f:
        return None
    s, e = raw_at[f.start()], raw_at[f.end() - 1] + 1
    if owner[f.start()]:
        s = owner[f.start()][0]
    if owner[f.end() - 1]:
        e = owner[f.end() - 1][1]
    return s, e


def pages_with(text: str, wrong: str) -> list[int]:
    """The pages that have `wrong` on them (to tell an AI where it is when it gave the wrong page)."""
    from .textutil import strip_markers
    rx = _quote_rx(wrong)
    return [n for n, b in split_pages(text) if n is not None and rx.search(strip_markers(b))] if rx else []


def corrected(segment: str, wrong: str, right: str) -> str:
    """The found text (markers and all) with the fix made: the marked words become plain text."""
    from .textutil import strip_markers
    plain = strip_markers(segment)
    w = clean_quote(wrong)
    if w in plain:
        return plain.replace(w, right, 1)       # a marked word's own punctuation ('$D4l8,') stays
    flat = " ".join(plain.split())              # the words were split over lines
    return flat.replace(w, right, 1) if w in flat else right
