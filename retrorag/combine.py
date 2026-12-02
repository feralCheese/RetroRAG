"""Combine page images into one PDF document: a book scanned as p00.gif ... p72.gif becomes one document that's
OCR'd, proofread, searched and cited as a book (with page numbers), instead of 73 separate pictures.

Each image (each frame of a multi-page TIFF or GIF) becomes a page, turned the way it was set in RetroRAG. Text
that was already OCR'd or proofread for an image comes along, word boxes and all, so no work is lost; pages
without it are left for OCR."""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable

from .library import Library, safe_filename


class CombineError(Exception):
    pass


def natural_key(s: str):
    """p2 before p10: numbers in a name sort by value."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def suggested_title(lib: Library, ids: list[int]) -> str:
    """A title for the combined document: the folder the images are in ('manual' -> 'Manual'), else what their
    names have in common, else the first one's title."""
    docs = [d for d in (lib.document(i) for i in ids) if d]
    if not docs:
        return "Combined pages"
    folders = {d.group_path for d in docs}
    if len(folders) == 1 and next(iter(folders)):
        name = next(iter(folders)).rstrip("/").rsplit("/", 1)[-1]
    else:
        names = [Path(d.path).stem for d in docs]
        import os
        name = os.path.commonprefix(names).rstrip(" _-0123456789") or docs[0].title
    name = re.sub(r"[_]+", " ", name).strip()
    return name[:1].upper() + name[1:] if name else "Combined pages"


def _dpi(im) -> float:
    """The scan's resolution if the file says, else a guess that makes the long side about 11 inches."""
    d = im.info.get("dpi")
    try:
        x = float(d[0] if isinstance(d, (tuple, list)) else d)
        if 50 <= x <= 1200:
            return x
    except (TypeError, ValueError, IndexError):
        pass
    return max(72.0, max(im.size) / 11.0)


def _png(im) -> bytes:
    """The frame as PNG (lossless; a 2-colour or palette scan stays small)."""
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        from PIL import Image
        bg = Image.new("RGB", im.size, "white")
        rgba = im.convert("RGBA")
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    elif im.mode not in ("1", "L", "P", "RGB"):
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def build_pdf(lib: Library, ids: list[int], dest: Path, progress=None) -> list[tuple[int, int]]:
    """Write a PDF with the images' pages in this order. Returns, for each PDF page, (document id, its page)."""
    import pymupdf
    from PIL import Image
    from .ocr import page_rotations, upright
    pdf = pymupdf.open()
    origin: list[tuple[int, int]] = []
    try:
        for i, did in enumerate(ids):
            d = lib.document(did)
            if progress:
                progress(i, len(ids), d.title)
            turns = page_rotations(lib, d)
            src = lib.abspath(d.path)
            with Image.open(src) as im:
                for f in range(getattr(im, "n_frames", 1)):
                    im.seek(f)
                    frame = upright(im.copy(), turns.get(f + 1, 0))
                    dpi = _dpi(im)
                    w, h = frame.size[0] * 72 / dpi, frame.size[1] * 72 / dpi
                    page = pdf.new_page(width=w, height=h)
                    if im.format == "JPEG" and not turns.get(f + 1):
                        page.insert_image(page.rect, filename=str(src))        # as it is: no recompression
                    else:
                        page.insert_image(page.rect, stream=_png(frame))
                    origin.append((did, f + 1))
        if not origin:
            raise CombineError("No pages to combine")
        pdf.save(dest, garbage=3, deflate=True)
    finally:
        pdf.close()
    return origin


def combine_images(lib: Library, ids: list[int], title: str, originals: str = "keep",
                   progress=None, log: Callable[[str], None] = print) -> int:
    """Combine image documents, in this order, into one PDF document in the first one's system, category and
    folder. originals: 'keep', 'remove' (from the library; files stay) or 'delete' (files too).
    Returns the new document's id."""
    from .ingest import add_file
    from .ocr import load_ocr_json
    from .textutil import NEEDS_OCR, count_markers, join_pages, split_pages
    from .library import now_iso
    docs = [lib.document(i) for i in ids]
    if any(d is None for d in docs):
        raise CombineError("A document to combine is no longer in the library")
    if len(docs) < 2:
        raise CombineError("Choose at least two pictures to combine")
    if any(d.kind != "image" for d in docs):
        raise CombineError("Only pictures (page images) can be combined: "
                           + ", ".join(d.title for d in docs if d.kind != "image"))
    first = docs[0]
    system = lib.system(first.system_id)
    folders = {d.group_path for d in docs}
    group = first.group_path if len(folders) == 1 else ""
    tmp = Path(tempfile.mkdtemp(prefix="rr-combine-"))
    try:
        dest = tmp / (safe_filename(title or "Combined pages") + ".pdf")
        origin = build_pdf(lib, ids, dest, progress)
        new_id = add_file(lib, system, first.category, dest, group_path=group, title=title or dest.stem, log=log)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not new_id:
        raise CombineError("The combined PDF couldn't be added (an identical file is in the library already?)")
    new = lib.document(new_id)

    # text already OCR'd or proofread for the images comes along with its word boxes
    texts, carried, reviewed = {}, 0, True
    js = {"pages": {}}
    for d in docs:
        if d.text_status in ("ocr", "reviewed") and d.text_path:
            raw = lib.read_text(d)
            byn = {n: b for n, b in split_pages(raw) if n is not None}
            if not byn:                                   # text without page markers: it's the one page
                body = re.sub(r"\A\s*# .*\n", "", raw).strip()
                byn = {1: body} if body else {}
            texts[d.id] = (byn, load_ocr_json(lib, d))
    if texts:
        pages = []
        for k, (did, p) in enumerate(origin, 1):
            got = texts.get(did)
            body = got[0].get(p) if got else None
            if body is not None and "<!-- no text layer" not in body:
                pages.append((k, body.strip("\n")))
                pj = dict(got[1].get("pages", {}).get(str(p)) or {})
                if pj:
                    pj.pop("rotate", None)            # the page is stored turned the right way up now
                    js["pages"][str(k)] = pj
                    for key in ("threshold", "engine"):
                        if key in got[1]:
                            js.setdefault(key, got[1][key])
                carried += 1
                reviewed = reviewed and lib.document(did).text_status == "reviewed"
            else:
                pages.append((k, NEEDS_OCR))
                reviewed = False
        md = f"# {new.title}\n\n" + join_pages(pages)
        md_path = lib.derived_md_path(new)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md, "utf-8")
        js["updated"] = now_iso()
        lib.ocr_json_path(new).write_text(json.dumps(js, separators=(",", ":")), "utf-8")
        still = carried < len(origin)
        lib.update_document(new_id, text_path=lib.relpath(md_path), needs_ocr=int(still),
                            text_status="reviewed" if reviewed and not still else "ocr",
                            flagged=count_markers(md), text_updated=now_iso())
        log(f"Brought the OCR text of {carried} page(s) along" + (f"; {len(origin) - carried} still need OCR."
                                                                  if still else "."))
    if originals in ("remove", "delete"):
        for d in docs:
            lib.delete_document(d.id, delete_files=originals == "delete")
    log(f"Combined {len(docs)} picture(s) into '{new.title}' ({len(origin)} pages)"
        + {"keep": "", "remove": "; the pictures were removed from the library (their files are still there)",
           "delete": "; the pictures and their files were removed"}[originals] + ".")
    return new_id
