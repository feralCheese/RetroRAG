"""Review lists for clearing flagged OCR words in one go (see ..proofing): accepting words read clearly elsewhere in
the book, deleting marks on the page (dotted rules, stars, bullets) that OCR read as words, and fixing numbers read
with a letter in them ($D4l8 for $D418), and spellings read with look-alike letters (flpl_ for flp1_)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..proofing import CLEAR, MIN_CLEAR, Candidate
from . import theme

PREVIEW_W = 380

MODES = {
    "accept": dict(
        title="Accept words read clearly elsewhere", col="Read clearly", verb="Accept", noun="word",
        intro=f"These flagged words were read with {CLEAR}%+ confidence at least {MIN_CLEAR} times elsewhere in this "
              "book, and nothing that looks like them (l and 1, S and $, O and 0…) appears in it, so they're very "
              "likely right as read. Click a word to see it on the scan, untick any that look wrong, then accept the "
              "rest. Ctrl+Z undoes it."),
    "delete": dict(
        title="Delete marks read as words", col="Why", verb="Delete", noun="mark",
        intro="These flagged \"words\" are dots, dashes, rules, stars and bullets that OCR read as letters: their boxes "
              "on the scan are far too flat or short for text (or drawing-sized). Click one to see it on the scan, "
              "untick any that are real text, then delete the rest. A line left empty goes too. Ctrl+Z undoes it."),
    "fix": dict(
        title="Fix numbers read with letters", col="Fix to", verb="Fix", noun="number",
        intro="These addresses and numbers have a letter OCR read for a digit that looks like it: l or I for 1, O for "
              "0, S for 5 or $, G for 6 ($D4l8, $FFOB, SD020). Inside a number such a letter can only be a misread. "
              "Click one to see it on the scan, double-click its fix to change it, untick any that are right as "
              "they are, then fix the rest. Ctrl+Z undoes it."),
    "spell": dict(
        title="Fix spellings read with look-alike letters", col="Fix to", verb="Fix", noun="word",
        intro="These words and names are spelt here with a letter OCR mixes up with another (l, 1, i and I; O and 0; "
              "rn and m; a wide underscore read as two), where this book and the system's documents with exact text "
              "(digital PDFs, text and source files) spell them the other way: flpl_ for flp1_, COPY__O for COPY_O, "
              "Tooikit for Toolkit. Words you've already accepted are looked at too. Click one to see it on the scan, "
              "double-click its fix to change it, untick any that are right as they are, then fix the rest. Ctrl+Z "
              "undoes it."),
}


class ConfirmWordsDialog(QDialog):
    def __init__(self, parent, cands: list[Candidate], render, ocr_pages: dict, mode: str = "accept",
                 option: tuple | None = None):
        """render(page) -> PIL image of that page, or None; ocr_pages: the OCR record's pages (their pixel sizes);
        mode: "accept", "delete", "fix" or "spell"; option: (label, tooltip, checked, redo) for a checkbox above the
        list that changes what's in it: redo(checked) -> the candidates then."""
        super().__init__(parent)
        self.mode = mode
        self.m = MODES[mode]
        fixing = self.fixing = mode in ("fix", "spell")
        self.setWindowTitle(self.m["title"])
        self.cands = cands
        self._render = render
        self._pages = ocr_pages or {}
        self._imgs: dict = {}
        lay = QVBoxLayout(self)
        intro = QLabel(self.m["intro"])
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.option = None
        if option:
            label, tip, checked, self._redo = option
            self.option = QCheckBox(label)
            self.option.setToolTip(tip)
            self.option.setChecked(checked)
            self.option.toggled.connect(self._option_toggled)
            lay.addWidget(self.option)

        body = QHBoxLayout()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Word" if mode == "accept" else "Read as",
                                              "Times" if fixing else "Flagged", self.m["col"], "Lowest %"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   if fixing else QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            hh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self._fill(cands)
        body.addWidget(self.table, 1)

        right = QVBoxLayout()
        self.spots = QWidget()
        self.spots_lay = QVBoxLayout(self.spots)
        self.spots_lay.setContentsMargins(0, 0, 0, 0)
        self.spots_lay.setAlignment(Qt.AlignTop)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.spots)
        scroll.setMinimumWidth(PREVIEW_W + 30)
        right.addWidget(scroll, 1)
        body.addLayout(right)
        lay.addLayout(body, 1)

        row = QHBoxLayout()
        for text, state in (("Tick all", Qt.Checked), ("Untick all", Qt.Unchecked)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, s=state: self._tick_all(s))
            row.addWidget(b)
        row.addStretch(1)
        self.bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = self.bb.button(QDialogButtonBox.Ok)
        self.ok.setObjectName("primary")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        row.addWidget(self.bb)
        lay.addLayout(row)

        self.table.itemChanged.connect(lambda _it: self._update_ok())
        self.table.currentCellChanged.connect(lambda r, *_: self._show(r))
        self._update_ok()
        self.resize(900, 620)
        if cands:
            self.table.setCurrentCell(0, 0)

    def _fill(self, cands: list[Candidate]) -> None:
        mode, fixing = self.mode, self.fixing
        self.cands = cands
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        self.table.setRowCount(len(cands))
        for r, c in enumerate(cands):
            it = QTableWidgetItem(c.word)
            it.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it.setCheckState(Qt.Checked)
            it.setData(Qt.UserRole, r)
            it.setFont(theme.mono_font(10))
            self.table.setItem(r, 0, it)
            third = c.why if mode == "delete" else c.fix if fixing else c.clear
            lowest = c.lowest if not fixing or c.lowest < 100 else ""       # not flagged: read confidently
            for col, v in ((1, c.flagged), (2, third), (3, lowest)):
                x = QTableWidgetItem()
                x.setData(Qt.DisplayRole, v)
                x.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | (Qt.ItemIsEditable if fixing and col == 2
                                                                     else Qt.NoItemFlags))
                if fixing and col == 2:
                    x.setFont(theme.mono_font(10))
                    x.setToolTip("Double-click to change it")
                x.setTextAlignment((Qt.AlignLeft if isinstance(v, str) else Qt.AlignRight) | Qt.AlignVCenter)
                self.table.setItem(r, col, x)
        self.table.blockSignals(False)
        self.table.setSortingEnabled(True)
        self.table.sortItems(1, Qt.DescendingOrder)

    def _option_toggled(self, checked: bool) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._fill(self._redo(checked))
        finally:
            QApplication.restoreOverrideCursor()
        self._update_ok()
        if self.cands:
            self.table.setCurrentCell(0, 0)
            self._show(0)
        else:
            self._show(-1)

    # ------------------------------------------------------------------
    def _cand(self, row: int) -> Candidate | None:
        it = self.table.item(row, 0)
        return self.cands[it.data(Qt.UserRole)] if it is not None else None

    def words(self) -> set[str]:
        """The ticked words."""
        return {self._cand(r).word for r in range(self.table.rowCount())
                if self.table.item(r, 0).checkState() == Qt.Checked}

    def fixes(self) -> dict[str, str]:
        """For numbers to fix: what each ticked one should say (as edited)."""
        out = {}
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).checkState() == Qt.Checked:
                fix = (self.table.item(r, 2).text() or "").strip()
                if fix:
                    out[self._cand(r).word] = fix
        return out

    def _tick_all(self, state) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(state)
        self.table.blockSignals(False)
        self._update_ok()

    def _update_ok(self) -> None:
        ticked = [self._cand(r) for r in range(self.table.rowCount())
                  if self.table.item(r, 0).checkState() == Qt.Checked]
        n = sum(c.flagged for c in ticked)
        self.ok.setText(f"{self.m['verb']} {n:,} {self.m['noun']}{'s' if n != 1 else ''}")
        self.ok.setEnabled(n > 0)

    def _page(self, n: int):
        if n not in self._imgs:
            if len(self._imgs) > 6:
                self._imgs.pop(next(iter(self._imgs)))
            try:
                self._imgs[n] = self._render(n)
            except Exception:
                self._imgs[n] = None
        return self._imgs[n]

    def _show(self, row: int) -> None:
        while self.spots_lay.count():
            w = self.spots_lay.takeAt(0).widget()
            if w:
                w.hide()                 # gone at once, not when Qt gets round to deleting it
                w.deleteLater()
        c = self._cand(row)
        if c is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            shown = 0
            for page, box in c.spots:
                pm = self._crop(page, box)
                if pm is None:
                    continue
                cap = QLabel(f"Page {page}")
                cap.setObjectName("muted")
                self.spots_lay.addWidget(cap)
                pic = QLabel()
                pic.setPixmap(pm)
                self.spots_lay.addWidget(pic)
                shown += 1
        finally:
            QApplication.restoreOverrideCursor()
        pages = ", ".join(str(p) for p in c.pages[:12]) + ("…" if len(c.pages) > 12 else "")
        more = QLabel(("" if shown else "No picture of this on the scan.\n\n") +
                      ("Read like this" if self.fixing else "Flagged") +
                      f" {c.flagged} time{'s' if c.flagged != 1 else ''}"
                      + (f", on page{'s' if len(c.pages) != 1 else ''} {pages}" if pages else "") +
                      {"accept": f".\nRead clearly {c.clear} times elsewhere.",
                       "fix": f".\nIt becomes {self.table.item(row, 2).text()}.",
                       "spell": f".\nIt becomes {self.table.item(row, 2).text()}: {c.why}."}.get(
                          self.mode, f".\n{c.why[:1].upper()}{c.why[1:]}."))
        more.setWordWrap(True)
        self.spots_lay.addWidget(more)

    def _crop(self, page: int, box) -> QPixmap | None:
        """The word on the scan, with a little of the line around it, the word boxed."""
        img = self._page(page)
        pj = self._pages.get(str(page)) or {}
        if img is None or not pj.get("width") or not pj.get("height"):
            return None
        sx, sy = img.width / pj["width"], img.height / pj["height"]
        x0, y0, x1, y1 = box
        from ..ocr import reference_height                # a dotted rule's box is a sliver: size by the text
        h = max(1.0, (y1 - y0), reference_height([w for ln in pj.get("lines", []) for w in ln.get("words", [])], 70))
        cx0, cy0 = max(0, int((x0 - 5 * h) * sx)), max(0, int((y0 - 0.8 * h) * sy))
        cx1, cy1 = min(img.width, int((x1 + 5 * h) * sx)), min(img.height, int((y1 + 0.8 * h) * sy))
        if cx1 <= cx0 or cy1 <= cy0:
            return None
        crop = img.crop((cx0, cy0, cx1, cy1))
        crop = theme.phosphorize(crop) if theme.is_retro() else crop.convert("RGB")
        qimg = QImage(crop.tobytes("raw", "RGB"), crop.width, crop.height, crop.width * 3,
                      QImage.Format_RGB888).copy()
        f = min(3.0, PREVIEW_W / max(1, crop.width))
        pm = QPixmap.fromImage(qimg).scaled(max(1, int(crop.width * f)), max(1, int(crop.height * f)),
                                            Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(pm)
        col = QColor(theme.T["accent"]) if theme.is_retro() else QColor(255, 70, 0)
        p.setPen(QPen(col, 2))
        p.drawRect(QRectF((x0 * sx - cx0) * f - 3, (y0 * sy - cy0) * f - 3,
                          (x1 - x0) * sx * f + 6, (y1 - y0) * sy * f + 6))
        p.end()
        return pm
