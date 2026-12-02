"""Tidy titles: documents named after their files, or sharing one title, with better titles to choose from
(titles.py). Each suggestion can be changed or typed over; only ticked rows are applied."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import titles as T

COLS = ("", "Title now", "New title", "From", "System", "Why")


class TitlesDialog(QDialog):
    show_doc = Signal(int)
    applied = Signal(int)            # how many titles changed

    def __init__(self, parent, lib, suggestions: list[T.Suggestion]):
        super().__init__(parent)
        self.lib = lib
        self.sugs = suggestions
        self.setWindowTitle("Tidy titles")
        self.resize(1100, 600)
        v = QVBoxLayout(self)
        intro = QLabel("A document's title is what search results show and what the AI cites. These read like file "
                       "names, or share one title with other documents. Each has a suggestion from the PDF's own "
                       "title, the largest text on its first page, the page's heading, or the file name made "
                       "readable. Pick another from the list or type your own, untick any to leave, then "
                       "<b>Apply</b>. Double-click a title to see the document.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.table = QTableWidget(len(suggestions), len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        for c in (3, 4, 5):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.setColumnWidth(1, 260)
        self.combos: list[QComboBox] = []
        for r, s in enumerate(suggestions):
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            tick.setCheckState(Qt.Checked)
            self.table.setItem(r, 0, tick)
            now = QTableWidgetItem(s.title)
            now.setToolTip(s.title)
            self.table.setItem(r, 1, now)
            cb = QComboBox()
            cb.setEditable(True)
            for t, k in s.options:
                cb.addItem(t, k)
            cb.setToolTip("\n".join(f"{t}   ({T.source_text(k)})" for t, k in s.options))
            cb.currentIndexChanged.connect(lambda _i, row=r: self._from(row))
            cb.editTextChanged.connect(lambda _t, row=r: self._from(row))
            self.combos.append(cb)
            self.table.setCellWidget(r, 2, cb)
            self.table.setItem(r, 3, QTableWidgetItem(""))
            self.table.setItem(r, 4, QTableWidgetItem(s.system))
            self.table.setItem(r, 5, QTableWidgetItem(s.reason))
            self._from(r)
        self.table.cellDoubleClicked.connect(self._show)
        self.table.itemChanged.connect(lambda _it: self._count())
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        b = QPushButton("Tick all")
        b.clicked.connect(lambda: self._tick_all(True))
        row.addWidget(b)
        b = QPushButton("Untick all")
        b.clicked.connect(lambda: self._tick_all(False))
        row.addWidget(b)
        row.addStretch(1)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.apply)
        row.addWidget(self.apply_btn)
        b = QPushButton("Close")
        b.clicked.connect(self.close)
        row.addWidget(b)
        v.addLayout(row)
        self._count()

    def _from(self, r: int):
        cb = self.combos[r]
        text = cb.currentText().strip()
        k = next((cb.itemData(i) for i in range(cb.count()) if cb.itemText(i) == text), None)
        it = self.table.item(r, 3)
        if it is not None:
            it.setText(T.source_text(k).replace("the ", "", 1) if k else "typed")

    def _tick_all(self, on: bool):
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def ticked(self) -> dict[int, str]:
        return {self.sugs[r].doc_id: self.combos[r].currentText().strip() for r in range(self.table.rowCount())
                if self.table.item(r, 0).checkState() == Qt.Checked and self.combos[r].currentText().strip()}

    def _count(self):
        n = sum(self.table.item(r, 0).checkState() == Qt.Checked for r in range(self.table.rowCount())
                if self.table.item(r, 0) is not None)
        self.apply_btn.setText(f"Apply {n} title{'s' if n != 1 else ''}")
        self.apply_btn.setEnabled(n > 0)

    def _show(self, r: int, c: int):
        if c in (1, 4, 5):
            self.show_doc.emit(self.sugs[r].doc_id)

    def apply(self):
        n = T.apply(self.lib, self.ticked())
        self.applied.emit(n)
        self.accept()
