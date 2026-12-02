"""Combine page images into one PDF: choose the order, the title and what happens to the pictures."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton,
                               QVBoxLayout, QWidget)

from ..combine import natural_key, suggested_title

ORIGINALS = (("remove", "Remove the pictures from the library, keep their files"),
             ("delete", "Remove the pictures and delete their files (the PDF has every page)"),
             ("keep", "Keep the pictures in the library as well"))


class CombineDialog(QDialog):
    def __init__(self, parent, lib, ids: list[int]):
        super().__init__(parent)
        self.lib = lib
        docs = sorted((d for d in (lib.document(i) for i in ids) if d and d.kind == "image"),
                      key=lambda d: natural_key(Path(d.path).name))
        self.setWindowTitle("Combine pictures into one PDF")
        self.resize(720, 560)
        v = QVBoxLayout(self)
        intro = QLabel(f"Make these {len(docs)} pictures one PDF document, a page each, in this order - for a book "
                       "or manual scanned as separate images. It's OCR'd, proofread and searched as one book, and the "
                       "AI cites its pages. Text already OCR'd or proofread for a picture comes along.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        form = QFormLayout()
        self.title = QLineEdit(suggested_title(lib, [d.id for d in docs]))
        form.addRow("Title:", self.title)
        v.addLayout(form)
        mid = QHBoxLayout()
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        for d in docs:
            it = QListWidgetItem(f"{Path(d.path).name}   ({d.title})")
            it.setData(Qt.UserRole, d.id)
            self.list.addItem(it)
        left.addWidget(QLabel("Page order (drag, or use the buttons):"))
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, step in (("Up", -1), ("Down", 1)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, s=step: self._move(s))
            row.addWidget(b)
        b = QPushButton("Sort by name")
        b.setToolTip("p2 before p10")
        b.clicked.connect(self._sort)
        row.addWidget(b)
        row.addStretch(1)
        left.addLayout(row)
        mid.addLayout(left, 3)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(220, 300)
        self.preview.setObjectName("callout")
        mid.addWidget(self.preview, 2)
        v.addLayout(mid, 1)
        v.addWidget(QLabel("Afterwards:"))
        self.group = QButtonGroup(self)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 0, 0, 0)
        for i, (key, text) in enumerate(ORIGINALS):
            rb = QRadioButton(text)
            rb.setProperty("key", key)
            rb.setChecked(i == 0)
            self.group.addButton(rb)
            bl.addWidget(rb)
        v.addWidget(box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText(f"Combine {len(docs)} pictures")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.list.currentRowChanged.connect(self._show)
        if docs:
            self.list.setCurrentRow(0)

    def _move(self, step: int):
        r = self.list.currentRow()
        if r < 0 or not 0 <= r + step < self.list.count():
            return
        it = self.list.takeItem(r)
        self.list.insertItem(r + step, it)
        self.list.setCurrentRow(r + step)

    def _sort(self):
        items = [self.list.takeItem(0) for _ in range(self.list.count())]
        for it in sorted(items, key=lambda it: natural_key(it.text())):
            self.list.addItem(it)
        self.list.setCurrentRow(0)

    def _show(self, row: int):
        it = self.list.item(row)
        if it is None:
            self.preview.clear()
            return
        from ..ocr import render_page
        try:
            img = render_page(self.lib, self.lib.document(it.data(Qt.UserRole)), 1)
        except Exception:
            img = None
        if img is None:
            self.preview.setText("(can't show this picture)")
            return
        img.thumbnail((440, 600))
        img = img.convert("RGB")
        q = QImage(img.tobytes("raw", "RGB"), img.width, img.height, img.width * 3, QImage.Format_RGB888).copy()
        pm = QPixmap.fromImage(q).scaled(self.preview.width() - 8, self.preview.height() - 8, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation)
        self.preview.setPixmap(pm)

    def values(self) -> dict:
        return {"ids": [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())],
                "title": self.title.text().strip() or "Combined pages",
                "originals": self.group.checkedButton().property("key")}
