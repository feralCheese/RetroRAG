"""Fixes an AI suggested for a document's text (MCP suggest_correction): see each in the text and on the scan,
then accept or reject it. Accepting changes the editor's text (Save keeps it, Ctrl+Z undoes it); rejecting is
remembered straight away, so the AI's suggestion doesn't come back."""
from __future__ import annotations

from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

COLS = ("Page", "Reads now", "Suggested", "Why")


class FixesDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.ed = editor
        self.setWindowTitle(f"Fixes suggested by an AI - {editor.doc.title}")
        self.resize(780, 380)
        v = QVBoxLayout(self)
        intro = QLabel("An AI reading this document suggested these fixes, usually after checking the scan. Click "
                       "one to see it in the text and on the page. <b>Accept</b> makes the change (Save keeps it), "
                       "<b>Reject</b> drops the suggestion.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for i in (1, 2):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, 200)
        h.setStretchLastSection(True)
        v.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        row = QHBoxLayout()
        self.b_accept = QPushButton("Accept")
        self.b_reject = QPushButton("Reject")
        self.b_all = QPushButton("Accept all")
        close = QPushButton("Close")
        self.b_accept.clicked.connect(self.accept_current)
        self.b_reject.clicked.connect(self.reject_current)
        self.b_all.clicked.connect(self.accept_all)
        close.clicked.connect(self.close)
        for b in (self.b_accept, self.b_reject, self.b_all):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        if not editor.editable:
            for b in (self.b_accept, self.b_all):
                b.setEnabled(False)
                b.setToolTip("This text is the original file, read-only here")
        self.table.currentCellChanged.connect(lambda r, *_: self._show(r))
        self.reload()

    def reload(self):
        self.items = self.ed.open_fixes()
        self.table.setRowCount(len(self.items))
        for r, c in enumerate(self.items):
            for col, val in enumerate((c["page"] if c["page"] is not None else "", c["wrong"], c["right"], c["note"])):
                it = QTableWidgetItem(str(val))
                it.setToolTip(str(val))
                self.table.setItem(r, col, it)
        if self.items:
            self.table.selectRow(0)
            self._show(0)
        else:
            self.status.setText("No suggestions waiting.")
        self.b_reject.setEnabled(bool(self.items))
        if self.ed.editable:
            self.b_accept.setEnabled(bool(self.items))
            self.b_all.setEnabled(bool(self.items))

    def _current(self):
        r = self.table.currentRow()
        return self.items[r] if 0 <= r < len(self.items) else None

    def _show(self, row: int):
        if not 0 <= row < len(self.items):
            return
        c = self.items[row]
        found = self.ed.show_fix(c)
        self.status.setText("" if found else "Not in the text any more (it has been changed since): Reject drops "
                                             "the suggestion.")
        if self.ed.editable:
            self.b_accept.setEnabled(found)

    def accept_current(self):
        c = self._current()
        if c and self.ed.apply_fix(c):
            r = self.table.currentRow()
            self.reload()
            if self.items:
                self.table.selectRow(min(r, len(self.items) - 1))

    def reject_current(self):
        c = self._current()
        if c:
            r = self.table.currentRow()
            self.ed.reject_fix(c)
            self.reload()
            if self.items:
                self.table.selectRow(min(r, len(self.items) - 1))

    def accept_all(self):
        done = sum(self.ed.apply_fix(c) for c in list(self.items))
        self.reload()
        left = len(self.items)
        self.status.setText(f"Accepted {done} - Save to keep the changes." +
                            (f" {left} couldn't be found in the text any more." if left else ""))
