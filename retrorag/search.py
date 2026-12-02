"""Hybrid retrieval: BM25 (SQLite FTS5) + vector cosine similarity, fused with reciprocal-rank fusion."""
from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass

import numpy as np

from .embeddings import EmbeddingError, get_embedder
from .library import Library
from .textutil import COMMENT_LINE_RE, MARKER_RE, normalise_query_hex, split_pages, strip_markers

STOP = set("a an and are as at be by for from has have how i in is it its of on or that the this to was what "
           "when where which who why will with does do can you me my".split())

# Source code (emulators, firmware, system software) can be most of a library: an emulator's source tree has
# thousands of files that mention 'keyboard', 'reset' or 'SID'. A search that isn't about code gets at most
# SOURCE_SHARE source-code hits, unless nothing else matches; asking for category "Source" lifts it.
SOURCE = "Source"
SOURCE_SHARE = 2
_CODE_WORDS = set("source code coding function functions implementation implemented implement implements emulator "
                  "emulators emulation emulate emulates vice mame compile compiled compiler compiling build makefile "
                  "cmake struct macro variable class method header headers repository repo commit patch "
                  "library api callback".split())
_CODE_RE = re.compile(r"\w_\w|\(\)|::|->|#\s*(?:include|define|ifn?def)\b|"
                      r"\w\.(?:c|h|cc|cpp|hpp|asm|py|js|rs|java|inc|cmake|txt)\b|\b[a-z]+[A-Z]\w*")


def about_code(query: str) -> bool:
    """Does the search look like it's about code: 'how does VICE emulate the SID', 'sid_store', 'vicii.c',
    'setRegister()'?"""
    q = query or ""
    return bool(_CODE_RE.search(q)) or any(w in _CODE_WORDS for w in re.findall(r"[a-z]+", q.lower()))


@dataclass
class Result:
    chunk_id: int
    doc_id: int
    score: float
    text: str
    page: int | None
    heading: str
    title: str
    system: str
    category: str
    path: str
    kind: str
    matched: str = ""   # 'keyword', 'semantic' or 'both'
    ocr: str = ""       # for OCR text: 'proofread' or 'not proofread'
    printed: str = ""   # the page number printed on the page, where it isn't the PDF page number
    language: str = ""  # the document's language, where it isn't the one searched in ('German')
    related: list = None   # links of the hit's document: [{doc_id, title, relation, note}]
    peripheral_for: list = None   # the hit is from a peripheral / expansion of these machines

    def __post_init__(self):
        if self.related is None:
            self.related = []
        if self.peripheral_for is None:
            self.peripheral_for = []

    def citation(self) -> str:
        return (f"{self.system} / {self.title}" + (f", page {self.page}" if self.page else "")
                + (f" (printed {self.printed})" if self.printed else ""))

    def to_ai(self) -> dict:
        """What the AI gets for a hit (MCP)."""
        return {"citation": self.citation(), "doc_id": self.doc_id, "chunk_id": self.chunk_id, "page": self.page,
                "section": self.heading, "category": self.category, "kind": self.kind, "text": self.text,
                **({"printed_page": self.printed} if self.printed else {}),
                **({"language": self.language} if self.language else {}),
                **({"ocr": self.ocr} if self.ocr else {}),
                **({"peripheral_for": self.peripheral_for} if self.peripheral_for else {}),
                **({"related": self.related} if self.related else {})}

    def to_dict(self) -> dict:
        d = asdict(self)
        d["citation"] = self.citation()
        return d


class _VectorCache:
    """In-memory matrix of chunk embeddings, reloaded when the library's index_version changes."""
    lock = threading.Lock()

    def __init__(self):
        self.version = None
        self.ids = np.zeros(0, dtype=np.int64)
        self.doc_ids = np.zeros(0, dtype=np.int64)
        self.mat = np.zeros((0, 0), dtype=np.float16)

    def ensure(self, lib: Library) -> None:
        v = (str(lib.db_path), lib.get_meta("index_version", "0"))
        if v == self.version:
            return
        with self.lock:
            rows = lib.conn().execute("SELECT id, doc_id, embedding FROM chunks WHERE embedding IS NOT NULL").fetchall()
            if rows:
                dim = len(rows[0]["embedding"]) // 4
                rows = [r for r in rows if len(r["embedding"]) == dim * 4]
                self.ids = np.array([r["id"] for r in rows], dtype=np.int64)
                self.doc_ids = np.array([r["doc_id"] for r in rows], dtype=np.int64)
                self.mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows]).astype(np.float16)
            else:
                self.__init__()
            self.version = v

    def query(self, q: np.ndarray, allowed_docs: set[int] | None, top: int) -> list[tuple[int, float]]:
        if not len(self.ids) or q.shape[0] != self.mat.shape[1]:
            return []
        sims = np.empty(len(self.ids), dtype=np.float32)
        q32 = q.astype(np.float32)
        for i in range(0, len(self.ids), 50000):
            sims[i:i + 50000] = self.mat[i:i + 50000].astype(np.float32) @ q32
        if allowed_docs is not None:
            sims[~np.isin(self.doc_ids, list(allowed_docs))] = -2
        top = min(top, len(sims))
        idx = np.argpartition(-sims, top - 1)[:top]
        idx = idx[np.argsort(-sims[idx])]
        return [(int(self.ids[i]), float(sims[i])) for i in idx if sims[i] > -1.5]


_caches: dict[str, _VectorCache] = {}


def _cache(lib: Library) -> _VectorCache:
    return _caches.setdefault(str(lib.db_path), _VectorCache())


def _fts_query(q: str) -> str:
    toks = [t for t in re.findall(r"\w+", normalise_query_hex(q).lower()) if t not in STOP]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(toks))


def _filters(lib: Library, system: str | None, category: str | None, kinds: list[str] | None,
             peripherals: bool = True, doc_id: int | None = None):
    where, params = [], []
    if doc_id:
        where.append("d.id = ?"); params.append(int(doc_id))
    if system:
        s = lib.find_system(system)
        ids = lib.system_scope(s.id, peripherals=peripherals) if s else [-1]
        where.append(f"d.system_id IN ({','.join('?' * len(ids))})"); params += ids
    if category:
        from .config import canonical_category
        where.append("d.category LIKE ?"); params.append(canonical_category(category))
    if kinds:
        where.append(f"d.kind IN ({','.join('?' * len(kinds))})"); params += list(kinds)
    return where, params


def search(lib: Library, query: str, k: int = 8, system: str | None = None, category: str | None = None,
           kinds: list[str] | None = None, mode: str = "hybrid", per_doc: int = 3,
           include_peripherals: bool = True, doc_id: int | None = None, language: str | None = None) -> list[Result]:
    """mode: hybrid | keyword | semantic. With a system, include_peripherals also searches the peripherals and
    expansions that work with it (each such hit says which machines it's a peripheral for). doc_id searches inside
    that one document. Words OCR wasn't sure of are marked [?] in the hits' text. A search that isn't about code
    and doesn't ask for a category gets at most SOURCE_SHARE source-code hits while other documents match.
    language ('de'): the language wanted - by default the search's own if it clearly has one, else the library's.
    A hit from a document the library also has in that language comes after the others."""
    from . import language as L
    where, params = _filters(lib, system, category, kinds, include_peripherals, doc_id)
    source_cap = None if (category or doc_id or kinds or about_code(query)) else SOURCE_SHARE
    prefer = L.code_for(language) or L.query_language(query) or lib.settings.language or "en"
    if doc_id:
        per_doc = k
    c = lib.conn()
    pool = max(40, k * 6)
    ranked: dict[str, list[int]] = {}

    if mode in ("hybrid", "keyword"):
        fq = _fts_query(query)
        if fq:
            sql = ("SELECT c.id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid JOIN documents d ON d.id=c.doc_id "
                   "WHERE chunks_fts MATCH ? " + "".join(f" AND {w}" for w in where) +
                   " ORDER BY bm25(chunks_fts, 1.0, 2.0, 1.5) LIMIT ?")
            try:
                ranked["keyword"] = [r[0] for r in c.execute(sql, [fq, *params, pool]).fetchall()]
            except Exception:
                ranked["keyword"] = []

    if mode in ("hybrid", "semantic"):
        emb = get_embedder(lib.settings)
        if emb is not None and lib.get_meta("embed_signature", "") == emb.signature:
            cache = _cache(lib)
            cache.ensure(lib)
            allowed = None
            if where:
                allowed = {r[0] for r in c.execute("SELECT d.id FROM documents d WHERE " + " AND ".join(where), params)}
            try:
                qv = emb.embed([query], is_query=True)[0]
                ranked["semantic"] = [cid for cid, _ in cache.query(qv, allowed, pool)]
            except EmbeddingError:
                ranked["semantic"] = []

    # Reciprocal rank fusion
    fused: dict[int, float] = {}
    how: dict[int, set] = {}
    for name, ids in ranked.items():
        for rank, cid in enumerate(ids):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (60 + rank)
            how.setdefault(cid, set()).add(name)
    order = sorted(fused, key=lambda i: -fused[i])

    results: list[Result] = []
    per: dict[int, int] = {}
    host_cache: dict[int, list[str]] = {}

    def hosts_of(sid: int) -> list[str]:
        if sid not in host_cache:
            host_cache[sid] = [h.name for h in lib.effective_hosts(sid)]
        return host_cache[sid]
    held: list = []               # source-code hits over the share, used only if nothing else is left

    def rows():
        for cid in order:
            r = c.execute("""SELECT c.id, c.doc_id, c.text, c.page, c.heading, d.title, d.category, d.path, d.kind,
                                    s.name AS sysname, d.system_id, d.text_status, d.flagged, d.lang
                                    FROM chunks c JOIN documents d ON d.id=c.doc_id
                                    JOIN systems s ON s.id=d.system_id WHERE c.id=?""", (cid,)).fetchone()
            if not r:
                continue
            if source_cap is not None and r["category"] == SOURCE and \
                    sum(x.category == SOURCE for x in results) >= source_cap:
                held.append(r)
                continue
            if not doc_id and L.held_back(lib, r["doc_id"], r["lang"] or "", prefer):
                held.append(r)          # the Italian copy of a manual the library has in English
                continue
            yield r
        yield from held

    for r in rows():
        cid = r["id"]
        if per.get(r["doc_id"], 0) >= per_doc:
            continue
        per[r["doc_id"]] = per.get(r["doc_id"], 0) + 1
        m = how[cid]
        results.append(Result(cid, r["doc_id"], round(fused[cid] * 1000, 2), r["text"], r["page"],
                              r["heading"].split(" | ", 1)[-1], r["title"], r["sysname"], r["category"],
                              r["path"], r["kind"], "both" if len(m) > 1 else next(iter(m))))
        results[-1].peripheral_for = hosts_of(r["system_id"])
        results[-1].ocr = {"ocr": "not proofread", "reviewed": "proofread"}.get(r["text_status"], "")
        if r["lang"] and r["lang"] not in ("?", prefer):
            results[-1].language = L.name(r["lang"])
        if r["kind"] == "pdf" and r["page"] is not None:
            results[-1].printed = printed_label(lib, r["doc_id"], r["page"])
        if r["flagged"] and r["page"] is not None:
            body = _flagged_pages(lib, r["doc_id"]).get(r["page"])
            if body:
                results[-1].text = mark_hit(r["text"], body)
        if len(results) >= k:
            break
    if results:
        from .relations import related_map
        rm = related_map(lib, list({r.doc_id for r in results}))
        for r in results:
            r.related = [{"doc_id": l["doc_id"], "title": l["title"], "relation": l["relation"],
                          **({"note": l["note"]} if l["note"] else {})} for l in rm.get(r.doc_id, [])[:5]]
    return results


# ---------------------------------------------------------------------- the AI's searches, logged
LITTLE = 0.5           # a best hit with fewer than half the words searched for "found little"


def query_terms(query: str) -> list[str]:
    """The words of a search that matter: no stop words, '$D011' as 'd011'."""
    out = []
    for t in re.findall(r"\$?[\w.]+", (query or "").lower()):
        t = t.strip(".").lstrip("$")
        if len(t) >= 2 and t not in STOP:
            out.append(t)
    return list(dict.fromkeys(out))


def coverage(query: str, results: list[Result]) -> float | None:
    """The share of the search's words found in its best hit (a word's ending may differ: 'interrupts' finds
    'interrupt'). None when nothing was found."""
    if not results:
        return None
    terms = query_terms(query)
    if not terms:
        return 1.0
    stems = [t if len(t) <= 4 else t[:max(4, len(t) - 2)] for t in terms]
    best = 0.0
    for r in results:
        hay = f"{r.text}\n{r.heading}\n{r.title}".lower()
        best = max(best, sum(s in hay for s in stems) / len(stems))
    return round(best, 2)


def log_search(lib: Library, origin: str, query: str, system: str | None, category: str | None,
               doc_id: int | None, results: list[Result]) -> None:
    """Keep a search the AI made (if the library keeps them), with how well it went. Never fails the search."""
    try:
        if lib.settings.log_searches and (query or "").strip():
            lib.log_search(origin, query.strip(), system, category, doc_id, len(results), coverage(query, results))
    except Exception:
        pass


def search_groups(rows: list[dict]) -> list[dict]:
    """The same search (same words, system and document) once, newest first, with how often and how it last went."""
    out: dict[tuple, dict] = {}
    for r in rows:                                     # rows come newest first
        key = (" ".join(r["query"].casefold().split()), r["system"] or "", r["doc_id"])
        g = out.get(key)
        if g is None:
            out[key] = dict(r, times=1)
        else:
            g["times"] += 1
    return list(out.values())


def found_little(row: dict) -> bool:
    return not row.get("hits") or (row.get("coverage") is not None and row["coverage"] < LITTLE)


# ---------------------------------------------------------------------- OCR text as the AI reads it
DOUBT = "[?]"        # after a word OCR wasn't sure of: 'w0rd[?]'
DOUBT_NOTE = ("Words marked [?] were read by OCR with low confidence, so the scan may say something else: check "
              "numbers, addresses and names that matter with view_page.")
NOT_READ = "[This page is a scan that hasn't been OCR'd yet: view_page shows it.]"
NO_TEXT = "[No text: a scan or picture that hasn't been OCR'd. view_page shows it.]"
_NOT_READ_RE = re.compile(r"<!--\s*no text layer[^>]*-->")


def for_ai(text: str) -> str:
    """OCR text with the flagged words marked [?] (not the editor's {?w0rd|42?}) and pages not OCR'd yet said so."""
    return _NOT_READ_RE.sub(NOT_READ, MARKER_RE.sub(lambda m: m.group(1) + DOUBT, text))


_page_cache: dict[int, tuple] = {}


def _flagged_pages(lib: Library, doc_id: int) -> dict:
    """Page -> text with its flag markers, for a document with flagged words (cached until the file changes)."""
    d = lib.document(doc_id)
    if not d or not d.text_path:
        return {}
    p = lib.abspath(d.text_path)
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p), st.st_mtime_ns, st.st_size)
    hit = _page_cache.get(doc_id)
    if hit and hit[0] == key:
        return hit[1]
    pages = {n: b for n, b in split_pages(lib.read_text(d)) if n is not None}
    if len(_page_cache) > 16:
        _page_cache.pop(next(iter(_page_cache)))
    _page_cache[doc_id] = (key, pages)
    return pages


def mark_hit(text: str, body: str) -> str:
    """A chunk's `text` (markers stripped, as indexed) with the words flagged on its page (`body`, with markers)
    marked [?]. Chunks are paragraphs of the page with lines right-stripped, so each is found in the page's plain
    text and the flags that fall inside it are marked. A paragraph that can't be found is left as it is."""
    body = "\n".join(line.rstrip() for line in body.split("\n"))
    plain, ends, last, n = [], [], 0, 0
    for m in MARKER_RE.finditer(body):
        plain.append(body[last:m.start()])
        n += m.start() - last
        plain.append(m.group(1))
        n += len(m.group(1))
        ends.append((n - len(m.group(1)), n))
        last = m.end()
    if not ends:
        return text
    plain.append(body[last:])
    page = "".join(plain)
    out = []
    for piece in text.split("\n\n"):
        at = page.find(piece) if piece else -1
        if at >= 0:
            for e in sorted({e - at for s, e in ends if s >= at and e <= at + len(piece)}, reverse=True):
                piece = piece[:e] + DOUBT + piece[e:]
        out.append(piece)
    return "\n\n".join(out)


def page_numbers(lib: Library, d):
    from .pagenums import page_numbers as pn
    return pn(lib, d)


def _printed_note(pn, page: int) -> str:
    lab = pn.label(page)
    return f", printed {lab}" if lab and lab != str(page) else ""


def printed_label(lib: Library, doc_id: int, page: int) -> str:
    """The page number printed on a PDF's page, where it differs from the PDF page number ('' if not known)."""
    lab = page_numbers(lib, lib.document(doc_id)).label(page)
    return lab if lab and lab != str(page) else ""


def pdf_page_for(lib: Library, d, printed: int | str) -> tuple[int | None, str]:
    """The PDF page that has this printed page number, or (None, why not)."""
    pn = page_numbers(lib, d)
    if not pn.labels:
        return None, (f"'{d.title}' has no printed page numbers RetroRAG could read, so its pages are the PDF's "
                      "own: ask again without printed=true.")
    ps = pn.pdf_pages(printed)
    if not ps:
        return None, (f"No page of '{d.title}' is printed {printed}. Its numbering: " +
                      "; ".join(f"PDF pages {r['pdf_pages']} are printed {r['printed']}" for r in pn.summary()))
    if len(ps) > 1:
        return None, (f"Printed page {printed} is PDF page {', '.join(map(str, ps))} of '{d.title}' (parts of it "
                      "number from 1 again): ask for the PDF page you want without printed=true.")
    return ps[0], ""


def document_text(lib: Library, doc_id: int, page_from: int | None = None, page_to: int | None = None,
                  max_chars: int = 40000) -> str:
    """A document's text for the AI: flagged OCR words marked [?], pages not OCR'd yet said so."""
    d = lib.document(doc_id)
    if not d:
        return ""
    text = for_ai(lib.read_text(d))
    if not text.strip() and d.kind in ("pdf", "image"):
        return NO_TEXT
    if page_from or page_to:
        pages = split_pages(text)
        lo, hi = page_from or 1, page_to or page_from or 10 ** 9
        pn = page_numbers(lib, d)
        text = "\n\n".join(f"[page {n}{_printed_note(pn, n)}]\n{b.strip()}" for n, b in pages
                           if n is not None and lo <= n <= hi)
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n\n[... truncated at {max_chars} characters; request a page range for more]"
    return text


def neighbours(lib: Library, chunk_id: int, before: int = 1, after: int = 1) -> str:
    c = lib.conn()
    r = c.execute("SELECT doc_id, ord FROM chunks WHERE id=?", (chunk_id,)).fetchone()
    if not r:
        return ""
    rows = c.execute("SELECT text, page FROM chunks WHERE doc_id=? AND ord BETWEEN ? AND ? AND ord > 0 ORDER BY ord",
                     (r["doc_id"], r["ord"] - before, r["ord"] + after)).fetchall()
    flagged = c.execute("SELECT flagged FROM documents WHERE id=?", (r["doc_id"],)).fetchone()
    pages = _flagged_pages(lib, r["doc_id"]) if flagged and flagged[0] else {}
    return "\n\n".join(mark_hit(x["text"], pages[x["page"]]) if x["page"] in pages else x["text"] for x in rows)


# ---------------------------------------------------------------------- contents list
_PAGE_ONLY = re.compile(r"(?i)^\s*(page\s*)?[\divxlc]+\s*$")


def _text_lines(body: str) -> list[str]:
    """Lines of a page (with its flag markers) that read as text: not comments or page numbers, mostly letters, with
    real words, and not mostly words OCR was unsure of (a picture read as text)."""
    out = []
    for line in body.split("\n"):
        if not line.strip() or COMMENT_LINE_RE.match(line):
            continue
        flagged = len(MARKER_RE.findall(line))
        plain = strip_markers(line).strip()
        words = plain.split()
        chars = [ch for ch in plain if not ch.isspace()]
        real = [w for w in words if sum(ch.isalpha() for ch in w) >= 3]
        if (_PAGE_ONLY.match(plain) or flagged * 5 > len(words) * 2 or sum(ch.isalpha() for ch in chars) < 0.6 * len(chars)
                or not (len(real) >= 2 or (len(words) == 1 and len(real) == 1 and len(plain) >= 5))):
            continue
        out.append(plain)
    return out


_SECTION_NO = re.compile(r"^\d{1,2}(\.\d{1,2})*\.?\s+[A-Za-z]")
_CODE_CHARS = set('$="()*<>;#&[]{}|\\')


def _heading_like(line: str) -> bool:
    """A short line that looks like a heading: in capitals, numbered like "2.3 Sprites", or a few title-case words.
    Program lines (BASIC, assembler) and numbered steps that are sentences are not."""
    words = line.split()
    letters = [ch for ch in line if ch.isalpha()]
    if (len(line) > 80 or line[-1] in ".,;:-?!" or not (line[0].isupper() or line[0].isdigit())
            or _CODE_CHARS & set(line) or re.match(r"\d{3}", line)):
        return False
    m = _SECTION_NO.match(line)
    if m:                                         # "7.1.3 There is no display" yes, "5 Is the clock running" no
        return len(words) <= (12 if "." in line.split()[0].rstrip(".") else 7) and line[m.end() - 1].isupper()
    if line[0].isdigit():
        return False
    if sum(ch.isupper() for ch in letters) >= max(4, 0.9 * len(letters)):
        return True
    long = [w for w in words if sum(ch.isalpha() for ch in w) >= 4]
    return len(words) <= 6 and bool(long) and all(w[0].isupper() for w in long)


def _page_heads(pages: list[tuple[int, str]]) -> tuple[list[dict], str]:
    """A scanned book's contents from its pages: the heading at the top of each page that has one. A running head
    repeated over several pages becomes one entry with its last page; one on pages all through the book (the book's
    title) or scattered here and there (a logo, a word in a picture) is left out."""
    from collections import defaultdict

    def key(t: str) -> str:                       # OCR reads the same head as "THE First" and "THE FIRST"
        return " ".join(t.split()).casefold()

    total = max(1, len(pages))
    tops = {n: [x for x in (" ".join(x.split()) for x in _text_lines(b)[:3]) if _heading_like(x)] for n, b in pages}
    at: dict[str, list[int]] = defaultdict(list)
    for n, hs in tops.items():
        for k in {key(x) for x in hs}:
            at[k].append(n)
    noise = {k for k, ns in at.items() if len(ns) >= 3 and (max(ns) - min(ns) > total / 2 or
                                                           max(ns) - min(ns) > 8 * len(ns) or
                                                           (len(ns) >= 8 and " " not in k))}   # a label: "Purpose"
    entries: list[dict] = []
    open_: dict[str, dict] = {}
    for n in sorted(tops):
        head = next((x for x in tops[n] if key(x) not in noise), "")
        if not head:
            continue
        e = open_.get(key(head))
        if e and n - e.get("last_page", e["page"]) <= 8:       # a picture or listing between two pages with the head
            e["last_page"] = n
        else:
            open_[key(head)] = e = {"page": n, "heading": head[:100]}
            entries.append(e)
    return entries, ("the heading at the top of each page that has one, a running head given once with its last page "
                     "(it has no contents list of its own)") if entries else ""


def document_outline(lib: Library, doc_id: int, limit: int = 300) -> dict:
    """A document's contents, for finding your way around a long one: the PDF's own bookmarks if it has real ones,
    else the Markdown headings in its text, else the heading at the top of each page of a scanned book."""
    from .chunker import HEADING_RE
    d = lib.document(doc_id)
    if not d:
        return {"error": f"No document with id {doc_id}"}
    out = {"doc_id": d.id, "title": d.title, "pages": d.pages}
    entries: list[dict] = []
    source = ""
    if d.kind == "pdf":
        try:
            import pymupdf
            with pymupdf.open(lib.abspath(d.path)) as pdf:
                toc = pdf.get_toc(simple=True)
            # scanners often bookmark every page as "Page 7" or "7": that's no contents list
            if toc and sum(bool(_PAGE_ONLY.match(t)) for _l, t, _p in toc) < len(toc) / 2:
                entries = [{"level": lv, "title": t.strip(), "page": p} for lv, t, p in toc if t.strip()]
                source = "the PDF's bookmarks"
        except Exception:
            pass
    raw = lib.read_text(d)
    pages = [(n, b) for n, b in split_pages(strip_markers(raw))]
    if not entries:
        for n, body in pages:
            for line in body.split("\n"):
                m = HEADING_RE.match(line)
                # in OCR text a '#' line may be the scan's own: '# chars in keyboard buffer' in a memory map
                if m and (d.text_status not in ("ocr", "reviewed") or _heading_like(m.group(2).strip())):
                    entries.append({"level": len(m.group(1)), "title": m.group(2)[:120], "page": n})
        if len(entries) < 3:            # OCR text starts with the title as a heading: that's no contents list
            entries = []
        source = "headings in the text" if entries else ""
    if not entries and len(pages) > 1:
        entries, source = _page_heads([(n, b) for n, b in split_pages(raw) if n is not None])
    out["source"] = source or "nothing: it has no bookmarks, headings or page text"
    pn = page_numbers(lib, d)
    if pn.labels:
        for e in entries:
            lab = pn.label(e.get("page"))
            if lab and lab != str(e["page"]):
                e["printed"] = lab
        out["printed_pages"] = pn.summary()
    out["entries"] = entries[:limit]
    if len(entries) > limit:
        out["more"] = f"{len(entries) - limit} more entries not shown"
    out["next"] = ("read_document(doc_id, page_from, page_to) reads a part; search_docs(query, doc_id=...) finds "
                   "something inside it." +
                   (f" Pages are the PDF's; `printed` is the number printed on the page (from {pn.source}), which "
                    "the book's own contents and index use: read_document and view_page take printed numbers with "
                    "printed=true." if pn.labels else ""))
    return out
