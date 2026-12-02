"""Better titles for documents named after their files ('520steServiceManual', 'AC68080PRM') or sharing one title
with many others (a hundred pages of a web forum, all 'APOLLO CPU Knowledge Forum'). A title is what the AI cites
and what search results show, so it's worth a readable one.

Suggestions come from, in order: the PDF's own title (not one made from a file name, like 'Microsoft Word -
x.doc'), the largest text on its first pages (or, for a scan, the tallest OCR line), a web page's first heading
or the first line that sets it apart from the site's other pages, and the file name made readable. Nothing changes
until the user ticks a suggestion (gui/titles_dialog.py)."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .library import Document, Library

SMALL = set("a an and as at by for from in of on or the to with vs via".split())
NAME_EXTS = re.compile(r"\.(?:pdf|docx?|rtf|odt|txt|cdr|indd|pmd|qxd|ps|html?|brd|sch)$", re.I)
_DATE = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b|\b\d{1,2}:\d{2}(?::\d{2})?\b")
_CUT = re.compile(r"\s+(?:copyright\b|\(c\)|©|all rights|written by\b|part (?:number|no\b)|order no\b|\d+\.\s)", re.I)
_SOURCES = {"pdf": "the PDF's own title", "page": "the largest text on its first page", "scan": "the cover, as OCR read it",
            "heading": "the page's own heading", "line": "the line that sets this page apart from the site's others",
            "url": "its web address", "name": "the file name, made readable"}


@dataclass
class Suggestion:
    doc_id: int
    title: str                  # now
    system: str
    reason: str                 # 'reads like a file name' or 'N documents share this title'
    options: list[tuple[str, str]] = field(default_factory=list)    # (title, source key), best first

    @property
    def best(self) -> str:
        return self.options[0][0] if self.options else ""


def source_text(key: str) -> str:
    return _SOURCES.get(key, key)


# ---------------------------------------------------------------------- what makes a name a file name
def looks_like_file_name(title: str, stem: str = "") -> bool:
    """'520steServiceManual', 'BBCUserGuide-1.00', '1990-schaun-dirk-amiga-c-for-beginners', '68030-TK-V09f.sch',
    'Acorn MasterSM' - but not 'ZX Spectrum Service Manual' or 'BORDER — SBASIC Reference'."""
    t = (title or "").strip()
    if not t:
        return True
    if NAME_EXTS.search(t) or t.lower().startswith("microsoft word - "):
        return True
    if re.search(r"\s[—–|]\s|\s-\s", t):
        return False            # a web page's 'Topic — Site' ('DEFine FuNction — SBASIC Reference'), as named
    words = t.split()
    if any(re.search(r"[a-z][A-Z][a-z]", w) or re.search(r"[a-z]{2}[A-Z]{2,3}$", w) and not w.endswith("OS")
           for w in words):
        return True             # camelCase inside a word: 'steService', 'MasterSM' (not 'SuperBASIC', 'AmigaOS')
    if len(words) == 1:
        return bool(re.search(r"[-_]\w+[-_]", t) or re.search(r"\w[-_]\w", t) and len(t) > 12)
    return False


def _split_word(w: str) -> str:
    w = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", w)                  # steService -> ste Service
    w = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z]{2,})", " ", w)          # BBCUser -> BBC User
    w = re.sub(r"(?<=\d)(?=[a-z]{4,})", " ", w)                  # V4manual -> V4 manual, 520ste stays
    return w


def readable_name(stem: str) -> str:
    """A file name as words: '520steServiceManual' -> '520ste Service Manual', 'BBCUserGuide-1.00' ->
    'BBC User Guide 1.00', '1990-schaun-dirk-amiga-c-for-beginners' -> '1990 Schaun Dirk Amiga C for Beginners'."""
    s = (stem or "").strip()
    kind = {".sch": " schematic", ".brd": " board layout"}.get(Path(s).suffix.lower(), "")
    s = NAME_EXTS.sub("", s)
    s = re.sub(r"^microsoft word - ", "", s, flags=re.I)
    s = NAME_EXTS.sub("", s)
    if " " not in s and len(re.findall(r"[-_]", s)) >= 3:
        s = re.sub(r"[-_]+", " ", s)
    else:
        s = s.replace("_", " ")
        s = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z]{2})|(?<=[a-z]{2})-(?=\d)|(?<=[A-Za-z])-(?=v?\d+\.\d)|"
                   r"(?<=[A-Za-z]{2})-(?=[A-Za-z]\d)", " ", s)
    s = " ".join(_split_word(w) for w in s.split())
    if not any(ch.isupper() for w in s.split()[1:] for ch in w):
        s = smart_case(s, force=True)            # 'C64 programmers reference guide' -> '... Programmers Reference Guide'
    return re.sub(r"\s+", " ", s).strip() + kind


def smart_case(s: str, force: bool = False) -> str:
    """'68080 PROGRAMMER'S REFERENCE MANUAL' -> '68080 Programmer's Reference Manual' (an all-capitals or, with
    force, all-lowercase title). Short capital words that aren't English (FAQ, BBC, CPU) stay as they are."""
    letters = [ch for ch in s if ch.isalpha()]
    if not letters:
        return s
    upper = sum(ch.isupper() for ch in letters) / len(letters)
    if not force and upper < 0.8:
        return s
    out = []
    for i, w in enumerate(s.split()):
        core = re.sub(r"[^\w']", "", w)
        if not force and len(core) <= 3 and core.isupper() and core.lower() not in SMALL:
            out.append(w)               # FAQ, BBC, CPU, TK
        elif i and core.lower() in SMALL:
            out.append(w.lower())
        elif any(ch.isdigit() for ch in w):
            out.append(w if not force else w[:1].upper() + w[1:])
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def clean_title(s: str) -> str | None:
    """A candidate made fit to be a title, or None if it's not one: a date and a path (an EAGLE plot's header),
    a row of grid letters, one word, control characters."""
    if not s:
        return None
    s = re.sub(r"\s+", " ", s).strip(" |-–—:;,.*#")
    if re.search(r"[\x00-\x08\x0b-\x1f]", s) or re.search(r"[A-Za-z]:\\|\\\\|/\w+/\w+/", s) or _DATE.search(s):
        return None
    m = _CUT.search(s)
    if m and m.start() > 8:
        s = s[:m.start()].strip(" -–—:;,.")
    if len(s) > 90:
        s = s[:80].rsplit(" ", 1)[0].strip(" -–—:;,.") + "…"
    toks = s.split()
    if len(toks) < 2 or sum(len(re.sub(r"\W", "", t)) <= 1 for t in toks) > len(toks) * 0.4:
        return None
    if sum(ch.isalpha() for ch in s) < len(s.replace(" ", "")) * 0.5:
        return None
    return smart_case(s)


# ---------------------------------------------------------------------- where suggestions come from
def from_pdf(path: Path) -> list[tuple[str, str]]:
    """The PDF's own title, and the largest text on its first two pages."""
    out: list[tuple[str, str]] = []
    try:
        import pymupdf
        doc = pymupdf.open(path)
    except Exception:
        return out
    with doc:
        meta = ((doc.metadata or {}).get("title") or "").strip()
        if meta and not looks_like_file_name(meta, path.stem) and meta.lower() != path.stem.lower():
            c = clean_title(meta)
            if c:
                out.append((c, "pdf"))
        for pno in range(min(2, doc.page_count)):
            spans = []
            try:
                for b in doc[pno].get_text("dict")["blocks"]:
                    for line in b.get("lines", []):
                        for sp in line["spans"]:
                            if sp["text"].strip():
                                spans.append((sp["size"], sp["text"].strip()))
            except Exception:
                continue
            if not spans:
                continue
            top = max(s for s, _ in spans)
            big = [t for s, t in spans if s >= top * 0.95]
            if len(" ".join(big).split()) < 2:
                big = [t for s, t in spans if s >= top * 0.85]
            c = clean_title(" ".join(big)[:200])
            if c:
                out.append((c, "page"))
                break
        if meta and looks_like_file_name(meta, path.stem):
            out.append((readable_name(meta), "name"))
    return out


def from_scan(js_path: Path) -> list[tuple[str, str]]:
    """The tallest line OCR read with confidence on the first pages of a scan."""
    try:
        js = json.loads(js_path.read_text("utf-8"))
    except Exception:
        return []
    for n in ("1", "2", "3"):
        pj = (js.get("pages") or {}).get(n)
        if not pj:
            continue
        lines = []
        for ln in pj.get("lines", []):
            ws = ln.get("words") or []
            if not ws:
                continue
            h = max(w["b"][3] - w["b"][1] for w in ws)
            conf = sum(w.get("c", 0) for w in ws) / len(ws)
            text = " ".join(w.get("t", "") for w in ws)
            if conf >= 70 and sum(ch.isalpha() for ch in text) >= 4:
                lines.append((h, min(w["b"][1] for w in ws), text))
        if not lines:
            continue
        top = max(h for h, _, _ in lines)
        big = [t for h, _, t in sorted(lines, key=lambda x: x[1]) if h >= top * 0.8][:3]
        c = clean_title(" ".join(big))
        if c:
            return [(c, "scan")]
    return []


def _lines(text: str) -> list[str]:
    out = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or re.fullmatch(r"[|\-\s:]+", s):
            continue
        s = re.sub(r"^#+\s*", "", s)
        s = re.sub(r"\s*\|\s*", " ", s).strip()
        if s:
            out.append(s)
    return out


def _url_key(url: str) -> str:
    """What sets a page's address apart: 'page=chipset' -> 'chipset', '/docs/format.html' -> 'format'."""
    u = urlsplit(url or "")
    q = [v for _, v in parse_qsl(u.query) if v]
    if q:
        return " ".join(q)
    stem = Path(u.path).stem
    return stem if stem and stem.lower() not in ("index", "default") else ""


def for_group(lib: Library, docs: list[Document]) -> dict[int, list[tuple[str, str]]]:
    """Titles for documents that share one: each page's own first heading if the others don't have it, else the
    first line that isn't on most of them (menus, banners and footers are), else its web address."""
    texts = {d.id: _lines(lib.read_text(d))[:400] for d in docs}
    seen = Counter()
    for ls in texts.values():
        seen.update(set(ls))
    common = {ln for ln, n in seen.items() if n >= 5 or n > len(docs) / 2}     # menus, banners, a board's blurb
    out: dict[int, list[tuple[str, str]]] = {}
    for d in docs:
        opts: list[tuple[str, str]] = []
        raw = lib.read_text(d)
        heads = [re.sub(r"^#+\s*", "", ln).strip() for ln in raw.splitlines() if ln.startswith("#")]
        for h in heads[:3]:
            if h and h != d.title and seen[h] == 1:
                c = clean_title(h)
                if c:
                    opts.append((f"{d.title}: {c}" if c.lower() not in d.title.lower() else c, "heading"))
                    break
        if not opts:
            for ln in texts[d.id]:
                if ln in common or ln == d.title or len(ln) < 6 or re.search(r"\swrote:?$", ln):
                    continue
                ln = re.sub(r"\s+page(?:\s+\d+)+$", "", ln)          # a forum thread's 'page 1 2 3'
                c = clean_title(ln if len(ln) <= 90 else ln[:90])
                if c:
                    opts.append((f"{d.title}: {c}", "line"))
                    break
        key = _url_key(d.source_url)
        if key and re.search(r"[A-Za-z]{3}", key):
            opts.append((f"{d.title}: {smart_case(key.replace('_', ' ').replace('-', ' '), force=True)}", "url"))
        out[d.id] = opts
    return out


def options_for(lib: Library, d: Document) -> list[tuple[str, str]]:
    """Better titles for one document that reads like a file name, best first."""
    opts: list[tuple[str, str]] = []
    p = lib.abspath(d.path)
    if d.kind == "pdf":
        opts += from_pdf(p)
        if d.text_status in ("ocr", "reviewed", "partial"):
            opts += from_scan(lib.ocr_json_path(d))
    elif d.kind == "image" and d.text_status in ("ocr", "reviewed"):
        opts += from_scan(lib.ocr_json_path(d))
    elif d.kind == "text":
        heads = [re.sub(r"^#+\s*", "", ln).strip() for ln in lib.read_text(d).splitlines()[:200] if ln.startswith("#")]
        for h in heads[:2]:
            c = clean_title(h)
            if c:
                opts.append((c, "heading"))
                break
    name = readable_name(Path(d.path).stem if d.title == Path(d.path).stem else d.title)
    # A candidate that shares few words with the file name ('This technical manual was OCR'ed by...' for
    # 'ZX81ServiceManual') is more likely a line of text than the title: it goes after the readable name.
    good = [(t, k) for t, k in opts if overlap(t, name) >= 0.34]
    rest = [(t, k) for t, k in opts if overlap(t, name) < 0.34]
    seen, out = set(), []
    for t, k in good + [(name, "name")] + rest:
        if t and t.casefold() != d.title.casefold() and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append((t, k))
    return out


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) >= 3 and w not in SMALL]


def overlap(candidate: str, name: str) -> float:
    """The share of the file name's words found in a candidate ('BBC User Guide' in 'BBC Microcomputer System
    User Guide': all of them)."""
    ws = _words(name)
    if not ws:
        return 1.0
    have = " ".join(_words(candidate))
    return sum(w[:4] in have for w in ws) / len(ws)


SKIP_CATEGORIES = {"Source", "My Notes", "Firmware & ROMs", "Disk & Tape Images"}


def suggestions(lib: Library, progress=None) -> list[Suggestion]:
    """Every document whose title reads like a file name, or that shares its title with others of the same
    system, with better titles to choose from. Source files, notes, ROMs and disk images keep their names."""
    names = {s.id: s.name for s in lib.systems()}
    docs = [d for d in lib.documents(None, None) if d.category not in SKIP_CATEGORIES and d.kind in ("pdf", "text", "image")]
    by_title: dict[tuple, list[Document]] = defaultdict(list)
    for d in docs:
        by_title[(d.system_id, d.title.casefold())].append(d)
    out: list[Suggestion] = []
    done: set[int] = set()
    groups = [g for g in by_title.values() if len(g) > 1]
    total = len(groups) + len(docs)
    step = 0
    for g in groups:
        step += 1
        if progress:
            progress(step, total)
        opts = for_group(lib, g)
        firsts = Counter(o[0][0] for o in opts.values() if o)
        nth: Counter = Counter()
        for d in sorted(g, key=lambda x: x.id):       # a thread's pages 1, 2, 3: 'Subject', 'Subject (2)'...
            o = opts.get(d.id)
            if o and firsts[o[0][0]] > 1:
                nth[o[0][0]] += 1
                if nth[o[0][0]] > 1:
                    opts[d.id] = [(f"{o[0][0]} ({nth[o[0][0]]})", o[0][1])] + o[1:]
        for d in g:
            done.add(d.id)
            if opts.get(d.id):
                out.append(Suggestion(d.id, d.title, names.get(d.system_id, ""), f"{len(g)} documents share this title",
                                      opts[d.id]))
    for d in docs:
        step += 1
        if progress and step % 20 == 0:
            progress(step, total)
        if d.id in done or d.kind == "image" and d.category != "Photos" and not d.text_status in ("ocr", "reviewed"):
            continue
        if looks_like_file_name(d.title, Path(d.path).stem):
            opts = options_for(lib, d)
            if opts and {k for _, k in opts} == {"name"} and re.search(r"\.(?:doc|txt)$", d.title, re.I):
                continue        # 'exec.doc', 'asl.doc': AmigaOS autodocs go by their file names
            if opts:
                out.append(Suggestion(d.id, d.title, names.get(d.system_id, ""), "reads like a file name", opts))
    return out


def apply(lib: Library, titles: dict[int, str]) -> int:
    """Set the chosen titles; the documents are re-indexed, since a title is part of what search matches."""
    from .library import now_iso
    n = 0
    for doc_id, t in titles.items():
        t = (t or "").strip()
        d = lib.document(doc_id)
        if d and t and t != d.title:
            lib.update_document(doc_id, title=t[:300], text_updated=now_iso())
            n += 1
    return n
