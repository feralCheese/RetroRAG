"""Printed page numbers: the number printed on a page of a book is rarely its page in the PDF (covers, contents and
plates come first), so "see page 37" in a book's index or contents isn't PDF page 37. A PDF's own page labels give
the printed numbers when it has them; otherwise they're read from the page text: a number alone at the top or foot
of a page, or at either end of a running head ("12  Getting started", "Sprites  13"). A number counts only where
pages nearby agree on the same gap between the two numberings, so a stray number in the text can't throw it off."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textutil import COMMENT_LINE_RE, split_pages, strip_markers

_ALONE = re.compile(r"(?i)^[\s\-–—.·•|]*(?:page\s+)?(\d{1,4})(?:\s+of\s+\d+)?[\s\-–—.·•|]*$")
_LEADS = re.compile(r"^(\d{1,4})\s{1,}(?=[A-Za-z])")         # "12  Getting started"
_ENDS = re.compile(r"(?<=[A-Za-z.:)])\s{1,}(\d{1,4})$")      # "Getting started  13"
_ROMAN = re.compile(r"^[\s\-–—.]*([ivxlc]{1,7})[\s\-–—.]*$")
_ROMAN_VAL = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
EDGE = 2           # lines at the top and the foot of a page looked at
GAP = 25           # pages apart that two numbers still count as one run
REACH = 4          # pages before a run's first number / after the last run's last that still get its numbering
CARRY = 12         # pages after a run, before the next, that carry on its numbering


def roman(s: str) -> int:
    total, prev = 0, 0
    for ch in reversed(s.lower()):
        v = _ROMAN_VAL[ch]
        total += -v if v < prev else v
        prev = max(prev, v)
    return total


def to_roman(n: int) -> str:
    out = ""
    for v, s in ((100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + s, n - v
    return out


@dataclass
class Run:
    first: int           # PDF pages first..last
    last: int
    offset: int          # PDF page - printed number
    style: str = "arabic"   # arabic | roman
    support: int = 0     # pages in it whose printed number was read

    def label(self, page: int) -> str:
        n = page - self.offset
        return to_roman(n) if self.style == "roman" else str(n)


@dataclass
class PageNumbers:
    labels: dict[int, str] = field(default_factory=dict)    # PDF page -> printed number
    runs: list[Run] = field(default_factory=list)
    source: str = ""        # 'the PDF's page labels' | 'numbers printed on the pages' | ''

    def label(self, page: int | None) -> str:
        return self.labels.get(page, "") if page is not None else ""

    def pdf_pages(self, printed: int | str) -> list[int]:
        """The PDF pages with this printed number: one, or more where parts of the book start again at 1."""
        want = str(printed).strip().lower()
        return [p for p in sorted(self.labels) if self.labels[p].lower() == want]

    def summary(self) -> list[dict]:
        """The numbering as ranges, for the AI: PDF pages 13-300 are printed 1-288."""
        if self.runs:
            return [{"pdf_pages": f"{r.first}-{r.last}", "printed": f"{r.label(r.first)}-{r.label(r.last)}"}
                    for r in self.runs]
        out, start = [], None
        pages = sorted(self.labels)
        for i, p in enumerate(pages):              # PDF page labels: group pages that number on by one
            if start is None:
                start = p
            nxt = pages[i + 1] if i + 1 < len(pages) else None
            same = (nxt == p + 1 and self.labels[p].isdigit() and self.labels[nxt].isdigit()
                    and int(self.labels[nxt]) == int(self.labels[p]) + 1)
            if not same:
                out.append({"pdf_pages": f"{start}-{p}", "printed": f"{self.labels[start]}-{self.labels[p]}"})
                start = None
        return out


def _lines(body: str) -> list[str]:
    return [x.strip() for x in strip_markers(body).split("\n") if x.strip() and not COMMENT_LINE_RE.match(x)]


def candidates(body: str) -> list[tuple[int, str]]:
    """Numbers that could be the printed page number on a page: (value, 'arabic' | 'roman')."""
    ls = _lines(body)
    edge = ls[:EDGE] + ls[-EDGE:] if len(ls) > 2 * EDGE else ls
    out = []
    for x in dict.fromkeys(edge):
        m = _ALONE.match(x)
        if m:
            out.append((int(m.group(1)), "arabic"))
            continue
        m = _ROMAN.match(x)
        if m and len(x) <= 9:
            out.append((roman(m.group(1)), "roman"))
            continue
        if len(x) <= 70 and not set(x) & set('"$=()*;<>#'):          # not a program line: 10 PRINT "HI"
            for rx in (_LEADS, _ENDS):
                m = rx.search(x)
                if m:
                    out.append((int(m.group(1)), "arabic"))
    return [(v, s) for v, s in out if 0 < v < 3000]


def from_text(pages: list[tuple[int, str]]) -> PageNumbers:
    """Printed page numbers read from the text of each page (see the module's notes)."""
    from collections import defaultdict
    total = max((n for n, _b in pages), default=0)
    votes: dict[tuple[str, int], list[int]] = defaultdict(list)    # (style, offset) -> PDF pages that say so
    for n, body in pages:
        for v, style in candidates(body):
            votes[(style, n - v)].append(n)
    runs: list[Run] = []
    for (style, off), ns in votes.items():
        ns = sorted(set(ns))
        group = [ns[0]]
        for p in ns[1:] + [None]:
            if p is not None and p - group[-1] <= GAP:
                group.append(p)
                continue
            # three pages agreeing; two will do for roman front matter, which has few pages and no lookalikes
            if len(group) >= 3 or (style == "roman" and len(group) == 2 and group[-1] - group[0] <= 4):
                runs.append(Run(group[0], group[-1], off, style, len(group)))
            if p is not None:
                group = [p]
    # the best-supported runs win where runs overlap; a run must also be dense enough to be a numbering
    runs = [r for r in runs if r.support * 6 >= (r.last - r.first + 1)]
    runs.sort(key=lambda r: (-r.support, r.first))
    kept: list[Run] = []
    for r in runs:
        if all(r.last < k.first or r.first > k.last for k in kept):
            kept.append(r)
    kept.sort(key=lambda r: r.first)
    # pages just past a run (chapter openers, plates, blank pages) carry on its numbering
    for i, r in enumerate(kept):
        nxt = kept[i + 1].first if i + 1 < len(kept) else total + 1
        r.last = min(nxt - 1, r.last + (CARRY if i + 1 < len(kept) else REACH), total)
        prev = kept[i - 1].last if i else 0
        r.first = max(prev + 1, r.first - REACH, r.offset + 1, 1)
    labels = {}
    for r in kept:
        for p in range(r.first, r.last + 1):
            if p - r.offset >= 1:
                labels[p] = r.label(p)
    return PageNumbers(labels, kept, "numbers printed on the pages" if kept else "")


def from_pdf(path) -> PageNumbers:
    """The PDF's own page labels, if it has any that differ from its page numbers."""
    try:
        import pymupdf
        with pymupdf.open(path) as pdf:
            if not pdf.get_page_labels():
                return PageNumbers()
            labels = {i + 1: (pdf[i].get_label() or "").strip() for i in range(pdf.page_count)}
    except Exception:
        return PageNumbers()
    labels = {p: v for p, v in labels.items() if v}
    if not labels or all(v == str(p) for p, v in labels.items()):
        return PageNumbers()
    return PageNumbers(labels, [], "the PDF's page labels")


_cache: dict[int, tuple] = {}


def page_numbers(lib, d) -> PageNumbers:
    """A document's printed page numbers (PDF page labels, else read from its text). Cached until the files change."""
    if d is None or d.kind != "pdf" or (d.pages or 0) < 4:
        return PageNumbers()
    key = []
    for p in (lib.abspath(d.path), lib.abspath(d.text_path) if d.text_path else None):
        try:
            st = p.stat() if p else None
            key.append((st.st_mtime_ns, st.st_size) if st else None)
        except OSError:
            key.append(None)
    hit = _cache.get(d.id)
    if hit and hit[0] == key:
        return hit[1]
    pn = from_pdf(lib.abspath(d.path))
    if not pn.labels:
        pn = from_text([(n, b) for n, b in split_pages(lib.read_text(d)) if n is not None])
    if len(_cache) > 64:
        _cache.pop(next(iter(_cache)))
    _cache[d.id] = (key, pn)
    return pn
