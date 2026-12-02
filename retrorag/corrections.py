"""Fixes an AI suggests to a document's text (MCP suggest_correction, REST POST /documents/{id}/corrections).

An AI that reads OCR text and checks it against the scan often sees what OCR got wrong: '$D4l8' that the scan
shows is '$D418'. It can't change the text itself; it suggests the fix, and the owner accepts or rejects it in the
proofreading editor. A suggestion is saved only if its text is really on the page given, so the editor can find it
again."""
from __future__ import annotations

from .library import Library
from .proofing import clean_quote, find_text, pages_with
from .textutil import split_pages

MAX_QUOTE = 300           # characters: a word or a few, not a paragraph
MAX_OPEN = 1000           # open suggestions per document


def suggest(lib: Library, doc_id: int, wrong: str, right: str, page: int | None = None, note: str = "",
            origin: str = "ai") -> dict:
    """Check and save a suggested fix. Returns {"ok", "id", "page", "message"} or {"error"}."""
    d = lib.document(doc_id)
    if not d:
        return {"error": f"No document with id {doc_id}"}
    w = clean_quote(wrong)
    r = (right or "").strip()
    if not w:
        return {"error": "Say what's wrong: `wrong` is the text as it reads now"}
    if len(w) > MAX_QUOTE or len(r) > MAX_QUOTE * 2:
        return {"error": "Quote just the words to fix - a word or a few - not a whole passage"}
    if w == " ".join(r.split()):
        return {"error": "`wrong` and `right` are the same"}
    text = lib.read_text(d)
    if not text.strip():
        return {"error": f"'{d.title}' has no text to correct"}
    paged = any(n is not None for n, _b in split_pages(text))
    if not paged:
        page = None
    elif page is None:
        ps = pages_with(text, w)
        if len(ps) != 1:
            return {"error": (f"Give the page: '{w}' is on pages {', '.join(map(str, ps[:20]))}" if ps else
                              f"'{w}' isn't in the text of '{d.title}': quote it as read_document shows it, "
                              "without the [?] marks")}
        page = ps[0]
    if find_text(text, w, page) is None:
        ps = pages_with(text, w)
        return {"error": f"'{w}' isn't on page {page} of '{d.title}'" +
                (f"; it is on page {', '.join(map(str, ps[:20]))} (pages are the PDF's, as in read_document's "
                 "[page N] headers, not printed page numbers)" if ps else
                 ": quote it exactly as read_document shows it, without the [?] marks")}
    if len(lib.corrections(d.id)) >= MAX_OPEN:
        return {"error": f"'{d.title}' already has {MAX_OPEN} suggestions waiting for the owner"}
    cid, new = lib.add_correction(d.id, page, w, r, (note or "").strip()[:500], origin)
    return {"ok": True, "id": cid, "doc_id": d.id, "page": page,
            "message": ("Saved for the owner to accept or reject in RetroRAG's proofreading editor; the text stays "
                        "as it is until they do." if new else "That suggestion is already waiting for the owner.")}
