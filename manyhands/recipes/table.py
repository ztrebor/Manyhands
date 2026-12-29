"""Lists that code can read by itself: a table, or lines with one amount each.

The model never touches the data. It writes a short program over the rows, the calculator runs it,
and the model words the result. The cost is the same for ten rows and for a thousand.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import calc, split
from ..amounts import MEASURES, MONEY, SAME_UNIT, amounts, days, find_dates, hide_dates, hide_days, names_apart, point_of, value_of, write
from ..split import Listing, plain
from ..work import Answer, Job, Label, system, user
from .base import ROLE, Task, in_full, show, stands, told, values_in, write_up
from .overview import group_columns, number_columns, overview, which

Row = Dict[str, Any]
TOTAL = {"total", "totals", "grandtotal", "subtotal", "subtotals", "totale", "totala", "totaal", "gesamt", "gesamtsumme", "summe", "zwischensumme", "suma", "somme", "soustotal",
         "sum", "razem", "osszesen", "\u0438\u0442\u043e\u0433\u043e", "\u0432\u0441\u0435\u0433\u043e"}
PAID = set("""card cash visa mastercard maestro paid change vat tax numerar platit rest tva bon bar gegeben karte kartenzahlung barzahlung bezahlt ruckgeld restgeld mwst ust
efectivo tarjeta cambio pagado iva carte especes rendu paye tps contanti resto pagato carta bancomat dinheiro troco cartao""".split())      # below the total of a receipt


class NeedsJudgement(Exception):
    """The rows have to be understood first; a program over the table is not enough."""


@dataclass
class Table:
    rows: List[Row]
    about: Dict[str, str]             # column -> what is in it, for the model
    notes: List[str] = field(default_factory=list)      # what the person should know about the reading
    left: List[int] = field(default_factory=list)       # places of the list that are no rows: its own totals
    doubt: bool = False               # the list's own total does not fit: somebody should look

    def items_of(self, found: Listing) -> Listing:
        """The list without the lines that are no rows, so that every item stands beside its own row."""
        away = set(self.left)
        return replace(found, items=[item for i, item in enumerate(found.items) if i not in away]) if away else found


@dataclass
class Numbers:
    """A column of numbers as code has read it."""
    values: List[Optional[float]]
    units: List[str]
    words: List[str]                  # what stands in a cell instead of a number: "free", "n/a"
    notes: List[str]


# ------------------------------------------------------------------------------- reading by code

def table_of(found: Listing, like: str = "") -> Optional[Table]:
    """The list as rows with typed columns, or None when code alone cannot be sure."""
    ready = _cells(found) if found.kind == "rows" else _amount_lines(found, like) or _leading_words(found)
    if ready is None:
        return None
    heads, columns, notes = ready
    about: Dict[str, str] = {}
    data: Dict[str, List[Any]] = {}
    for head, cells in zip(heads, columns):
        got = column_numbers(cells, like) if found.kind == "rows" or head != "text" else None         # "2 bread", "3 beers": what was bought, no measures
        if got is None:
            dated = dates(cells, like)
            data[head] = clock(cells) or (dated[0] if dated else list(cells))
            if dated and dated[1]:
                notes.append(dated[1])
                about[head] = "text: dates as written, and nobody knows whether the day or the month comes first"
            continue
        notes += _take(head, got, data, about)
    size = len(next(iter(data.values())))
    left, said, doubt = _own_totals(data, size, like)
    away = set(left)
    rows = [{h: data[h][i] for h in data} for i in range(size) if i not in away]
    for head in data:
        if head in about:
            continue
        kinds = list(dict.fromkeys(str(r[head]) for r in rows if r[head] not in (None, "")))
        what = "text, day and month," if days(kinds) and "." in kinds[0] else "text,"
        if len(kinds) <= 12 or len(kinds) <= 40 and len(kinds) <= 0.5 * len(rows):      # more of them tempt a small model to copy the table
            about[head] = f"{what} one of: " + ", ".join(json.dumps(k[:60], ensure_ascii=False) for k in kinds)
        else:
            about[head] = f"{what} for example " + ", ".join(json.dumps(k[:60], ensure_ascii=False) for k in kinds[:4])
    return Table(rows, {h: about[h] for h in data}, said + list(dict.fromkeys(notes)), left, doubt)


def _take(head: str, got: Numbers, data: Dict[str, List[Any]], about: Dict[str, str]) -> List[str]:
    """Put a column of numbers into the table, with its units and words beside it where they matter. Returns what the person should know."""
    notes: List[str] = []
    data[head] = got.values
    kinds = list(dict.fromkeys(u for u in got.units if u))
    bare = any(not u for u, v in zip(got.units, got.values) if v is not None)
    if len(kinds) == 1 and kinds[0] in MONEY and bare:       # "50 lei, 30, 45 lei"
        notes.append(f"Amounts without a currency were taken as {kinds[0]}, like the others.")
        bare = False
    about[head] = "a number" + (f" ({kinds[0]})" if len(kinds) == 1 else "")
    if len(kinds) > 1 or kinds and bare:
        data[f"{head}_unit"] = got.units
        about[head] += f" with different units, see {head}_unit: never add up different units"
        notes.append(f"{head} has different units ({', '.join(kinds + ['none'] * bare)}), and nothing was converted.")
    if any(got.words):
        words = list(dict.fromkeys(w for w in got.words if w))
        data[f"{head}_note"] = got.words
        about[f"{head}_note"] = f"the words that stand in {head} instead of a number: " + ", ".join(json.dumps(w, ensure_ascii=False) for w in words[:20])
        notes.append(f"{sum(bool(w) for w in got.words)} of the rows have no number in {head} but {', '.join(words[:4])}.")
    return notes + got.notes


def earlier(rows: Any) -> Optional[Table]:
    """The table of an earlier answer, as the page keeps it."""
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and r and r.keys() == rows[0].keys() for r in rows):
        return None
    if not all(v is None or isinstance(v, (str, int, float)) for r in rows for v in r.values()):
        return None
    return Table([dict(r) for r in rows], describe(rows), ["The table comes from an earlier answer."])


def describe(rows: Sequence[Row], known: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """What is in each column, in words for the model. `known`: what is said about some of them already."""
    about = {"item": "the number or name of the item", "group": "the heading above the item", "text": "the item itself", **(known or {})}
    if "group" in rows[0] and "group" not in (known or {}):
        about["group"] += ", one of: " + ", ".join(list(dict.fromkeys(show(r.get("group")) for r in rows))[:40])
    out = {}
    for name in rows[0]:
        cells = [r.get(name) for r in rows]
        seen = list(dict.fromkeys(show(c) for c in cells))
        if name in about:
            out[name] = about[name]
        elif all(c is None or isinstance(c, (int, float)) and not isinstance(c, bool) for c in cells) and any(c is not None for c in cells):
            out[name] = "a number" + (f" with different units, see {name}_unit: never add up different units" if f"{name}_unit" in rows[0] else "")
        else:
            out[name] = f"text, one of: {', '.join(seen)}" if len(seen) <= 12 else f"text, for example {', '.join(s[:40] for s in seen[:3])}"
    return out


def _names(raw: Sequence[str]) -> List[str]:
    """Column names a program can use, all different."""
    names = [re.sub(r"\W+", "_", plain(h)).strip("_") or f"column_{i + 1}" for i, h in enumerate(raw)]
    return [n if names.index(n) == i else f"{n}_{i + 1}" for i, n in enumerate(names)]


Ready = Tuple[List[str], List[List[str]], List[str]]         # names of the columns, their cells, notes


def _cells(found: Listing) -> Optional[Ready]:
    sample = found.header or found.items[0].text
    mark = found.mark or next((m for m in split.SEPARATORS if m in sample), ",")
    rows = [[c.strip() for c in split.cells(item.text, mark)] for item in found.items]
    width = len(split.cells(sample, mark))
    if any(len(r) != width for r in rows):
        return None
    columns = [list(c) for c in zip(*rows)]
    heads = split.cells(found.header, mark) if found.header else \
        ["date" if days(c) or dates(c) else "time" if clock(c) else "amount" if column_numbers(c) else "text" for c in columns]
    notes = [f"The first line ({'; '.join(c for c in rows[0] if c)[:60]}) was counted as an entry, not as headings."] if not found.header and split.like_header(rows) else []
    if found.header and all(h.strip() for h in heads) and not split.known_heads(heads):      # an empty corner is only found above a table
        notes = [f"The first line ({'; '.join(c.strip() for c in heads if c.strip())[:60]}) was taken for the headings, not for an entry."]
    if found.grouped:
        heads, columns = ["group"] + heads, [[i.group for i in found.items]] + columns
    return _names(heads), columns, notes


_PIECES = re.compile(r"\W{0,3}(\d{1,4})\s?[x\u00d7]\s?(?=[^\W\d_])")
_FIRST_DAY = re.compile(r"\W{0,3}(\d{4}-\d{1,2}-\d{1,2}|(?:0?[1-9]|[12]\d|3[01])[./-](?:0?[1-9]|1[0-2])(?:[./-](?:\d{4}|\d{2}))?)\.?(?=[\s,;:|)\]-])")


def _amount_lines(found: Listing, like: str) -> Optional[Ready]:
    """"12.03 Lidl 234,50" on every line: a date, a text and one amount, without asking anybody."""
    if found.kind not in ("lines", "bullets", "numbered") or any("\n" in i.text for i in found.items):
        return None
    lines = names_apart("\n".join(i.text for i in found.items)).split("\n")
    if any(re.search(r"(?<![\d.,])[1-9]\d{0,2}(?: \d{3})+[.,]\d{1,2}(?!\d)", line) for line in lines):    # who writes "1 509,25" also writes "1 381"
        lines = [re.sub(r"(?<![\d.,])[1-9]\d{0,2}(?: \d{3})+(?=\s*$)", lambda m: m.group().replace(" ", "\u202f"), line) for line in lines]
    point = point_of("\n".join(lines)) or point_of(like)
    dated = sum(bool(_FIRST_DAY.match(line)) for line in lines) >= 0.8 * len(lines)
    dates_, pieces, texts, sums, without = [], [], [], [], []
    for number, line in enumerate(lines):
        day = _FIRST_DAY.match(line) if dated else None
        begin = day.end() if day else 0
        piece = _PIECES.match(line, begin)                   # "2 x bread 5,50"
        begin = piece.end() if piece else begin
        pieces.append(piece)
        there = amounts(hide_days(" " * begin + line[begin:]), point)
        if len(there) > 1:
            there = [a for a in there if a.unit in MONEY]    # "3 beers 12 lei": the money counts
        if number == 0 and len(there) == 1 and not there[0].unit and re.fullmatch(r"(?:19[5-9]|20[0-4])\d", there[0].raw):
            return None                                      # "Costs 2024" above a list: a title, or an amount? Somebody has to read it
        if len(there) > 1 or there and not _about(line[begin:], there[0], begin):
            return None
        a = there[0] if there else None
        dates_.append(day.group(1) if day else "")
        if a is None:
            without.append(line.strip())
            sums.append("")
            texts.append(re.sub(r"\s+", " ", line[begin:]).strip(" \t-:;,=|."))
            continue
        after = re.match(r"\s?(?:de\s)?(?:[%\u20ac$\u00a3\u00a5\u20b9]|[^\W\d_]+\.?)", line[a.end:]) if a.unit else None
        stop = a.end + (after.end() if after else 0)
        sums.append((a.raw + line[a.end:stop]).strip() if after else f"{a.raw} {a.unit}".strip())
        texts.append(re.sub(r"\s+", " ", re.sub(r"[-\u2212\u2013]?\s?[\u20ac$\u00a3\u00a5\u20b9]\s*$", "", line[begin:a.start]) + " " + line[stop:]).strip(" \t-:;,=|."))
    if len(without) > 0.2 * len(lines):
        return None
    notes = [f"No amount was found in {len(without)} of the lines: {'; '.join(w[:40] for w in without[:3])}{' ...' if len(without) > 3 else ''}."] if without else []
    heads, columns = ["text", "amount"], [texts, sums]
    if any(pieces):
        one = next(f"{p.group(1)} x {t}" for t, p in zip(texts, pieces) if p)
        heads, columns = ["quantity"] + heads, [[p.group(1) if p else "1" for p in pieces]] + columns
        notes.append(f"Some lines begin with a quantity ({one[:30]}). Please check whether their price is for one piece or for all.")
    if dated:
        heads, columns = ["date"] + heads, [dates_] + columns
    if found.grouped:
        heads, columns = ["group"] + heads, [[i.group for i in found.items]] + columns
    return heads, columns, notes


def _leading_words(found: Listing) -> Optional[Ready]:
    """A log: "2024-02-03 06:12:14 boiler ERROR flame lost". Every line begins with a date or time and with words that repeat."""
    lines = [re.sub(r"(:\d\d)\s([ap]\.?m\b)", r"\1\2", i.text, flags=re.I).split() for i in found.items]          # "10:02 PM" is one word
    if found.kind not in ("lines", "numbered") or len(lines) < 8 or any("\n" in i.text for i in found.items):
        return None
    heads: List[str] = []
    columns: List[List[str]] = []
    for cells in zip(*lines):
        kinds = set(cells)
        if len({re.sub(r"(?<=\d)[ap](?=\.?m\.?$)", "a", re.sub(r"\d", "9", c), flags=re.I) for c in cells}) == 1 and re.search(r"\d", cells[0]):
            heads.append("date" if days(cells) or dates(cells) else "time" if clock(cells) else "stamp")
        elif 2 <= len(kinds) <= max(2, min(12, len(lines) // 5)) and not re.search(r"\d", "".join(kinds)):
            heads.append(f"word_{sum(h.startswith('word') for h in heads) + 1}")
        else:
            break
        columns.append([c.strip("[]():,;") for c in cells])
    if "word_1" not in heads or not {"date", "time"} & set(heads):       # "5/5 Great hotel": somebody has to read that
        return None
    if found.grouped:
        heads, columns = ["group"] + heads, [[i.group for i in found.items]] + columns
    n = len(columns) - found.grouped
    note = f"The first {n} words of every line ({' '.join(lines[0][:n])[:60]}) were read as columns."
    begin = heads.index("word_1") - found.grouped            # the words stay in the text as well: in a diary "No heating" must not become "heating"
    return _names(heads) + ["text"], columns + [[" ".join(line[begin:]) for line in lines]], [note]


def _about(text: str, a: Any, begin: int = 0) -> bool:
    """Is this number what the line is about? "Bread 5.20", "Rent: 900" and "paid 50 lei at Lidl" yes, "the food was cold on day 12" no."""
    before, after = text[:a.start - begin], text[a.end - begin:].strip()
    return a.unit in MONEY or bool(re.search(r"(?:[:=|\u2013\u2014-]|\t)\s*$", before)) or len(re.findall(r"[^\W\d_]+", text)) <= 5 and (not before.strip() or len(after.split()) <= 1)


_THREE = re.compile(r"(?<![\d.,])[1-9]\d{0,2}([.,])\d{3}(?![\d.,])")
_CASH = r"(?:[^\W\d_]{1,8}\.?|[\u20ac$\u00a3\u00a5\u20b9])"
_DASH = r"[-\u2212\u2013]"


def column_numbers(cells: Sequence[str], like: str = "") -> Optional[Numbers]:
    """The numbers of a column when nearly every cell holds exactly one and nothing else that matters, else None.

    Money that went out is written in many ways: -5, - 5, -$5, 5- and (5).
    """
    cells = [re.sub(r"\s+", " ", c).strip() for c in cells]
    filled = {c for c in cells if c and c not in "-\u2013\u2014"}
    words = {c for c in filled if not re.search(r"[\d\u00bc-\u00be\u2150-\u215e]", c)}
    numbers = filled - words
    if not numbers or sum(c in numbers for c in cells) < 0.6 * len(cells) or any(len(w) > 20 for w in words) or days(numbers):
        return None
    point = point_of("\n".join(numbers))
    three = {c: m.group(1) for c in numbers for m in [_THREE.search(c)] if m}
    cents = [m.group(1) for c in numbers - three.keys() for m in [re.search(r"\d[.,](\d+)(?!\d|[.,]\d)", c)] if m]
    prices = len(cents) >= 1 and all(len(c) == 2 for c in cents)                      # 44.90 and 89.90 beside 1.850: that is no 1.85
    grouped = sum(bool(re.fullmatch(r"\d{3} \d{3} \d{3}", c)) for c in numbers) < 0.5 * len(numbers)       # not a column of telephone numbers
    in_brackets = {c for c in numbers if re.fullmatch(r"\(.*\)", c)}
    if in_brackets == numbers:
        in_brackets = set()
    known: Dict[str, Tuple[Optional[float], str]] = {}       # the same words are read once: tables have tens of thousands of rows
    notes: List[str] = []
    for cell in dict.fromkeys(c for c in cells if c in numbers):
        text = cell[1:-1].strip() if cell in in_brackets else cell
        if grouped:                                          # "1 040" alone in its cell is one number
            text = re.sub(r"(?<![\d.,])[1-9]\d{0,2}(?: \d{3})+(?!\d)", lambda m: m.group().replace(" ", "\u202f"), text)
        there = amounts(hide_days(text), point)
        if len(there) != 1:
            return None
        a = there[0]
        before = re.fullmatch(rf"(?P<one>[-+\u2212\u2013~(]?)\s?(?P<cash>{_CASH})?\s?(?P<two>[-+\u2212\u2013]?)", text[:a.start].strip())
        if not before or before["cash"] and before["cash"].lower().strip(".") not in MONEY:
            return None                                      # "Room 12", "Lidl 50 lei": the words belong to it
        rest, unit = text[a.end:], a.unit
        behind = re.match(rf"\s?{_DASH}(?=\s?{_CASH}?$)", rest)
        rest = rest[behind.end():] if behind else rest
        if behind and not unit and rest.strip(" .").lower() in MONEY:                # 850,00- EUR
            rest, unit = "", SAME_UNIT.get(rest.strip(" .").lower(), rest.strip(" .").lower())
        if unit and not before["cash"]:
            rest = re.sub(rf"^\s?(?:de\s)?(?:%|{_CASH})", "", rest)
            behind = behind or re.fullmatch(rf"\s?{_DASH}", rest)
            rest = "" if behind and re.fullmatch(rf"\s?{_DASH}", rest) else rest
        per = re.match(r"\s?/\s?([^\W\d_]{1,8}[2\u00b2\u00b3]?)$", rest)            # 3,50 lei/kg
        if per:
            rest, unit = "", f"{unit}/{per.group(1).lower()}"
        if re.match(r"[^\W\d_]", rest) or len(str(a.raw)) > 15 and isinstance(value_of(a.raw, point), int) or re.fullmatch(r"0\d+", a.raw):
            return None                                      # "16A", a parcel number, "0042"
        rest = rest.strip(" .)")
        if re.fullmatch(r"[cdk]?m[23]", rest, re.I):         # 1.250 m3
            rest = rest[:-1] + {"2": "\u00b2", "3": "\u00b3"}[rest[-1]]
        if len(rest) > 12 or len(rest.split()) > (0 if unit else 2) or re.search(r"\d", rest):
            return None
        money = unit in MONEY or not unit and not rest
        doubt = cell in three and (point is None or point == three[cell])
        value = value_of(a.raw, point or point_of(like), unit in MONEY or money and (prices or point is None and len(three) >= 2))
        if doubt and not notes:
            notes.append(f"{a.raw} was read as {write(value) if value == int(value) else value}.")
        if value > 0 and (cell in in_brackets or behind or re.match(_DASH, before["one"] or before["two"] or " ")):
            value = -value
        known[cell] = int(value) if value == int(value) and abs(value) < 1e15 else value, unit or rest.lower()
    if in_brackets:
        notes.append("Amounts in brackets were read as minus.")
    pairs = [known.get(c, (None, "")) for c in cells]
    return Numbers([v for v, _ in pairs], [u for _, u in pairs], [c if c in words else "" for c in cells], notes)


def clock(cells: Sequence[Any]) -> Optional[List[Any]]:
    """A column of times, all written with two digits and 24 hours: only then 8:51 comes before 10:05 and 1 PM for a program. None for other columns."""
    filled = [c for c in cells if c]
    if len(filled) < 2 or not all(isinstance(c, str) for c in filled) or not any(":" in c for c in filled):
        return None
    out: List[Any] = []
    for cell in cells:
        m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})(?::(\d{2}))?\s*(?:h|uhr|([ap])\.?m\.?)?\s*", cell or "", re.I)
        half = (m.group(4) or "").lower() if m else ""
        if cell and (not m or int(m.group(1)) > (12 if half else 24) or int(m.group(2)) > 59):
            return None
        hour = int(m.group(1)) if m else 0
        out.append(":".join([f"{hour % 12 + 12 * (half == 'p') if half else hour:02d}", *(n for n in m.groups()[1:3] if n)]) if m else cell)
    halves = {bool(re.search(r"m\.?\s*$", c, re.I)) for c in filled}
    return out if len(halves) == 1 else None                 # "9:00 AM" beside "2:00": nobody knows


def dates(cells: Sequence[str], like: str = "") -> Optional[Tuple[List[str], str]]:
    """A column of dates, written 2024-03-12, so that a program can sort and compare them: (the cells, a note). None for other columns."""
    filled = [c.strip().rstrip(".") for c in cells if c.strip()]
    if len(filled) < 2 or not all(re.search(r"\d", c) for c in filled):
        return None
    ways = []
    for cell in filled:
        found = find_dates(cell)
        if len(found) != 1 or len(found[0][0].rstrip(".")) < len(cell) or any(None in way for way in found[0][1]):
            return None
        ways.append(found[0][1])
    slashed = [re.fullmatch(r"(\d{1,2})([-/])(\d{1,2})\2\d{2,4}", c) for c in filled]
    first, second = [int(m.group(1)) for m in slashed if m], [int(m.group(3)) for m in slashed if m]
    if any(n > 12 for n in first) and any(n > 12 for n in second):
        return None                                          # both ways in one column
    if not any(n > 12 for n in first + second) and any(a != b for a, b in zip(first, second)) and point_of("\n".join([like, *cells])) != ",":
        return list(cells), f"Dates such as {filled[0]} can mean two different days. They were left as they are."
    month_first = any(n > 12 for n in second)                # who writes a decimal comma writes the day first
    out = []
    for cell in cells:
        if not cell.strip():
            out.append("")
            continue
        some = max(find_dates(cell)[0][1], key=lambda w: (w[0] or 0) <= 2060 and (w[0] or 0))
        numbers = [int(n) for n in re.findall(r"\d+", cell)]
        year, month, day = some if not re.fullmatch(r"\s*\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\.?\s*", cell) else (some[0], *(numbers[:2] if month_first else numbers[1::-1]))
        out.append(f"{year}-{month:02d}-{day:02d}")
    return out, ""


_FIELD = re.compile(r"\s*([^\d:,;!?\n]{2,40}?)\s*(:|(?=[-\u2212\u2013]?\d))\s*(.*)$")


def block_fields(found: Listing, like: str = "") -> Tuple[List[Row], List[str]]:
    """Receipts, forms and heads of e-mails: what nearly every item has under the same name ("TOTAL EUR 19.70", "From: Ana").

    One dict of fields for each item, and what the person should know. ([], []) when nothing useful was read.
    """
    size = len(found.items)
    if found.kind not in ("blocks", "files") or size < 5:
        return [], []
    like = "\n".join([i.text for i in found.items] + [like])
    cells: Dict[str, List[List[str]]] = {}                   # name of a field -> everything that stands behind it in each item
    named = set()
    for k, item in enumerate(found.items):
        for m in filter(None, map(_FIELD.match, item.text.split("\n"))):
            name = _names([m.group(1)])[0]
            if m.group(3).strip():
                cells.setdefault(name, [[] for _ in range(size)])[k].append(m.group(3).strip())
            named |= {name} if m.group(2) else set()
    data: Dict[str, List[Any]] = {}
    notes: List[str] = []
    useful = False
    for name, some in cells.items():
        if sum(map(bool, some)) < 0.9 * size:
            continue
        sums = [[c for c in own if _is_amount(c, like)] for own in some]         # the last amount is the total, but the first sender is the one of this mail
        column = [amounts_[-1] if amounts_ else own[0] if own else "" for amounts_, own in zip(sums, some)]
        if len(set(column)) == 1:
            continue
        key = name if name not in ("item", "group", "text") else f"{name}_2"
        values = _field_values(column, like)
        dated = None if values else _field_dates(column, like)
        if values:
            notes += _take(key, values, data, {})
            if any(u and not _known(u) for u in values.units):                   # "3 days" everywhere
                data[f"{key}_unit"] = values.units
        else:
            data[key] = dated[0] if dated else clock(column) or column
            notes += [dated[1]] if dated and dated[1] else []
            odd = [c for c, own in zip(column, sums) if c and not own]
            if sum(map(bool, sums)) >= 0.5 * size:
                notes.append(f"{key} was left as text and not added up, because not every entry has one clear amount there{f': {odd[0][:40]}' if odd else ''}.")
        different = len(set(column)) >= 0.8 * size and max(map(len, column)) <= 60
        useful = useful or bool(dated) or (any(v is not None and v != int(v) for v in values.values) if values else name in named and different)
        without = [item.name for item, cell in zip(found.items, column) if not cell]
        if without:
            notes.append(f"No {key} was found in {len(without)} of the entries: {', '.join(without[:5])}{' ...' if len(without) > 5 else ''}.")
        if any(len(set(own)) > 1 for own in some):
            notes.append(f"{key} stands more than once in some of the entries. The {'last amount' if any(sums) else 'first one'} was taken.")
    last = [i.text.rstrip().split("\n")[-1].strip() for i in found.items]       # how a receipt ends: CARD or CASH
    if all(0 < len(w.split()) <= 3 and not re.search(r"[\d:]", w) for w in last) and 2 <= len(set(last)) <= min(5, size // 2):
        data["last_line"] = last
    return ([{name: column[k] for name, column in data.items()} for k in range(size)], list(dict.fromkeys(notes))) if useful else ([], [])


def _known(unit: str) -> bool:
    return not unit or unit in MONEY or unit in MEASURES


def _bare(cell: str) -> str:
    """"4295   02/03/2024 15:41" is the number 4295 and a date. "3.5. - 5.5.2024" is no such thing and stays whole."""
    rest = hide_days(hide_dates(cell)).strip(" \t,;|")
    return rest if re.fullmatch(r"[-\u2212\u2013]?\d+(?:[.,]\d+)*", rest) else cell


def _is_amount(cell: str, like: str) -> bool:
    """Is this one number, with a unit we know or none?"""
    got = column_numbers([_bare(cell)], like)
    return bool(got) and _known(got.units[0])


def _field_values(column: Sequence[str], like: str) -> Optional[Numbers]:
    """The numbers of a field, None for other fields. Words behind the numbers ("12 Oak Street", "2 weeks") must be the same everywhere: else they say more than the numbers."""
    bare = [_bare(cell) for cell in column]
    if days([c for c in bare if c]) and not any(c.endswith(".") for c in bare):     # 2.09 and 4.08 behind a name are no days
        values = [value_of(c, point_of(like), True) if c else None for c in bare]
        return Numbers([int(v) if v is not None and v == int(v) else v for v in values], [""] * len(bare), [""] * len(bare), [])
    got = column_numbers(bare, like)
    return got if got and (all(map(_known, got.units)) or len({u for u, v in zip(got.units, got.values) if v is not None}) == 1) else None


def _field_dates(column: Sequence[str], like: str) -> Optional[Tuple[List[str], str]]:
    """The dates of a field when every cell holds one and no other number: "Sat, 3 October 2024 09:12 +0200"."""
    found = [find_dates(cell) for cell in column]
    alone = not any(re.search(r"\d", re.sub(r"[+-]\d{4}\b", "", hide_days(hide_dates(cell)))) for cell in column)
    return dates([f[0][0] if f else "" for f in found], like) if alone and all(len(f) == 1 or not cell for f, cell in zip(found, column)) else None


def names_in(found: Listing, names: Sequence[str]) -> List[Optional[str]]:
    """For each item the one of these names that stands in it. None when none or several do."""
    hits = [[n for n in names if stands(n, item.text)] for item in found.items]
    return [h[0] if len(h) == 1 else None for h in hits]


def _with_names(found: Listing, table: Table) -> Table:
    """The table with one more column when the closing lines ask for names ("Jonas: <sum>", "Lea: <sum>") and nearly every row holds one of them."""
    from .each import _endings
    names = _endings(found.instruction)
    hits = names_in(found, names) if len(found.items) == len(table.rows) else []
    there = [h for h in hits if h]
    if not there or len(set(there)) < 2 or len(there) < 0.8 * len(hits):
        return table
    if any(all(h is None or plain(str(r[name])) == plain(h) for r, h in zip(table.rows, hits)) for name in table.about):
        return table                                         # a column of its own says it already
    none = len(hits) - len(there)
    about = "text, one of: " + ", ".join(json.dumps(n, ensure_ascii=False) for n in dict.fromkeys(there)) + " (the name found in the row)"
    note = f"Which of {', '.join(names)} a row belongs to was found by the name in it." + (f" {none} rows hold none of them or several." if none else "")
    return replace(table, rows=[{**r, "who_or_what": h or ""} for r, h in zip(table.rows, hits)], about={**table.about, "who_or_what": about}, notes=table.notes + [note])


def _own_totals(data: Dict[str, List[Any]], size: int, like: str) -> Tuple[List[int], List[str], bool]:
    """Lines that add up others must not be added to them once more: (their places, what to tell the person, does one not fit?)."""
    numbers = [c for c in data.values() if any(isinstance(v, (int, float)) for v in c)]
    texts = [c for name, c in data.items() if not name.endswith(("_unit", "_note")) and not any(c is n for n in numbers)]
    if size < 4 or not numbers:
        return [], [], False

    def named(at: int) -> int:
        """2: the line begins with a word such as "total". 1: it has one further in."""
        best = 0
        for column in texts:
            words = re.findall(r"[^\W\d_]+", plain(str(column[at] or "")))
            if words and len(words) <= 5 and (words[0] in TOTAL or "".join(words[:2]) in TOTAL):
                return 2
            best = max(best, int(len(words) <= 5 and any(w in TOTAL for w in words)))
        return best

    def sums(at: int, of: Sequence[int]) -> List[bool]:
        """For each number of this line: is it the sum of those lines?"""
        return [abs(sum(c[i] or 0 for i in of) - c[at]) <= 0.011 for c in numbers if c[at] is not None] if len(of) else []

    def value(at: int) -> float:
        return next((c[at] for c in numbers if c[at] is not None), 0)

    names = [named(at) for at in range(size)]
    out: List[int] = []
    if any(names):
        for least in (2, 1):                                 # a group with one entry only counts when the end fits then
            out = []
            since, all_ = [0.0] * len(numbers), [0.0] * len(numbers)       # sums since the last such line, and of everything before
            lines, every = 0, 0
            for at in range(size):
                fits = names[at] and any(count >= least and any(c[at] is not None and abs(s - c[at]) <= 0.011 for s, c in zip(some, numbers)) for some, count in ((since, lines), (all_, every)))
                if at and fits:
                    out.append(at)
                    since, lines = [0.0] * len(numbers), 0
                    continue
                since, all_ = [s + (c[at] or 0) for s, c in zip(since, numbers)], [s + (c[at] or 0) for s, c in zip(all_, numbers)]
                lines, every = lines + 1, every + 1
            if names[-1] != 2 or size - 1 in out:
                break
        away = set(out)
        if names[0] and any(sums(0, [i for i in range(1, size) if i not in away])):
            out.append(0)
    paid = []
    if out and out[-1]:                                      # "TOTAL 34, CARD 34" or "TOTAL 34, CASH 50, CHANGE 16" on a receipt
        after = range(max(out) + 1, size)
        words = [set(re.findall(r"[^\W\d_]+", " ".join(plain(str(c[at] or "")) for c in texts))) for at in after]
        if 0 < len(after) <= 5 and all(w & PAID for w in words):
            paid = list(after)
    wrong = next((at for at in (size - 1, 0) if names[at] == 2 and at not in out and any(c[at] is not None for c in numbers)), None)
    if wrong is not None:
        out.append(wrong)
    notes = []
    if not out:                                              # a line without such a name that is the sum of all others
        for at in (size - 1, 0):
            rest = [i for i in range(size) if i != at]
            if not value(at) or not all(sums(at, rest)) or any(c[i] is None for c in numbers if c[at] is not None for i in rest):
                continue
            some = [c[i] for c in numbers if c[at] is not None for i in range(size)]
            step = next((s for s in (1000, 100, 10, 1) if all(v == int(v) and int(v) % s == 0 for v in some)), 0.01)
            if texts and not any(str(c[at] or "").strip() for c in texts) or abs(value(at)) / step >= 1000:      # by chance that hardly ever happens
                out = [at]
            else:
                words = " ".join(str(c[at]) for c in texts if c[at])[:40]
                notes.append(f"The {'last' if at else 'first'} line ({words + ', ' if words else ''}{write(value(at), like)}) is exactly the sum of the others. It was counted as an entry of its own.")
            break
    if out:
        shown = [write(value(at), like) for at in sorted(out)]
        end = "it agrees with the other rows" if len(out) == 1 else "they agree with the other rows"
        if wrong is not None:
            column, away = next(c for c in numbers if c[wrong] is not None), set(out)
            end = f"the other rows add up to {write(sum(v or 0 for i, v in enumerate(column) if i not in away), like)}, not to {'that' if len(out) == 1 else write(value(wrong), like)}"
        notes.append(f"The row with the list's own total ({shown[0]}) was left out of the calculation; {end}." if len(out) == 1 else
                     f"{len(out)} rows with the list's own totals ({', '.join(shown[:5])}{' ...' if len(shown) > 5 else ''}) were left out of the calculation; {end}.")
        after = [at for at in range(max(out) + 1, size) if at not in paid] if max(out) else []
        below = "; ".join(" ".join(str(c[at]) for c in texts if c[at])[:30] for at in (paid or after)[:3]) + (" ..." if len(paid or after) > 3 else "")
        if paid:
            notes.append(f"What stands below the total ({below}) was left out as well.")
        elif after:
            notes.append(f"What stands below the total ({below}) was counted.")
    return sorted(out + paid), notes, wrong is not None


# ------------------------------------------------------------------------- the program over rows

@dataclass
class Worked:
    """What a program over the rows gave: single results, one value for every row, or rows (picked, sorted or summed up)."""
    program: str
    results: Dict[str, Any] = field(default_factory=dict)
    each: Optional[List[Any]] = None
    rows: Optional[List[Row]] = None
    doubt: str = ""                   # what looks wrong with the results, also after a second attempt


# Worked examples: they show that rows is only used and never typed in. The engine reads them once.
_EXAMPLES = [
    ("What do the tools cost altogether, and which one is the dearest?\nSum: ...\nDearest: ...", '- tool: text, for example "Saw", "Drill"\n- price: a number (EUR)\n- used: text, one of: "yes", "no"',
     '{"tool": "Saw", "price": 12.5, "used": "no"}', 14,
     'known = [r for r in rows if r["price"] is not None]\ntotal = sum(r["price"] for r in known)\ndearest = max(known, key=lambda r: r["price"])\nanswer = {"Sum": total, "Dearest": dearest["tool"]}'),
    ("How many hours did each of us work in March? Who has the most?", '- day: text, for example "2023-03-01", "2023-03-02"\n- who: text, one of: "Kim", "Lou"\n- hours: a number',
     '{"day": "2023-03-01", "who": "Kim", "hours": 4}', 40,
     'hours = {}\nfor r in rows:\n    if r["day"].startswith("2023-03") and r["hours"] is not None:\n        hours[r["who"]] = hours.get(r["who"], 0) + r["hours"]\nanswer = dict(hours)\nanswer["Most"] = max(hours, key=hours.get)'),
    ("Put them in order, the oldest first.", '- name: text, for example "Bo", "Ida"\n- born: a number', '{"name": "Bo", "born": 1987}', 9,
     'answer = sorted(rows, key=lambda r: r["born"])'),
    ("How many vans are there, which one is the oldest, which vans are not washed, how many bills are open and who owes most?",
     '- plate: text, for example "KA 12", "KA 31"\n- kind: text, one of: "van", "car"\n- year: a number\n- washed: text, one of: "yes", "no"\n- name: text, for example "Bo", "Ida"\n'
     '- price: a number\n- paid: text, for example "2023-05-02", "2023-05-09"; None in 6 of 18 rows',
     '{"plate": "KA 12", "kind": "van", "year": 2011, "washed": "no", "name": "Bo", "price": 80, "paid": null}', 18,
     'open_ = [r for r in rows if r["paid"] is None]\ndue = {}\nfor r in open_:\n    due[r["name"]] = due.get(r["name"], 0) + r["price"]\nvans = [r for r in rows if r["kind"] == "van"]\n'
     'answer = {"Vans": len(vans), "Oldest": min(vans, key=lambda r: r["year"])["plate"], "Not washed": [r["plate"] for r in vans if r["washed"] == "no"], '
     '"Open": len(open_), "Owes most": max(due, key=due.get)}'),
    ("Which tools are lent out? One line each, then how many.\nLent out: ...", '- tool: text, for example "Saw", "Drill"\n- used: text, one of: "yes", "no"', '{"tool": "Saw", "used": "no"}', 12,
     'out = [r for r in rows if r["used"] == "yes"]\nanswer = {"rows": out, "Lent out": len(out)}'),
]
_REFUSE = "\nIf somebody would first have to understand or judge the texts in the rows, write only the word NO instead of a program."


def _program_request(order: str, columns: str, first: Sequence[str], size: int, more: str = "", refuse: str = "") -> str:
    return (f"MESSAGE:\n{order}\n\nrows is a list of {size} dicts with these columns:\n{columns}\nSome of the rows:\n" + "\n".join(first) + more +
            "\n\nWrite the program. An empty cell is None. The last line sets answer: a dict with one entry for each thing asked, or a list of rows to sort or pick them, "
            "or a list with one new value per row if the message wants something new for every row." + refuse)


def over_rows(job: Job, order: str, table: Table, more: str = "", may_refuse: bool = False) -> Worked:
    """Let the model write a program over the rows.

    Raises NeedsJudgement when the model says that the rows have to be understood first, and CalcError
    when no program worked.
    """
    from .calculate import run_program
    blank = {k for r in table.rows for k, v in r.items() if v == "" and not k.endswith(("_unit", "_note"))}
    rows = [{k: None if v == "" and k in blank else v for k, v in r.items()} for r in table.rows]
    some = rows[:2] + rows[-1:] if len(rows) > 2 else rows
    if not any(None in r.values() for r in some):
        some = some + [r for r in rows if None in r.values()][:1]
    cut = [{k: v[:200] if isinstance(v, str) else v for k, v in r.items()} for r in some]
    head = [json.dumps(r, ensure_ascii=False) for r in cut]
    messages = [system(f"{ROLE}\n\nYou write short Python programs that work out answers from a list called rows. The list is already loaded. Never type rows in.")]
    for order_, columns, first, size, program in _EXAMPLES:
        messages += [user(_program_request(order_, columns, [first], size)), {"role": "assistant", "content": f"```python\n{program}\n```"}]
    empty = {name: sum(r.get(name) is None for r in rows) for name in table.about}
    messages.append(user(_program_request(
        order, "\n".join(f"- {name}: {what}" + (f"; None in {empty[name]} of {len(rows)} rows" if empty[name] else "") for name, what in table.about.items()), head, len(rows),
        ("\nThe list's own total is not in rows." if table.left else "") + more,
        _REFUSE if may_refuse else "")))

    def look(program: str) -> None:
        if may_refuse and re.fullmatch(r"\W*no\W*", program.strip(), re.I):
            raise NeedsJudgement()
        if not calc.reads(program, given):                   # small models like to type in a table of their own, with invented rows
            raise calc.CalcError(f"it does not read rows. The list rows is already there, with all {len(rows)} dicts. Begin with rows and write no data into the program")
        if may_refuse and _by_meaning(program, order, rows):
            raise NeedsJudgement()

    def judge(program: str, value: Any) -> None:
        problem = calc.slip_in(program) or _odd(value)
        if problem:
            raise calc.CalcError(f"{problem}. Work it out again, step by step")
    given = {name: rows for name in ("rows", "data", "table", "items")}
    program, value = run_program(job, messages, "program over the table", given, look=look, judge=judge)
    if isinstance(value, dict) and len(value) == 1 and _dicts(next(iter(value.values()))):
        value = next(iter(value.values()))                   # {"Sorted": [rows]}
    out = Worked(program, doubt=calc.slip_in(program) or _odd(value))
    listed = value.get("rows") if isinstance(value, dict) and len(value) > 1 else None
    own_rows = isinstance(listed, list) and (len(listed) in (0, len(rows)) or _dicts(listed))
    single = value.pop("rows") if own_rows else value if isinstance(value, list) else None
    if single is not None:
        if _dicts(single):
            own = [k for k in single[0] if k in rows[0]]
            beside = len(single) == len(rows) and all(new[k] == old[k] for new, old in zip(single, rows) for k in own)
            if beside and len(own) < len(single[0]):
                out.each = [{k: v for k, v in new.items() if k not in own} for new in single]
            else:
                out.rows = [{k: "" if v is None and k in blank else v for k, v in r.items()} for r in single]
        elif single and all(isinstance(v, (list, tuple)) and len(v) == 2 and isinstance(v[0], str) for v in single) and len({v[0] for v in single}) == len(single):
            out.results = {v[0]: v[1] for v in single}       # [("Lidl", 500), ("Mega", 300)]
        elif len(single) == len(rows) and not (single and isinstance(single[0], (list, tuple))) and not _only_sorted(single, rows):
            out.each = single
        else:
            out.results = {"Result": single}
    if isinstance(value, dict):
        out.results = {str(k): _called(v, rows) for k, v in value.items()}
    elif single is None:
        out.results = {"Result": value}
    return out


def _by_meaning(program: str, order: str, rows: Sequence[Row]) -> bool:
    """Does a program sort the rows by what their texts mean? Then it has typed in entries that it happened to see, or looks for words that stand nowhere."""
    words = {w.casefold() for w in calc.words_compared(program) if re.search(r"[^\W\d_]", w) and w not in rows[0]}
    columns = [{r[name].casefold() for r in rows if isinstance(r.get(name), str)} for name in rows[0]] if len(words) >= 2 else []
    typed = [w for w in words if not stands(w, order) and any(len(c) > 12 and w in c for c in columns)]
    kinds = [w for w in words if not stands(w, order) and any(len(c) > 6 and w in c for c in columns)]       # shops typed in by their kind, and some forgotten
    return len(typed) >= 2 or len(kinds) >= 4 or bool(columns) and not any(w in cell for w in words for column in columns for cell in column)


def _odd(value: Any) -> str:
    """What looks wrong with the results of a program over many rows: nothing found, or mostly zeros."""
    if not isinstance(value, dict):
        return ""
    none = [str(k) for k, v in value.items() if v is None]
    numbers = {str(k): v for k, v in value.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    zeros = [k for k, v in numbers.items() if v == 0]
    if none:
        return f"{', '.join(none[:5])}: the result is None"
    return f"{', '.join(zeros[:5])}: the result is 0" if len(numbers) >= 2 and 2 * len(zeros) >= len(numbers) else ""


def _called(value: Any, rows: Sequence[Row]) -> Any:
    """Whole rows inside a result, in words: "12 (mirror, bookshelf, ...)" for a list of them, "guitar" for one."""
    some = value if isinstance(value, list) else [value]
    if not some or not all(isinstance(r, dict) and r.keys() == rows[0].keys() for r in some):
        return value
    name = next((k for k in rows[0] if all(isinstance(r[k], str) for r in rows) and len({r[k] for r in rows}) == len(rows)), next(iter(rows[0])))
    names = [show(r[name]) for r in some]
    return f"{len(some)} ({', '.join(names[:20])}{', ...' if len(some) > 20 else ''})" if isinstance(value, list) else names[0]


def _dicts(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, dict) and v and v.keys() == value[0].keys() for v in value)


def _only_sorted(values: Sequence[Any], rows: Sequence[Row]) -> bool:
    """The rows in another order, and not something new to write beside each row: ["Sorin (93)", "Paul (88)", ...]"""
    said, texts = [plain(str(v)) for v in values], all(isinstance(v, str) for v in values)
    ordered = (texts or all(isinstance(v, (int, float)) for v in values)) and list(values) in (sorted(values), sorted(values, reverse=True))
    for name in rows[0]:
        own = [plain("" if r[name] is None else str(r[name])) for r in rows]
        names = all(r[name] is None or isinstance(r[name], str) for r in rows) and len(set(own)) >= 0.8 * len(own)
        if sorted(own) == sorted(said) and (names or ordered and own != said):       # the places 2, 1, 4, 3 beside the numbers 1 to 4 are something new
            return True
        if names and texts and all(own) and all(any(stands(o, s) for s in said) for o in own) and not all(stands(o, s) for o, s in zip(own, said)):
            return True
    return False


def tables(job: Job, task: Task, found: Listing, table: Table) -> Answer:
    """A question about a table that code has read."""
    from .each import as_asked, counts_wanted, markdown
    like = task.like
    found = table.items_of(found)
    if task.history:
        found = replace(found, before=in_full(job, task, found.instruction), after="")
    table = _with_names(found, table)
    work = over_rows(job, found.instruction, table, may_refuse=True)
    results, each, program = work.results, work.each, work.program
    rows = [dict(r) for r in table.rows]
    reply: List[str] = []
    if work.rows is not None:
        reply.append(markdown(work.rows, like))
        if len(work.rows) == len(rows) and all(r in rows for r in work.rows):
            rows = work.rows                                 # the same rows in another order: that is the table from now on
    if each is not None:
        news = list(dict.fromkeys(k for v in each if isinstance(v, dict) for k in v)) or ["result"]
        for row, value in zip(rows, each):
            row.update({k: value.get(k) for k in news} if isinstance(value, dict) else {"result": value})
        if len(rows) == len(found.items):
            fresh = [k for k in news if any(r.get(k) != old.get(k) for r, old in zip(rows, table.rows))] or news
            reply.append(as_asked(job, found, rows, fresh, like))
        else:
            reply.append(markdown(rows, like))
    said = ""
    results = counts_wanted(job, found.instruction, results)
    if results:
        text, worded = write_up(job, found.instruction, results, "The lines for the single rows are added later. Do not write them.\n" if each is not None or work.rows else "",
                                like=like, sure=not work.doubt)
        reply.append(text)
        said = told(results, text, table.rows, like, found.instruction) if worded else ""
    empty = bool(results) and all(v in (0, "", None) for v in values_in(results) or [None]) or not results and each is None and not work.rows
    facts = overview(table.rows, group_columns(table.rows), number_columns(table.rows), next(iter(table.rows[0])), like)
    named = [f"{show(v, like)} is the {plain_name(f.name)}" for v in values_in(results)[:4] for f in [which(v, facts)] if f]
    where = f" of {', '.join(name for name, _ in task.files[:4])}{f' and {len(task.files) - 4} more' if len(task.files) > 4 else ''}" if found.grouped and len(task.files) > 1 else ""
    words = [f"Code read all {len(table.rows)} rows{where}, and a program {'calculated the result' if work.rows is None else 'put them in order' if work.rows is rows else 'made this table from them'}."]
    words += ["In your list, " + ", ".join(named) + "."] if named else ["Please check that the program does what you meant."] if results or each or work.rows else []
    words += [said] if said else []
    words += [f"Please look whether this can be right, a second attempt gave nothing better: {work.doubt}."] if work.doubt else []
    words += table.notes + found.rest + (["Nothing in the list matched, so please look whether that can be right."] if empty else [])
    details = [{"kind": "program", "program": program, "result": show(results or each or f"{len(work.rows or [])} rows", like)}, {"kind": "table", "rows": rows, "trouble": {}, "whole": True}]
    answer = job.answer("\n\n".join(reply), Label("open" if empty or table.doubt or work.doubt else "partly", " ".join(words)), "table", details)
    answer.warnings = warnings(table.notes)
    return answer


def warnings(notes: Sequence[str]) -> List[str]:
    """Those notes that put a result in doubt, however often it is worked out. Not among them: that the list's own total was left out."""
    return [n for n in notes if re.search("nothing was converted|have no number in|begin with a quantity|more than once|was left as text|^No .* was found in|was counted", n)]


def plain_name(name: str) -> str:
    """"Sum of suma for magazin = Lidl" becomes "sum of suma for magazin = Lidl"; "mood = bad" becomes "number of items with mood = bad"."""
    return name[0].lower() + name[1:] if re.match(r"(Sum|Average|Highest|Lowest|Earliest|Latest|Number) ", name) else f"number of items with {name}"
