"""What each system is missing (coverage.py): a grid of systems and kinds of documentation, the gaps that matter
marked, and a to-do list to copy."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import coverage as C
from . import theme


class CoverageDialog(QDialog):
    show_system = Signal(int)
    show_searches = Signal()

    def __init__(self, parent, lib):
        super().__init__(parent)
        self.lib = lib
        self.setWindowTitle("What's missing")
        self.resize(1040, 560)
        v = QVBoxLayout(self)
        need_m = ", ".join(C.SAY[c] for c in C.NEEDED["machine"])
        intro = QLabel("What the library has for each system, counting its family's and its variants' documents as "
                       f"search does. A <b>–</b> in red is a gap that matters: for a machine its {need_m}; for a "
                       "peripheral its manual and schematics. <b>AI found little</b> counts the AI's searches about "
                       "it that found little. Double-click a system to go to it.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        top = QHBoxLayout()
        self.only_gaps = QCheckBox("Only systems with gaps")
        self.only_gaps.toggled.connect(self.reload)
        top.addWidget(self.only_gaps)
        top.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        top.addWidget(self.summary)
        v.addLayout(top)
        cols = ["System"] + [short for _, short in C.COLUMNS] + ["AI found little"]
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(cols)):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        for i, (cat, _) in enumerate(C.COLUMNS, 1):
            self.table.horizontalHeaderItem(i).setToolTip(cat)
        self.table.cellDoubleClicked.connect(self._open)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        b = QPushButton("Copy to-do list")
        b.setToolTip("One line per system with a gap: 'Acorn Electron: no user guide, schematics or ROMs'")
        b.clicked.connect(self.copy)
        row.addWidget(b)
        b = QPushButton("The AI's searches…")
        b.clicked.connect(self.show_searches.emit)
        row.addWidget(b)
        row.addStretch(1)
        b = QPushButton("Close")
        b.clicked.connect(self.close)
        row.addWidget(b)
        v.addLayout(row)
        self.reload()

    def reload(self):
        self.rows = C.rows(self.lib)
        shown = [r for r in self.rows if r.missing or not self.only_gaps.isChecked()]
        self.shown = shown
        warn = QColor(theme.T.get("warn", "#c0392b"))
        muted = QColor(theme.T.get("muted", "#888888"))
        self.table.setRowCount(len(shown))
        for i, r in enumerate(shown):
            it = QTableWidgetItem(("    " * r.depth) + r.name + ("  (peripheral)" if r.kind == "peripheral" else ""))
            it.setToolTip(r.todo() or "Has the documentation that matters most")
            self.table.setItem(i, 0, it)
            for j, (cat, _) in enumerate(C.COLUMNS, 1):
                own, tot = r.own.get(cat, 0), r.total.get(cat, 0)
                if tot:
                    cell = QTableWidgetItem(str(tot))
                    cell.setToolTip(f"{own} here" + (f", {tot - own} in its family or variants" if tot - own else ""))
                    if not own:
                        cell.setForeground(QBrush(muted))
                elif cat in C.NEEDED[r.kind]:
                    cell = QTableWidgetItem("–")
                    cell.setForeground(QBrush(warn))
                    cell.setToolTip(f"No {C.SAY.get(cat, cat)}")
                else:
                    cell = QTableWidgetItem("")
                cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, cell)
            n = QTableWidgetItem(str(r.found_little) if r.found_little else "")
            n.setTextAlignment(Qt.AlignCenter)
            if r.found_little:
                n.setForeground(QBrush(warn))
            self.table.setItem(i, len(C.COLUMNS) + 1, n)
        gaps, total = C.summary(self.rows)
        self.summary.setText(f"{gaps} of {total} systems are missing something that matters")

    def _open(self, r: int, _c: int):
        if 0 <= r < len(self.shown):
            self.show_system.emit(self.shown[r].system_id)

    def copy(self):
        QApplication.clipboard().setText(C.todo_list(self.rows))
