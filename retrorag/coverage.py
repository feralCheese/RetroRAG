"""What each system is missing: which kinds of documentation the library has for it, and which of the ones that
matter most it hasn't - a machine's user guide, programming reference, schematics, service manual and ROMs; a
peripheral's manual and schematics - plus the AI's searches about it that found little (search_log).

A system counts the documents search gives for it: its own, its family's (a variant's common documents) and its
variants' (for a family)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import NOTES_CATEGORY
from .library import Library

COLUMNS = [("User Guides & Manuals", "Manual"), ("Programming Reference", "Programming"), ("Schematics", "Schematics"),
           ("Service & Repair", "Service"), ("Firmware & ROMs", "ROMs"), ("Pinouts", "Pinouts"),
           ("Chip Datasheets", "Datasheets"), ("Photos", "Photos"), (NOTES_CATEGORY, "Notes"), ("Source", "Source")]
NEEDED = {"machine": ["User Guides & Manuals", "Programming Reference", "Schematics", "Service & Repair"],
          "peripheral": ["User Guides & Manuals", "Schematics"]}
# A document counts as what its title says it is, too: many libraries file everything under User Guides
_TITLE_KINDS = [
    ("Schematics", re.compile(r"schematic|circuit|wiring diagram|\.sch\b|board layout|\.brd\b|\bpcb\b", re.I)),
    ("Service & Repair", re.compile(r"service|repair|troubleshoot|fault ?finding|maintenance|diagnos|servicesm|"
                                    r"(?<![a-z])sm(?![a-z])|[a-z]SM\b", re.I)),
    ("Programming Reference", re.compile(r"programm|reference (?:guide|manual|book)|\bprm\b|PRM\b|technical "
                                         r"reference|mapping|rom (?:listing|disassembly)|adv ?ref|machine (?:code|"
                                         r"language)|assembl(?:y|er) language|quick ?ref|autodoc", re.I)),
    ("Pinouts", re.compile(r"pin-?outs?", re.I)),
    ("Chip Datasheets", re.compile(r"data ?sheet", re.I)),
]
SAY = {"User Guides & Manuals": "user guide", "Programming Reference": "programming reference",
       "Schematics": "schematics", "Service & Repair": "service manual", "Firmware & ROMs": "ROMs"}
PERIPHERAL_KINDS = {"Peripheral", "Expansion / add-on", "Second processor"}


@dataclass
class Row:
    system_id: int
    name: str
    depth: int                       # 0 = top level, 1 = a variant, ...
    kind: str                        # 'machine' or 'peripheral'
    own: dict[str, int] = field(default_factory=dict)       # category -> documents of this system
    total: dict[str, int] = field(default_factory=dict)     # ... with its family's and variants'
    found_little: int = 0            # the AI's searches about it that found little

    @property
    def missing(self) -> list[str]:
        return [c for c in NEEDED[self.kind] if not self.total.get(c)]

    def todo(self) -> str:
        m = [SAY.get(c, c) for c in self.missing]
        if not m:
            return ""
        lst = m[0] if len(m) == 1 else ", ".join(m[:-1]) + " or " + m[-1]
        return f"{self.name}: no {lst}" + (f" ({self.found_little} of the AI's searches found little)"
                                            if self.found_little else "")


def rows(lib: Library) -> list[Row]:
    """Every system, in tree order (families, then their variants indented), with what it has."""
    systems = lib.systems()
    by_parent: dict = {}
    for s in systems:
        by_parent.setdefault(s.parent_id, []).append(s)
    counts: dict[int, dict[str, int]] = {}
    for r in lib.conn().execute("SELECT system_id, category, title, kind FROM documents"):
        c = counts.setdefault(r[0], {})
        kinds = {r[1]} | {cat for cat, rx in _TITLE_KINDS if r[3] != "code" and rx.search(r[2] or "")}
        for cat in kinds:
            c[cat] = c.get(cat, 0) + 1
    little = _found_little_by_system(lib)
    hosted = {r[0] for r in lib.conn().execute("SELECT DISTINCT system_id FROM system_hosts")}
    out: list[Row] = []

    def walk(parent, depth, seen):
        for s in sorted(by_parent.get(parent, []), key=lambda x: x.name.lower()):
            if s.id in seen:
                continue
            seen.add(s.id)
            periph = s.kind in PERIPHERAL_KINDS or s.id in hosted or any(a.id in hosted for a in lib.ancestors(s.id))
            total: dict[str, int] = {}
            for sid in lib.system_scope(s.id):
                for cat, n in counts.get(sid, {}).items():
                    total[cat] = total.get(cat, 0) + n
            out.append(Row(s.id, s.name, depth, "peripheral" if periph else "machine", dict(counts.get(s.id, {})),
                           total, little.get(s.id, 0)))
            walk(s.id, depth + 1, seen)
    walk(None, 0, set())
    return out


def _found_little_by_system(lib: Library) -> dict[int, int]:
    from .search import found_little, search_groups
    out: dict[int, int] = {}
    cache: dict[str, int | None] = {}
    for g in search_groups(lib.search_log(5000)):
        name = (g.get("system") or "").strip()
        if not name or not found_little(g):
            continue
        if name not in cache:
            s = lib.find_system(name)
            cache[name] = s.id if s else None
        if cache[name]:
            out[cache[name]] = out.get(cache[name], 0) + 1
    return out


def todo_list(rs: list[Row]) -> str:
    """'Acorn Electron: no user guide, programming reference, schematics, service manual or ROMs' per system."""
    return "\n".join(t for t in (r.todo() for r in rs) if t)


def summary(rs: list[Row]) -> tuple[int, int]:
    """(systems missing something that matters, systems)."""
    return sum(bool(r.missing) for r in rs), len(rs)
