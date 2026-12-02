"""Confirming flagged OCR words in bulk.

A flagged word that the OCR read clearly (90%+) at least three times elsewhere in the same book is very likely right
as read - unless the book also has a look-alike spelling of it (CHRS beside CHR$, move.1 beside move.l): then the OCR
may be mixing the two up, and it's left for the user. So is a word with one digit among letters or one letter among
digits ('movem.1' for movem.l, 'C0PY'), and a word of fewer than three letters or digits: dots, dashes, asterisks and
specks are too often read as "we", "on", "as".

Tried on five OCR'd books: about 98% of the words these rules pick are right as read.
"""
from __future__ import annotations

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
    word: str                    # as read, without the punctuation around it
    flagged: int = 0             # times flagged in the text now
    lowest: int = 100            # lowest confidence among those
    clear: int = 0               # times read clearly elsewhere
    pages: list[int] = field(default_factory=list)              # pages where it's flagged
    spots: list[tuple[int, list[float]]] = field(default_factory=list)   # (page, word box) on the scan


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
