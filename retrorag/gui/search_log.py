"""What the AI searched for (MCP and REST), and which searches found nothing useful: a list of what the library
is missing, or of words it uses differently ('trapdoor' vs 'expansion port')."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..search import LITTLE, found_little

COLS = ("Searched for", "System", "Times", "Last", "Found", "Best hit")


def groups(rows: list[dict]) -> list[dict]:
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


def _when(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


class SearchLogDialog(QDialog):
    try_search = Signal(str, str)        # query, system: run it in the Search test tab

    def __init__(self, parent, lib):
        super().__init__(parent)
        self.lib = lib
        self.setWindowTitle("The AI's searches")
        self.resize(860, 520)
        v = QVBoxLayout(self)
        intro = QLabel("What the AI searched the library for (through MCP or REST), newest first. A search that found "
                       f"nothing, or whose best hit has fewer than {int(LITTLE * 100)}% of the words searched for, "
                       "<b>found little</b>: a sign of a document to add, a system or alias to set, or OCR to fix. "
                       "Double-click one to try it in <b>Search test</b>.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        top = QHBoxLayout()
        self.only_little = QCheckBox("Only searches that found little")
        self.only_little.setChecked(True)
        self.only_little.toggled.connect(self.reload)
        top.addWidget(self.only_little)
        top.addStretch(1)
        self.keep = QCheckBox("Keep a log of the AI's searches")
        self.keep.setToolTip("The last 5,000 searches are kept in this library's database; nothing leaves this PC")
        self.keep.setChecked(bool(lib.settings.log_searches))
        self.keep.toggled.connect(self._set_keep)
        top.addWidget(self.keep)
        v.addLayout(top)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, len(COLS)):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._try)
        v.addWidget(self.table, 1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        v.addWidget(self.summary)
        row = QHBoxLayout()
        copy = QPushButton("Copy list")
        copy.clicked.connect(self.copy)
        clear = QPushButton("Clear log…")
        clear.clicked.connect(self.clear)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(copy)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        self.reload()

    def reload(self):
        allg = groups(self.lib.search_log())
        little = [g for g in allg if found_little(g)]
        self.shown = little if self.only_little.isChecked() else allg
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.shown))
        for r, g in enumerate(self.shown):
            where = g["system"] or ""
            if g["doc_id"]:
                d = self.lib.document(g["doc_id"])
                where = (where + " · " if where else "") + (f"in '{d.title}'" if d else f"in document {g['doc_id']}")
            found = "nothing" if not g["hits"] else f"{g['hits']} hit(s)"
            best = "" if g["coverage"] is None else f"{round(g['coverage'] * 100)}% of the words"
            for c, val in enumerate((g["query"], where, g["times"], _when(g["at"]), found, best)):
                it = QTableWidgetItem()
                it.setData(Qt.DisplayRole, val)
                if c == 0:
                    it.setToolTip(g["query"])
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        n = len(self.lib.search_log())
        self.summary.setText(f"{len(little)} of {len(allg)} different searches found little "
                             f"({n} searches logged)." if n else
                             "No searches logged yet." + ("" if self.lib.settings.log_searches else
                                                          " Logging is off."))

    def _row(self, r: int) -> dict | None:
        it = self.table.item(r, 0)
        if it is None:
            return None
        q = it.data(Qt.DisplayRole)
        return next((g for g in self.shown if g["query"] == q), None)

    def _try(self, r: int, _c: int):
        g = self._row(r)
        if g:
            self.try_search.emit(g["query"], g["system"] or "")

    def _set_keep(self, on: bool):
        self.lib.reload_settings()
        self.lib.settings.log_searches = on
        self.lib.settings.save(self.lib.root)
        self.reload()

    def copy(self):
        lines = ["\t".join(COLS)]
        for r in range(self.table.rowCount()):
            lines.append("\t".join(str(self.table.item(r, c).data(Qt.DisplayRole)) for c in range(len(COLS))))
        QApplication.clipboard().setText("\n".join(lines))

    def clear(self):
        if QMessageBox.question(self, "Clear log", "Forget every search the AI made?") == QMessageBox.Yes:
            self.lib.clear_search_log()
            self.reload()
