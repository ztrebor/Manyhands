"""What code can say about a finished table without any model: how many of each kind, sums, highest and lowest.

Most questions about a list are answered by one of these lines. The model only has to find the right
one and word it, and code can see whether the numbers it uses really stand here.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..amounts import find_dates, write

Row = Dict[str, Any]
MOST_LINES = 70


@dataclass
class Fact:
    name: str                         # "Sum of total", "mood = negative"
    value: Any                        # a number, or the names of items
    more: str = ""                    # "(items 2, 4)"
    row: Tuple[Tuple[str, str], ...] = ()      # what was judged about the row this value comes from: (("name", "Stefan"),)

    @property
    def about(self) -> List[Tuple[str, str]]:
        """The columns and words this line speaks of: "Sum of km for name = Wren" is about ("name", "Wren")."""
        return re.findall(r"(\w+) = (.*?)(?= and \w+ = |$)", self.name)

    def line(self, like: str = "") -> str:
        value = write(self.value, like) if isinstance(self.value, (int, float)) else str(self.value)
        return f"{self.name}: {value}{f' {self.more}' if self.more else ''}"


def overview(rows: Sequence[Row], groups: Sequence[str], sums: Sequence[str], label: str = "item", like: str = "",
             words: Optional[Dict[str, List[str]]] = None, days: Sequence[str] = ()) -> List[Fact]:
    """`groups`: columns with a few words that repeat. `sums`: columns with numbers. `label`: the column that names a row.

    `words`: the columns that were judged, with the words there were to choose from: one that no item got is told as 0.
    `days`: columns with dates.
    """
    words = words or {}
    out = [Fact("Number of items", len(rows))]
    parts: List[Tuple[str, List[Row]]] = []                  # the rows for which one or two judged things are true

    def names(some: Sequence[Row]) -> str:
        shown = [_called(r.get(label)) for r in some]
        return "" if not any(shown) or len(shown) > 40 else f"({', '.join(s[:40] for s in shown)})"

    def best(name: str, value: Any, some: Sequence[Row]) -> Fact:
        """The highest, lowest, first or last one, with the name of its row and what was judged about it."""
        row = tuple(dict.fromkeys((g, _word(r.get(g))) for r in some for g in groups))
        name_ = _called(some[0].get(label))[:40]
        own = ", ".join([name_] * (name_ not in ("", value)) + [f"{g} = {w}" for g, w in row if f"{g} = {w}" not in name])
        return Fact(name, value, (f"({own})" if own else "") if len(some) == 1 else names(some) if len(some) <= 5 else "", row)
    for g in groups:
        for word in list(dict.fromkeys(_words(rows, g) + words.get(g, []))):
            some = [r for r in rows if _word(r.get(g)) == word]
            out.append(Fact(f"{g} = {word}", len(some), names(some) if some else ""))
            if g in words:
                parts.append((f"{g} = {word}", some))
    judged = [g for g in groups if g in words]
    if 2 <= len(judged) <= 3 and all(len(_words(rows, g)) <= 4 for g in judged):
        for g, h in itertools.combinations(judged, 2):       # "has a licence and speaks German"
            for a, b in itertools.product(_words(rows, g), _words(rows, h)):
                some = [r for r in rows if _word(r.get(g)) == a and _word(r.get(h)) == b]
                if some or a == b == "yes":
                    out.append(Fact(f"{g} = {a} and {h} = {b}", len(some), names(some) if some else ""))
                    parts.append((out[-1].name, some))
    if len(judged) < 2 and not any(set(words[g]) == {"yes", "no"} for g in judged):
        parts = []                                           # sorted into kinds, not checked for conditions: the best of each kind would only be more lines
    for d in days:
        for tail, some in [("", list(rows))] + [(f" for {name}", some) for name, some in parts]:
            there = [(day_of(r.get(d)), r) for r in some if day_of(r.get(d))]
            for how, pick in (("Earliest", min), ("Latest", max)) if len(there) > (1 if tail else 2) else ():
                top = pick(day for day, _ in there)
                which_ = [r for day, r in there if day == top]
                out.append(best(f"{how} {d}{tail}", which_[0][d], which_))
    for s in sums:
        units = list(dict.fromkeys(r.get(f"{s}_unit") or "" for r in rows if _number(r.get(s)) is not None))
        for unit in units:
            some = [r for r in rows if _number(r.get(s)) is not None and (r.get(f"{s}_unit") or "") == unit]
            of = f"{s} in {unit}" if len(units) > 1 and unit else s
            out.append(Fact(f"Sum of {of}", _sum(some, s)))
            if len(some) < len(rows):
                out.append(Fact(f"Items with a {of}", len(some)))
            if len(some) < 2:
                continue
            out.append(Fact(f"Average of {of}", _sum(some, s) / len(some)))
            for tail, part in [("", some)] + [(f" for {name}", [r for r in part if _number(r.get(s)) is not None and (r.get(f"{s}_unit") or "") == unit]) for name, part in parts]:
                for how, pick in (("Highest", max), ("Lowest", min)) if len(part) > (1 if tail else 0) else ():
                    top = pick(r[s] for r in part)
                    out.append(best(f"{how} {of}{tail}", top, [r for r in part if r[s] == top]))
            for g in groups:
                added = {word: _sum(part, s) for word in _words(rows, g) for part in [[r for r in some if _word(r.get(g)) == word]] if part}
                out += [Fact(f"Sum of {of} for {g} = {word}", value) for word, value in added.items()]
                top = max(added.values(), default=0)
                first = [word for word, value in added.items() if value == top]
                if 2 <= len(added) <= 12 and len(first) < len(added) and not added.keys() <= {"yes", "no"}:
                    out.append(Fact(f"Highest sum of {of}", top, f"({', '.join(f'{g} = {word}' for word in first)})", tuple((g, word) for word in first)))
    for less in ("Average", "Lowest"):                       # what is asked for least goes first when there are too many lines
        out = [f for f in out if len(out) <= MOST_LINES or not f.name.startswith(less)]
    return out[:MOST_LINES]


def group_columns(rows: Sequence[Row], among: Optional[Sequence[str]] = None) -> List[str]:
    """Text columns whose words repeat: shops, categories, months."""
    out = []
    for name in among if among is not None else list(rows[0]) if rows else []:
        values = [r.get(name) for r in rows]
        if any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values) or str(name).endswith("_unit"):
            continue
        kinds = {_word(v) for v in values}
        if 1 < len(kinds) <= 15 and len(kinds) <= 0.7 * len(rows) and all(len(k) <= 60 for k in kinds):
            out.append(name)
    return out


def number_columns(rows: Sequence[Row]) -> List[str]:
    """Columns that can be added up. A column that only repeats another one is left out."""
    out: List[str] = []
    for n in (rows[0] if rows else {}):
        if n != "item" and any(_number(r.get(n)) is not None for r in rows) and all(r.get(n) is None or _number(r.get(n)) is not None for r in rows) \
                and not any(all(r.get(n) == r.get(o) for r in rows) for o in out):
            out.append(n)
    return out


def number_of_row(rows: Sequence[Row], among: Sequence[str]) -> str:
    """The column that holds the numbers of receipts, orders or flats: it names a row, and nobody wants its sum.

    Whole numbers of three digits and more, all different and all of the same length, beside a column of real amounts.
    """
    def names_rows(column: str) -> bool:
        values = [r.get(column) for r in rows if r.get(column) is not None]
        return len(values) >= max(5, 0.8 * len(rows)) and len(set(values)) == len(values) and not any(r.get(f"{column}_unit") for r in rows) and \
            all(v == int(v) and v >= 100 for v in values) and len({len(str(int(v))) for v in values}) == 1
    found = [c for c in among if names_rows(c)]
    others = [c for c in among if c not in found and any(r[c] != int(r[c]) for r in rows if r.get(c) is not None)]
    return found[0] if len(found) == 1 and others else ""


def without_minus(rows: Sequence[Row], among: Sequence[str]) -> List[str]:
    """Columns in which every amount has a minus, like the payments of an account: "I spent 80", not "I spent -80"."""
    return [c for c in among if all(r.get(c) is None or r[c] <= 0 for r in rows) and any(r.get(c) for r in rows)]


def which(value: Any, facts: Sequence[Fact]) -> Optional[Fact]:
    """The line of the overview that says the same number. It tells a person what a program has calculated."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    same = [f for f in facts if isinstance(f.value, (int, float)) and abs(f.value - value) < 0.005 and not f.name.startswith("Highest sum of ")]      # that one repeats a sum
    return same[0] if len({re.sub(r" (for|=) .*", "", f.name) for f in same}) == 1 else None


def day_of(value: Any) -> Optional[Tuple[int, int, int]]:
    """A cell that is one date and nothing else, so that it can be compared with others: (year or 0, month, day)."""
    found = find_dates(value) if isinstance(value, str) else []
    ways = found[0][1] if len(found) == 1 and len(found[0][0].strip(" .")) == len(value.strip(" .")) else set()
    year, month, day = next(iter(ways)) if len(ways) == 1 else (None, None, None)
    return (year or 0, month, day) if month and day else None


def day_columns(rows: Sequence[Row], among: Sequence[str]) -> List[str]:
    """Columns of dates that can be put in order: all of them with the year, or all without it and not over the turn of a year."""
    out = []
    for name in among:
        there = [day_of(r.get(name)) for r in rows if r.get(name) not in (None, "")]
        known = [d for d in there if d]
        months = {m for _, m, _ in known}
        if len(known) >= max(2, 0.8 * len(rows)) and len(known) == len(there) and len(set(known)) > 1 and len({bool(y) for y, _, _ in known}) == 1 \
                and (known[0][0] or not (months & {11, 12} and months & {1, 2})):
            out.append(name)
    return out


def _called(value: Any) -> str:
    """The name of a row: receipt 9150 and not 9150.0."""
    return "" if value is None else str(int(value)) if isinstance(value, float) and value == int(value) else str(value)


def _words(rows: Sequence[Row], column: str) -> List[str]:
    return list(dict.fromkeys(_word(r.get(column)) for r in rows))


def _word(value: Any) -> str:
    return "none" if value in (None, "") else str(value)


def _number(value: Any) -> Optional[float]:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _sum(rows: Sequence[Row], column: str) -> float:
    return round(sum(r[column] for r in rows), 6)


