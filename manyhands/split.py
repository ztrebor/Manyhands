"""Cut text up and find things in it. No model is used here, so everything can be tested exactly.

All of it works on the shape of a text (lines, numbers, marks), not on words of one language.
"""

from __future__ import annotations

import bisect
import csv
import difflib
import io
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .amounts import amounts, find_dates, hide_days

# ------------------------------------------------------------------------------------------ lists

_MARK = re.compile(r"^\s{0,8}(?:(?P<number>\(?\d{1,4}\s?[.):\]]|#\d{1,4}[.:)]?)|(?P<letter>\(?[a-zA-Z][.)])|(?P<bullet>[-*\u2022\u2023\u25aa\u25cf\u2013\u2014]))\s+(?=\S)")
_FORM = re.compile(r"^[^:=\n]{1,60}[:=]\s*(?:.{0,12}?(?:<[^<>\n]*>|\.{2,}|\u2026|_{2,}|\[[^\[\]\n]*\])|[?xXnN](?!\w)|$)")


@dataclass
class Item:
    name: str                         # what this item is called in the text: "7", "INV-204", "bill.txt"
    text: str
    group: str = ""                   # the heading above its part of the list: "Monday"

    @property
    def called(self) -> str:
        return f"{self.name} ({self.group})" if self.group else self.name


@dataclass
class Listing:
    """Many similar things in one text, and the words around them."""
    kind: str                         # numbered | bullets | rows | blocks | lines | files
    items: List[Item]
    before: str = ""
    after: str = ""
    header: str = ""                  # the first line of a table
    mark: str = ""                    # what stands between the cells of a table
    left: str = ""                    # what else stands there: no item, and the person should know

    @property
    def grouped(self) -> bool:
        return any(i.group for i in self.items)

    @property
    def rest(self) -> List[str]:
        """What to tell the person about lines that were not taken for items."""
        lines = [line.strip() for line in self.left.split("\n") if line.strip()]
        shown = "; ".join(f'"{line[:60]}{"..." if len(line) > 60 else ""}"' for line in lines[:3]) + (f" and {len(lines) - 3} more" if len(lines) > 3 else "")
        return [f"{'This line was not taken for an item' if len(lines) == 1 else 'These lines were not taken for items'}: {shown}."] if lines else []

    @property
    def instruction(self) -> str:
        return "\n\n".join(part for part in (self.before.strip(), self.after.strip()) if part)


def tidy(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")


def _form(lines: Sequence[str]) -> bool:
    """The empty form of an answer, as people write it below a question: "Total: ...", "Dogs: <number>"."""
    lines = [line.strip() for line in lines if line.strip()]
    return bool(lines) and sum(bool(_FORM.match(line)) for line in lines) >= 0.5 * len(lines)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _counting(at: List[int], values: Dict[int, int]) -> List[List[int]]:
    """Stretches of numbers that count upwards. One may be missing or stand there twice: people type lists by hand."""
    runs = [[at[0]]]
    for a, b in zip(at, at[1:]):
        if 0 <= values[b] - values[a] <= 3:
            runs[-1].append(b)
        else:
            runs.append([b])
    return runs


def _marked(lines: List[str]) -> Optional[Listing]:
    """Lines that start with 1. 2. 3. or with dashes; an item may run over several lines."""
    best: Optional[Listing] = None
    for wanted in ("number", "bullet", "letter"):
        every = [i for i, line in enumerate(lines) if (m := _MARK.match(line)) and m.group(wanted)]
        if len(every) < 2:
            continue
        outer = min(_indent(lines[i]) for i in every)
        top = [i for i in every if _indent(lines[i]) <= outer + 1]   # what is moved in belongs to the item above it
        if wanted == "number":
            if sum(hide_days(lines[i].strip())[:1] == " " for i in every) >= 0.5 * len(every):
                continue                                     # "12. März Lidl 45": days, and no numbers of items
            values = {i: int(re.search(r"\d+", lines[i]).group()) for i in every}
            at = max(_counting(every, values), key=len)
            if len(at) < len(every) and len(top) >= 2:
                at = max(at, max(_counting(top, values), key=len), key=lambda run: (len(run) - len([i for i in run if i not in top]), len(run)))
            other = [i for i in top if i < at[0] or i > at[-1]]
            if any(len(run) >= 2 and (values[run[0]] > 1 or len(run) > 0.4 * len(at)) for run in (_counting(other, values) if other else [])):
                continue                                     # two lists, or one that is broken: nobody knows which one is meant
        else:
            at = top if len(top) >= 2 else every
            runs = [[at[0]]]                                 # one stretch: items at most 12 lines apart
            for i in at[1:]:
                if i - runs[-1][-1] <= 12:
                    runs[-1].append(i)
                else:
                    runs.append([i])
            at = max(runs, key=len)
        if len(at) < 2:
            continue
        gaps = [b - a for a, b in zip(at, at[1:])]
        usual = sorted(gaps)[len(gaps) // 2]
        end = at[-1] + 1                                     # the last item: as long as the others, no blank line inside
        while end < len(lines) and end - at[-1] < max(usual, 1) and lines[end].strip():
            end += 1
        heads = _heads(lines, at)
        items, group = [], heads.get(at[0], "")
        for start, stop in zip(at, at[1:] + [end]):
            mark = _MARK.match(lines[start])
            name = re.sub(r"[^\w]", "", mark.group()) if wanted != "bullet" else str(len(items) + 1)
            group = heads.get(start, group)
            body = [lines[start][mark.end():]] + lines[start + 1:stop]
            if stop in heads:                                # the last line is the heading of the next group
                body = "\n".join(body).rstrip().split("\n")[:-1]
            items.append(Item(name, "\n".join(body).strip(), group))
        before = lines[:at[0]]
        if at[0] in heads:
            before = "\n".join(before).rstrip().split("\n")[:-1]
        found = Listing({"number": "numbered", "bullet": "bullets", "letter": "numbered"}[wanted], items, "\n".join(before), "\n".join(lines[end:]))
        if best is None or len(found.items) > len(best.items):
            best = found
    return best


def _heads(lines: List[str], at: Sequence[int]) -> Dict[int, str]:
    """Headings inside a list: "Monday:" alone on a line, right above an item. (item's line: the heading)

    They count only when every group has one, the first group as well.
    """
    marked, out = set(at), {}
    for i in at:
        k = i - 1
        while k >= 0 and not lines[k].strip() and i - k < 3:
            k -= 1
        line = lines[k].strip() if k >= 0 else ""
        if line and k not in marked and len(line) <= 60 and line.endswith(":") and not lines[k][0].isspace() and (k == 0 or not lines[k - 1].strip() or k - 1 in marked):
            out[i] = line.rstrip(": ")
    return out if len(out) >= 2 and at[0] in out else {}


SEPARATORS = ("\t", ";", "|", ",", ", ", " - ", " \u2013 ", " \u2014 ")


def _sheet(line: str, mark: str) -> bool:
    """The name of a sheet above its rows."""
    return bool(re.match(r"#{1,4} \S", line)) and len(cells(line, mark)) == 1


def _filled(lines: List[str]) -> List[str]:
    """Rows copied from a spreadsheet lose the empty cells at their end. They get them back when the rows around are longer."""
    counts = [line.count("\t") if line.strip() else 0 for line in lines]
    usual = Counter(c for c in counts if c).most_common(1)
    if not usual or max(counts) > usual[0][0]:
        return lines
    width, out = usual[0][0], list(lines)
    for way in (range(1, len(lines)), range(len(lines) - 2, -1, -1)):
        for k in way:
            if 0 < counts[k] < width and counts[k - way.step] == width:
                out[k], counts[k] = out[k] + "\t" * (width - counts[k]), width
    return out


def _torn_edge(line: str, mark: str, width: int) -> bool:
    """A row of the table with a cell too many or too few, right above or below the rows that fit."""
    count = len(cells(line, mark))
    return count != width and count >= max(3 if "," in mark or " " in mark else 2, width - 1) and bool(re.search(r"\d", line)) and not line.rstrip().endswith(("?", ":"))


def _rows(lines: List[str]) -> Optional[Listing]:
    """A table: neighbouring lines with the same number of cells. A table with torn rows comes back as plain lines."""
    best: Optional[Tuple[int, int, str, int, bool]] = None
    lines = given = _filled(lines)

    def count(line: str) -> int:
        """How many cells: "What did they pay in all, in May, for food?" is no row of a table."""
        n = len(cells(line, mark))
        return 1 if "," in mark and line.rstrip().endswith("?") and len(line.split()) >= 2 * n else n
    for mark in SEPARATORS:
        lines = ["" if _sheet(line, mark) else line for line in given]       # the sheets of a spreadsheet have their name above them
        stretches: List[List[int]] = []                      # [first line, line after the last, cells in a row, torn?]
        i = 0
        while i < len(lines):
            width = count(lines[i]) if lines[i].strip() else 1
            if width < (3 if " " in mark else 2):            # "Monday - rain" is an ordinary line
                i += 1
                continue
            j = stop = i + 1
            while j < len(lines) and (not lines[j].strip() or count(lines[j]) == width):
                j += 1
                stop = j if lines[j - 1].strip() else stop
            last = stretches[-1] if stretches else None
            if last and last[2] == width and stop - i >= 2 and last[1] - last[0] >= 2 and 0 < sum(bool(x.strip()) for x in lines[last[1]:i]) <= 3:
                last[1], last[3] = stop, 1                   # it goes on after a row with too many or too few cells
            elif stop - i >= 2:
                stretches.append([i, stop, width, 0])
            i = stop
        for first, stop, width, torn in stretches:
            some = [line for line in lines[first:stop] if line.strip()]
            whole = [line for line in some if len(cells(line, mark)) == width]
            if len(some) < 4 or len(whole) < 0.8 * len(some) or best is not None and len(some) <= best[3]:
                continue
            if "," in mark and not _comma_table(whole, mark) or mark == "," and _decimal_commas(whole, lines[first - 1] if first else ""):
                continue
            if stop < len(lines) and _torn_edge(lines[stop], mark, width):
                stop, torn = stop + 1, 1
            if first and _torn_edge(lines[first - 1], mark, width):
                first, torn = first - 1, 1
            best = (first, stop, mark, len(some), bool(torn))
    if best is None:
        return None
    start, stop, mark, _, torn = best
    lines, places = list(given), [k for k in range(start, stop) if given[k].strip() and not _sheet(given[k], mark) and not re.fullmatch(r"[\s|:\-+=]+", given[k])
                                  and any(c.strip() for c in cells(given[k], mark))]
    name, names = -1, []                                     # the line with the name of the sheet above each row
    for k in range(stop):
        name = k if _sheet(given[k], mark) else name
        names.append(name)
    several = {names[k] for k in places}
    if len(several) > 1:
        lines = ["" if k in several else line for k, line in enumerate(given)]
    groups = [given[names[k]].strip("# \t") if len(several) > 1 and names[k] >= 0 else "" for k in places]
    table = [given[k] for k in places]
    split = [cells(row, mark) for row in table]
    title = ""
    if len(split) > 4 and not torn and sum(bool(c.strip()) for c in split[0]) == 1 and _is_header(split[1:]):     # "Costs 2024;;" above the names of the columns
        title, table, split, groups = next(c.strip() for c in split[0] if c.strip()), table[1:], split[1:], groups[1:]
    header = len(split) > 1 and _is_header([row for row in split if len(row) == len(split[0])])
    if header:                                               # printed tables repeat the names of the columns on every page
        table, split, groups = zip(*[(row, some, group) for k, (row, some, group) in enumerate(zip(table, split, groups)) if not k or some != split[0]])
    bare = str.strip if mark != "\t" else lambda row: row.strip(" ")            # with tabs the first or the last cell may be empty
    around = "\n".join(lines[:start] + [title] * bool(title)), "\n".join(lines[stop:]), bare(table[0]) if header else ""
    if torn:
        return Listing("lines", [Item(str(i + 1), row.strip(), group) for i, (row, group) in enumerate(list(zip(table, groups))[1 if header else 0:])], *around)
    names = [row[0].strip() for row in split[1 if header else 0:]]
    if len(set(names)) < len(names) or not all(0 < len(n) <= 40 for n in names):
        names = [str(i + 1) for i in range(len(names))]
    items = [Item(name, bare(row), group) for name, row, group in zip(names, table[1 if header else 0:], groups[1 if header else 0:])]
    return Listing("rows", items, *around, mark=mark) if len(items) >= 3 else None


def _one_line_each(text: str) -> str:
    """Excel may write a cell with line breaks inside, in quotes. Here every row gets one line of its own."""
    if not re.search(r'(?:^|[;,\t])"[^"\n]*\n', text, re.M):
        return text
    for mark in (";", ",", "\t"):
        try:
            rows = list(csv.reader(io.StringIO(text), delimiter=mark))
        except csv.Error:
            continue
        width, often = Counter(len(row) for row in rows if row).most_common(1)[0] if any(rows) else (0, 0)
        if width >= 2 and often >= 0.8 * sum(bool(row) for row in rows) and any("\n" in cell for row in rows if len(row) == width for cell in row):
            out = io.StringIO()
            csv.writer(out, delimiter=mark, lineterminator="\n").writerows([[re.sub(r"\s*\n\s*", " ", cell) for cell in row] for row in rows])
            return out.getvalue()
    return text


_QUOTED = re.compile(r'(?:^|(?<=,))"[^"\n]*"(?=,|\s*$)')      # Rent,"1,250.00": the way programs protect a comma


def _decimal_commas(lines: List[str], above: str) -> bool:
    """Is a comma inside the numbers: "Lidl, 234,50 lei"? Then it does not part the cells."""
    if sum(bool(re.search(r"\d,\d{1,2}(?!\d)", _QUOTED.sub("", line))) for line in lines) < 0.5 * len(lines):
        return False
    rows = [cells(line, ",") for line in lines]
    return any(", " in line for line in lines) or not _is_header(rows) or len(cells(above, ",")) == len(rows[0]) - 1 and not re.search(r"\d", above)


def _comma_table(lines: List[str], mark: str = ",") -> bool:
    """Commas are also used in ordinary sentences: there a space follows and the parts are long."""
    rows = [cells(line, mark) for line in lines]
    if mark == "," and any(_QUOTED.search(line) for line in lines):
        return True
    words = sum(len(cell.split()) for row in rows for cell in row) / sum(len(row) for row in rows)
    spaced = sum(line.count(", ") for line in lines) / max(1, sum(line.count(",") for line in lines))
    if len(rows[0]) == 2:
        return _is_header(rows) and (all(0 < len(row[0]) <= 24 and " " not in row[0].strip() for row in rows) or known_heads(rows[0]) == 2)
    return words <= 2.5 or spaced < 0.5 and words <= 12


def cells(line: str, mark: str) -> List[str]:
    if mark not in line:
        return [line]
    if mark == "|":
        return line.strip().strip("|").split("|")
    if len(mark) > 1:
        return line.split(mark)
    try:
        return next(csv.reader(io.StringIO(line), delimiter=mark, skipinitialspace=True), [line])
    except csv.Error:
        return line.split(mark)


def _is_header(rows: List[List[str]]) -> bool:
    """The first line names the columns: it has words where the others have numbers, or short names everywhere."""
    def number(cell: str) -> bool:
        return bool(re.search(r"\d", cell)) and len(re.sub(r"[\d\s.,:/\-+%$\u20ac\u00a3]", "", cell)) <= 4

    def year(cell: str) -> bool:
        return bool(re.fullmatch(r"\s*(?:19|20)\d\d\s*", cell))
    first, rest = rows[0], rows[1:]
    if not rest:
        return False
    years = {k for k, cell in enumerate(first) if year(cell) and sum(year(row[k]) for row in rest) < 0.5 * len(rest)}         # "Month;2023;2024"
    if any(number(cell) for k, cell in enumerate(first) if k not in years):
        return False
    for k in range(len(first)):
        if sum(number(row[k]) for row in rest) >= 0.7 * len(rest):
            return True
    return like_header(rows) and any(_other_kind(first[k], [row[k] for row in rest]) for k in range(len(first)))


def like_header(rows: Sequence[Sequence[str]]) -> bool:
    """Short words that stand nowhere else could be headings. In a list of names and cities they could also be the first person."""
    first, rest = rows[0], rows[1:]
    return all(0 < len(cell.strip()) <= 25 and not cell.strip().endswith((".", "!", "?")) and not re.search(r"\d|@", cell) for cell in first) and \
        len({cell.strip().lower() for row in rest for cell in row} & {cell.strip().lower() for cell in first}) == 0


HEADS = set("""name names nume prenume firstname lastname surname vorname nachname nom prenom nombre nome cognome naam person persoana client customer kunde
city town oras localitate stadt ort ville ciudad citta cidade country tara land pays pais address adresa adresse street
email mail phone telefon tel mobile telephone telefono contact date data datum fecha day zi ziua tag jour dia month luna monat mois mes year an jahr annee time ora hour
category categorie kategorie categoria type tip typ kind status stare state stand price pret preis prix precio preco prezzo cost amount suma betrag montant sum
quantity cantitate menge qty item items produs product produkt produit article articol artikel description descriere beschreibung text note notes observatii bemerkung
comment comentariu id nr no number numar nummer numero code cod value valoare wert who what where when title titlu titel titre author autor genre gen
shop store magazin company firma department departament task sarcina owner question intrebare answer raspuns""".split())


def known_heads(cells: Sequence[str]) -> int:
    """How many of these are words that tables have above their columns?"""
    return sum(any(w in HEADS for w in re.findall(r"[^\W\d_]+", plain(cell))) for cell in cells)


def _other_kind(head: str, column: Sequence[str]) -> bool:
    """Does a first cell show that it is the name of its column, and not one of its entries?"""
    column = [cell.strip() for cell in column if cell.strip()]
    if plain(head).strip(" .:()") in HEADS:
        return True
    if len(column) < 3:
        return False
    if len(set(column)) <= 0.5 * len(column) and len(column) >= 5:           # yes, no, no, yes below "Paid"
        return True
    signs = (lambda c: "@" in c, lambda c: bool(re.search(r"\d", c)), lambda c: c[:1].islower(), lambda c: c.isupper(), lambda c: len(c.split()) > 1, lambda c: "/" in c)
    return any(all(sign(c) for c in column) and not sign(head.strip()) for sign in signs)


def _blocks(text: str) -> Optional[Listing]:
    """Paragraphs of similar shape with empty lines between them (receipts, messages, notes)."""
    parts = [p.strip("\n") for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(parts) < 5:
        return None

    def shape(part: str) -> Tuple[int, str]:
        first = part.strip().split("\n")[0]
        word = re.match(r"\W*(\w+)", first)
        return part.count("\n") + 1, (word.group(1).casefold() if word else "")

    shapes = [shape(p) for p in parts]
    forms = {i for i, p in enumerate(parts) if _form(p.split("\n")) and i in (0, 1, len(parts) - 2, len(parts) - 1)}
    ways: List[List[int]] = []
    words = Counter(w for i, (_, w) in enumerate(shapes) if w and i not in forms).most_common(1)
    if words and words[0][1] >= 4 and words[0][1] >= 0.6 * (len(parts) - 2):       # "Receipt 1 ...", "From: ..."
        ways.append([i for i, (_, w) in enumerate(shapes) if w == words[0][0] and i not in forms])
    counts = Counter(n for i, (n, _) in enumerate(shapes) if n > 1 and i not in forms).most_common(1)
    if counts and counts[0][1] >= 4 and counts[0][1] >= 0.7 * (len(parts) - 2):
        ways.append([i for i, (n, _) in enumerate(shapes) if n == counts[0][0] and i not in forms])
    ways.append(_records(parts, forms))
    inside = max(ways, key=len)
    if not inside:
        return None
    first, last = inside[0], inside[-1]
    chosen = parts[first:last + 1]
    return Listing("blocks", [Item(_title(p, i + 1), p) for i, p in enumerate(chosen)],
                   "\n\n".join(parts[:first]), "\n\n".join(parts[last + 1:]))


def _records(parts: List[str], forms: Set[int]) -> List[int]:
    """Paragraphs that are short notes about the same kind of thing: nearly each has the same word beside a number ("TOTAL 19.70")."""
    notes = [i for i, p in enumerate(parts) if i not in forms and 2 <= p.count("\n") + 1 <= 25 and len(p) / (p.count("\n") + 1) <= 60]
    if len(notes) < 4 or len(notes) < 0.7 * (len(parts) - 2):
        return []
    beside = [set(re.findall(r"([^\W\d_]{3,})[^\w\n]{0,6}\d", parts[i].casefold())) | set(re.findall(r"\d[^\w\n]{0,3}([^\W\d_]{3,})", parts[i].casefold())) for i in notes]
    common = Counter(word for words in beside for word in words).most_common(1)
    if not common or common[0][1] < max(4, 0.8 * len(notes)):
        return []
    return notes


def _title(part: str, number: int) -> str:
    """A block's own number or code when its first line has one."""
    first = part.strip().split("\n")[0]
    code = re.search(r"\b(?:[A-Z]{1,6}[-/ ]?\d[\w/-]*|(?:no|nr|#)\.?\s*\d+|\d{1,6})\b", first, re.I)
    return re.sub(r"\s+", " ", code.group()).strip() if code and len(first) <= 80 else str(number)


def _running_text(lines: Sequence[str]) -> bool:
    """Sentences that were only wrapped (a PDF, an e-mail), or program code: lines, but not a list."""
    lines = [line.rstrip() for line in lines if line.strip()]
    pairs = list(zip(lines, lines[1:]))
    if not pairs:
        return False
    commas = sum(1 for line in lines if line.endswith(","))
    if 0 < commas < 0.75 * len(lines):                       # "Dear Ana," or a poem; "milk," on every line is a list
        return True
    code = sum(1 for line in lines if re.search(r"[{};]$|\w\(.*\)|\s[=!]?=\s|^\s*(?:#include|</?\w+|def |class |import |return\b)", line))
    if code >= 0.4 * len(lines):
        return True
    if sum(1 for line in lines if re.search(r"\d", line)) >= 0.9 * len(lines):       # a number on every line: nobody writes like that
        return False
    widest = max(len(line) for line in lines)                # a sentence is cut where the next word had no room any more
    goes_on = sum(1 for a, b in pairs if len(a.split()) >= 4 and not re.search(r"[.!?:;\u2026\"')\]\d]$", a) and b.strip()[:1].islower() and len(a) + len(b.split()[0]) >= 0.7 * widest)
    return goes_on >= 0.3 * len(pairs)


def _lines(lines: List[str]) -> Optional[Listing]:
    """Plain lines, one thing on each. Groups with empty lines between them are one list when all of them have the same form."""
    groups: List[Tuple[int, int]] = []
    start = None
    for i, line in enumerate(lines + [""]):
        if line.strip():
            start = i if start is None else start
        elif start is not None:
            groups.append((start, i))
            start = None

    def list_like(a: int, b: int) -> bool:
        return b - a >= 3 and all(len(line) <= 400 for line in lines[a:b]) and not _running_text(lines[a:b]) and not _form(lines[a:b])

    likely = [k for k, (a, b) in enumerate(groups) if list_like(a, b)]
    if not likely:
        return None
    if len(likely) == 1:
        start, stop = groups[likely[0]]
        while stop - start > 1 and lines[start].rstrip().endswith(":"):       # "Sort these:" belongs to the words before the list
            start += 1
        while stop - start > 1 and _FORM.match(lines[stop - 1].strip()):      # "Total: ..." to the words after it
            stop -= 1
        if stop - start < 5:
            return None
        return Listing("lines", [Item(str(k + 1), line.strip()) for k, line in enumerate(lines[start:stop])],
                       "\n".join(lines[:start]), "\n".join(lines[stop:]))
    return _grouped(lines, groups[likely[0]:likely[-1] + 1])


def _grouped(lines: List[str], groups: Sequence[Tuple[int, int]]) -> Optional[Listing]:
    """Several groups of lines, each with its heading ("Monday:") or all without. When that is not clear it is no list."""
    items: List[Item] = []
    headed = [lines[a].rstrip().endswith(":") for a, _ in groups]
    if any(headed) and not all(headed) or any(b - a < 1 + headed[0] for a, b in groups):
        return None
    marks = [_MARK.match(line) for (a, b), head in zip(groups, headed) for line in lines[a + head:b]]
    if any(marks) and not (all(marks) and all(headed)):      # two numbered lists: nobody knows which one is meant
        return None
    for (a, b), head in zip(groups, headed):
        for line in lines[a + head:b]:
            items.append(Item(str(len(items) + 1), _MARK.sub("", line).strip(), lines[a].strip().rstrip(": ") if head else ""))
    with_amount = [bool(amounts(hide_days(i.text))) for i in items]
    if not all(headed) and not all(with_amount) or len(items) < 5:           # a line without an amount may be a heading
        return None
    return Listing("lines", items, "\n".join(lines[:groups[0][0]]), "\n".join(lines[groups[-1][1]:]))


def listing(message: str, files: Sequence[Tuple[str, str]] = ()) -> Optional[Listing]:
    """The longest list in a message or its files, or None. When in doubt it is no list: one pass is never wrong."""
    if len(files) >= 2:
        return _one_table(message, files) or _entries(message, files) or Listing("files", [Item(name, text.strip()) for name, text in files], message)
    own = listing(message) if files else None
    if own and len(own.items) >= 5:                          # the message brings a list of its own and a file beside it: only one pass sees both
        return None
    text = _one_line_each(tidy(files[0][1] if files else message))
    lines = text.split("\n")
    rows, marked = _rows(lines), _marked(lines)
    if marked and all("\n" not in i.text for i in marked.items):
        inside_ = _rows([i.text for i in marked.items])      # "1. Lidl; 234,50; food": the number in front is no cell
        if inside_ and inside_.kind == "rows" and len(inside_.items) == len(marked.items):
            rows, marked = replace(marked, kind="rows", mark=inside_.mark), None
        elif rows and sum(bool(_MARK.match(i.text)) for i in rows.items) >= 0.8 * len(rows.items):
            rows = None
    found = [f for f in (rows, marked, _blocks(text)) if f is not None]
    if all(f.kind in ("rows", "lines") for f in found):      # nothing, or a few lines that look like a table by chance
        plain_lines = _lines(lines)
        if plain_lines and (not found or len(plain_lines.items) > (1.4 if found[0].kind == "rows" else 1) * (len(found[0].items) + 2)):
            found = [plain_lines]
    if not found:
        return None
    best = max(found, key=lambda f: (len(f.items), f.kind == "rows"))
    around = len(best.before.strip()) + len(best.after.strip())
    inside = sum(len(i.text) for i in best.items) + len(best.header)
    if files:
        _titled(best)
        if around > 0.25 * inside + 200 or _sections(best):  # a contract with a list somewhere in it, or made of numbered sections
            return None
        best.left = "\n".join(part.strip() for part in (best.before, best.after) if part.strip())
        best.before = message + ("\n\n" + best.before if best.before.strip() else "")
    elif around > 900 and around > inside or _loose(best) or not _own_words(best):
        return None
    else:
        _titled(best)
    return best


def _one_table(message: str, files: Sequence[Tuple[str, str]]) -> Optional[Listing]:
    """Files with the same columns, one for each month for example, are one table. The group of a row is its file."""
    parts: List[Tuple[str, Listing]] = []
    for name, text in files:
        found = listing("", [(name, text)])
        first = parts[0][1] if parts else found
        if not found or not first or (found.kind == "rows") != (first.kind == "rows") or found.mark != first.mark or plain(found.header) != plain(first.header):
            return None
        if found.kind == "rows":
            if len(cells(found.items[0].text, found.mark)) != len(cells(first.items[0].text, first.mark)):
                return None
        elif found.kind not in ("lines", "bullets", "numbered") or sum(bool(amounts(hide_days(i.text))) for i in found.items) < 0.8 * len(found.items):
            return None
        parts.append((name, found))
    rows = [(f"{name}, {i.group}" if i.group else name, i.text) for name, found in parts for i in found.items]
    first = parts[0][1]
    return Listing("rows" if first.kind == "rows" else "lines", [Item(str(n + 1), text, group) for n, (group, text) in enumerate(rows)], message,
                   header=first.header, mark=first.mark, left="\n".join(found.left for _, found in parts if found.left))


def _entries(message: str, files: Sequence[Tuple[str, str]]) -> Optional[Listing]:
    """The entries of several files of the same build, such as delivery slips: "Carrots - 8 crates". The group of an entry is its file.

    What every file has (its title, "Driver: ...") and its date are no entries; a line with one amount always is one. When the files have the same fields in the same
    places ("Invoice 98", "TOTAL 45.00"), each file is one thing, and this is no list of entries.
    """
    if len(files) < 3:
        return None
    texts = [[line.strip() for line in tidy(text).split("\n") if line.strip()] for _, text in files]

    def numbers(line: str) -> int:
        return len(amounts(hide_days(line)))

    def in_all(form: Callable[[str], str]) -> Set[str]:
        return set.intersection(*({form(line) for line in lines} for lines in texts)) - {""}

    def shape(line: str) -> str:
        return re.sub(r"\d", "9", plain(line))

    def label(line: str) -> str:
        return plain(line.split(":")[0]) if ":" in line and not numbers(line) else ""
    shapes, labels = in_all(shape), in_all(label)
    items: List[Item] = []
    left: List[str] = []
    heads: List[List[str]] = []                              # the words in front of the number of each entry
    for (name, _), lines in zip(files, texts):
        dates = [line for line in lines if find_dates(line) and not numbers(line)]
        kept = [line for line in lines if line not in dates and (numbers(line) == 1 or shape(line) not in shapes) and label(line) not in labels]
        good = [line for line in kept if len(line) <= 80 and numbers(line) == 1]
        if len(good) < max(3, 0.8 * len(kept)):
            return None
        left += [line for line in lines if line not in kept]
        heads.append([re.match(r"\D*", plain(line)).group().strip() for line in kept])
        items += [Item(str(len(items) + n), line, f"{name}, {dates[0]}" if len(dates) == 1 else name) for n, line in enumerate(kept, 1)]
    for same_place in list(zip(*heads)) + list(zip(*(h[::-1] for h in heads))):
        if same_place[0] and len(set(same_place)) == 1:
            return None
    return Listing("lines", items, message, left="\n".join(dict.fromkeys(left)))


def _sections(found: Listing) -> bool:
    """Numbered sections of one document: long, or with numbers such as 3.1 inside."""
    if found.kind != "numbered":
        return False
    return sum(len(i.text) for i in found.items) > 700 * len(found.items) or any(re.search(r"^\s*\d{1,3}\.\d{1,3}\.?\s", i.text, re.M) for i in found.items)


def _loose(found: Listing) -> bool:
    """Is there a line between one-line items that belongs to none of them: "(from here on it is the firm's)"?"""
    if found.kind not in ("numbered", "bullets"):
        return False
    longer = [i.text.split("\n") for i in found.items if "\n" in i.text]
    if len(longer) > 0.3 * len(found.items):
        return False
    return any(b.strip() and not b[0].isspace() and not (b[0].islower() and not re.search(r"[.!?:;]\s*$", a)) for item in longer for a, b in zip(item, item[1:]))


def _titled(found: Listing) -> None:
    """"Costs in May" or "Costs 2025" above lines with amounts is a title and no entry. The person is told, since it could be an entry without its amount."""
    if found.kind != "lines" or len(found.items) < 5 or found.grouped:
        return
    line, rest = found.items[0].text, [i.text for i in found.items[1:]]
    priced = [bool(amounts(hide_days(r))) for r in rest]
    if line[0].isdigit() or not all(re.fullmatch(r"(?:19|20)\d\d", a.raw) and not a.unit for a in amounts(hide_days(line))):
        return
    sure = line.endswith(":") and not any(r.endswith(":") for r in rest)
    if all(priced) or sum(priced) >= 0.8 * len(rest) and (sure or hide_days(line) != line and not any(hide_days(r) != r for r in rest)):
        found.before = "\n".join(part for part in (found.before.rstrip(), line) if part)
        found.left = "" if sure else line
        found.items = [replace(item, name=str(n + 1)) for n, item in enumerate(found.items[1:])]


def _own_words(found: Listing) -> bool:
    """Find the person's words when they stand directly above or below plain lines. False: there are none."""
    if found.instruction:
        return True
    if found.kind != "lines":
        return False
    for at in (0, -1):
        line, rest = found.items[at].text, [i.text for i in (found.items[1:] if at == 0 else found.items[:-1])]
        with_amount = sum(bool(amounts(hide_days(r))) for r in rest) / len(rest)
        words = len(line.split())
        if line.endswith("?") or with_amount >= 0.8 and not amounts(hide_days(line)) or words >= 3 and words >= 2 * sorted(len(r.split()) for r in rest)[len(rest) // 2]:
            found.items = [Item(str(i + 1), r) for i, r in enumerate(rest)]
            if at == 0:
                found.before = line
            else:
                found.after = line
            return len(rest) >= 4
    return False


def questions(message: str) -> Optional[Listing]:
    """Several questions in one message, or None. Whether the person wants them answered is not decided here.

    Nothing may be lost: a line between the questions that asks nothing itself ("write 40 in words") is a
    point like the others when the list is marked, and otherwise a reason to leave the message whole.
    """
    lines = tidy(message).split("\n")
    marked = _marked(lines)
    if marked and marked.kind in ("numbered", "bullets") and any("?" in item.text for item in marked.items):
        asks = sum("?" in item.text for item in marked.items)
        good = 2 <= len(marked.items) <= 20 and asks >= len(marked.items) / 3 and all(len(item.text) <= 1200 for item in marked.items)
        return marked if good else None
    ends = [i for i, line in enumerate(lines) if line.strip().endswith("?")]
    above, below = ([line.strip() for line in part if line.strip()] for part in (lines[:ends[0]] if ends else [], lines[ends[-1] + 1:] if ends else []))
    inside = len(above) > 3 or any(line.endswith(":") for line in above[:-1])     # "Translate this:", and then a letter that also asks something
    if 2 <= len(ends) <= 20 and len(below) <= 1 and not inside and all(i in ends or not lines[i].strip() for i in range(ends[0], ends[-1])) and all(lines[i].count("?") <= 2 for i in ends):
        return Listing("questions", [Item(str(k + 1), lines[i].strip()) for k, i in enumerate(ends)],
                       "\n".join(lines[:ends[0]]), "\n".join(lines[ends[-1] + 1:]))
    if message.count("?") >= 3 and len(message) <= 4000:         # all in one paragraph
        blocks = [m.span() for m in re.finditer(r"\S(?:.|\n(?!\s*\n))*", message)]
        for a, b in blocks:
            some = re.findall(r"[^?]*\?+[\"'\u201d\u201c\u00bb)]*", message[a:b])
            if any(line.rstrip().endswith((":", ",")) for line in message[a:b].split("\n")[:-1]):
                continue                                     # "Translate this:", "Dear Mr Smith,": a text of somebody else begins there
            if len(some) >= 3 and len(some) <= 20 and "".join(some).strip() == message[a:b].strip() and \
                    len(re.findall(r"[.!]\s+\S", message[a:b])) <= 1 and "?" not in message[:a] + message[b:]:
                return Listing("questions", [Item(str(k + 1), re.sub(r"\s+", " ", s).strip()) for k, s in enumerate(some)], message[:a], message[b:])
    return None


DASHES = re.compile(r"\s*([-=*_~#+])(?:\s?\1){2,}\s*")


def question_in(message: str, which: Optional[Callable[[str, str], Optional[int]]] = None) -> Tuple[str, List[Tuple[int, int]]]:
    """A long text pasted together with the person's own words: (these words, where they stand).

    People write them first or last, now and then behind a line of dashes, and the form of the answer
    below them. When nothing shows where they are, `which` may choose between the first and the last
    paragraph (0 or 1); otherwise both are taken, and the list of places is empty.
    """
    blocks = [m.span() for m in re.finditer(r"\S(?:.|\n(?!\s*\n))*", message)]
    if len(blocks) < 3:
        blocks = [m.span() for m in re.finditer(r"\S.*", message)]
    if len(blocks) < 2:
        return message[:700] + (" ... " + message[-700:] if len(message) > 1400 else ""), []
    many = min(4, len(blocks) // 2)
    first, sure = _own(message, blocks[:many], -1)
    last, sure_too = _own(message, blocks[::-1][:many], 0)
    if sure >= 2 > sure_too or sure_too >= 2 > sure:         # a question deep inside only counts when there is nothing better
        first, last = (first, 0) if sure >= 2 else (0, last)
    if first or last:
        own = blocks[:first] + (blocks[-last:] if last else [])
        clear = blocks[:first] if sure >= 2 or not last else []
        clear = clear + (blocks[-last:] if last and (sure_too == 3 or not clear) else [])
        return _joined(message, own, blocks), clear
    ends = [b for b in (blocks[0], blocks[-1]) if b[1] - b[0] <= 900]
    chosen = which(*(message[a:b] for a, b in ends)) if which and len(ends) == 2 else 0 if len(ends) == 1 else None
    if chosen in (0, 1):
        return message[slice(*ends[chosen])], [ends[chosen]]
    return (_joined(message, ends, blocks) if ends else message[:500] + " ... " + message[-500:]), []


def _own(message: str, some: Sequence[Tuple[int, int]], edge: int) -> Tuple[int, int]:
    """How many paragraphs, counted from the edge of a message, are the person's own words, and how sure that is.

    3: a line of dashes or the empty form of an answer. 2: a question or a colon right at the edge. 1: a question further in.
    """
    count = sure = letters = 0
    for k, (a, b) in enumerate(some):
        letters += b - a
        if b - a > 1200 or letters > 2400:
            break
        lines = message[a:b].split("\n")
        if DASHES.fullmatch(lines[edge]):
            inside = k + (len(lines) > 1)
            return (inside, 3) if inside else (0, 0)
        form = _form(lines) or _form(lines[1:]) and len(lines) > 2
        if form or "?" in message[a:b] or message[a:b].rstrip().endswith(":"):
            count, sure = k + 1, max(sure, 3 if form else 2 if k == 0 else 1)
    return count, sure


def _joined(message: str, own: Sequence[Tuple[int, int]], blocks: Sequence[Tuple[int, int]]) -> str:
    out = ""
    for k, (a, b) in enumerate(own):
        gap = k and any(own[k - 1][1] <= x < a for x, _ in blocks)
        out += ("\n\n[here stands the long text]\n\n" if gap else "\n\n" if k else "") + message[a:b]
    return "\n".join(line for line in out.split("\n") if not DASHES.fullmatch(line)).strip()


def count_numbers(text: str) -> int:
    """Amounts and times of the day; no dates, and not the numbers in front of a list's items."""
    text = hide_days(re.sub(r"^\s*\(?\d{1,3}[.):]\)?(?=\s)", " ", text, flags=re.M))
    return len(amounts(text)) + len(re.findall(r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])", text))


# ----------------------------------------------------------------------------------------- pieces

@dataclass
class Piece:
    index: int
    start: int
    end: int
    title: str = ""                   # the headings above it


_HEADING = re.compile(r"^(?:#{1,6}\s+.+|(?:(?:chapter|section|article|art|part|annex|appendix|capitol(?:ul)?|articol(?:ul)?|sec\u021biunea|anexa|cap\u00edtulo|art\u00edculo|kapitel|abschnitt|chapitre)\b\.?\s*)[\divxlc]+\b.{0,100}|\d{1,2}(?:\.\d{1,2}){0,3}\.?\s+\S.{0,90}|[A-Z\u00c0-\u00de0-9][A-Z\u00c0-\u00de0-9 ,.&'()/-]{4,80})$", re.I)


def _heading(line: str) -> bool:
    line = line.strip()
    if not line or len(line) > 110 or line.endswith((".", ",", ";")) and not re.match(r"\d", line):
        return False
    if re.match(r"#{1,6}\s", line):
        return True
    found = _HEADING.match(line)
    return bool(found) and (line.upper() == line or not line.endswith((".", ";", ",")) and bool(re.match(r"\w+\.?\s*[\divxlc]+\b|\d", line, re.I)) and len(line.split()) <= 14)


_LETTER = re.compile(r"^(?=.{0,110}$)(?=.*(?:\d{4}|\d{1,2}[:.]\d{2}))(?:(?:on|le|am|pe|el|il|op|den)\b.*:|\[?\d{1,2}[:.]\d{2}\]?.{1,60}:|(?:from|de la|von|date|data|sent)\s*:.*)$", re.I)


def headings(text: str) -> List[Tuple[int, str]]:
    """Where each heading stands, with those above it: (place, "Contract > 2 Pets"). Heads of e-mails count too."""
    out: List[Tuple[int, str]] = []
    open_: Dict[int, str] = {}
    for m in re.finditer(r"[^\n]+", text):
        line = m.group().strip()
        if _heading(line):
            level = len(line) - len(line.lstrip("#")) if line.startswith("#") else 1 if not re.match(r"\d", line) else 2 + line.split()[0].strip(".").count(".")
        elif len(line) <= 110 and _LETTER.match(line):
            level = 9
        else:
            continue
        open_ = {k: v for k, v in open_.items() if k < level}
        open_[level] = line.lstrip("# ").strip()
        out.append((m.start(), " > ".join(open_[k] for k in sorted(open_))))
    return out


def title_at(heads: Sequence[Tuple[int, str]], place: int) -> str:
    at = bisect.bisect_right([p for p, _ in heads], place)
    return heads[at - 1][1] if at else ""


def pieces(text: str, size: int, chapter: float = 0.4) -> List[Piece]:
    """Cut a text into pieces of at most `size` characters at headings, paragraphs, lines or sentences.

    A heading begins a new piece as soon as the piece before it is filled to the share `chapter`.
    Together the pieces cover the whole text: nothing is ever left out.
    """
    size = max(200, size)
    units: List[Tuple[int, int]] = []                        # paragraphs as (start, end), gaps included in the next
    at = 0
    for gap in re.finditer(r"\n\s*\n", text):
        units.append((at, gap.end()))
        at = gap.end()
    units.append((at, len(text)))

    def cut(start: int, end: int, marks: Sequence[str]) -> List[Tuple[int, int]]:
        if end - start <= size or not marks:
            if end - start <= size:
                return [(start, end)]
            return [(i, min(end, i + size)) for i in range(start, end, size)]
        out, here = [], start
        for found in re.finditer(marks[0], text[start:end]):
            stop = start + found.end()
            if stop > here:
                out += cut(here, stop, marks[1:])
                here = stop
        if here < end:
            out += cut(here, end, marks[1:])
        return out

    small = [part for start, end in units if end > start for part in cut(start, end, (r"\n", r"(?<=[.!?\u2026])\s+", r"\s+"))]
    heads = headings(text)
    begins = {p for p, _ in heads}
    out: List[Piece] = []
    begin, stop = None, 0
    for start, end in small:
        full = begin is not None and end - begin > size
        fresh = begin is not None and start in begins and stop - begin > size * chapter   # a new chapter starts its own piece
        if full or fresh:
            out.append(Piece(len(out), begin, stop, title_at(heads, begin)))
            begin = None
        if begin is None:
            begin = start
        stop = end
    if begin is not None:
        out.append(Piece(len(out), begin, stop, title_at(heads, begin)))
    return out


# ----------------------------------------------------------------------------------------- search

def plain(text: str) -> str:
    """Lower case without accents, for comparing."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def _stems(text: str) -> Counter:
    """Words, and with half the weight their first four letters: "invoices" finds "invoice", "c\u00e2inele" finds "c\u00e2ini"."""
    out: Counter = Counter()
    for word in re.findall(r"\w+", plain(text)):
        if len(word) >= 3 or word.isdigit():
            out[word] += 1
        if len(word) >= 5 and word.isalpha():
            out[word[:4] + "~"] += 1
    return out


def rank(texts: Sequence[str], query: str) -> List[Tuple[int, float]]:
    """Which texts share the most telling words with the question (BM25), best first."""
    bags = [_stems(t) for t in texts]
    lengths = [sum(b.values()) or 1 for b in bags]
    usual = sum(lengths) / max(1, len(lengths))
    seen_in = Counter(word for bag in bags for word in bag)
    asked = _stems(query)
    scores = []
    for i, bag in enumerate(bags):
        score = 0.0
        for word in asked:
            times = bag.get(word, 0)
            if times:
                rare = math.log(1 + (len(bags) - seen_in[word] + 0.5) / (seen_in[word] + 0.5))
                weight = 0.5 if word.endswith("~") else 1.0
                score += weight * rare * times * 2.2 / (times + 1.2 * (0.25 + 0.75 * lengths[i] / usual))
        scores.append((i, score))
    return sorted(scores, key=lambda s: (-s[1], s[0]))


# ----------------------------------------------------------------------------------------- quotes

_SAME = {ord(a): b for a, b in {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u00ab": '"', "\u00bb": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u2011": "-", "\u00a0": " ", "\u202f": " ", "\u2009": " ",
    "\u015f": "\u0219", "\u0163": "\u021b", "\u015e": "\u0218", "\u0162": "\u021a"}.items()}


def _flat(text: str) -> Tuple[str, List[int]]:
    """The text without differences of spacing, capitals and typographic marks, and where each character came from."""
    out: List[str] = []
    where: List[int] = []
    gap = True
    for i, c in enumerate(text.translate(_SAME)):
        if c.isspace() or c in "*_`#|>":
            if not gap:
                out.append(" ")
                where.append(i)
            gap = True
            continue
        low = c.lower()
        out.append(low if len(low) == 1 else c)
        where.append(i)
        gap = False
    return "".join(out), where


class Source:
    """A text in which quotes are looked up."""

    def __init__(self, text: str):
        self.text = text
        self.flat, self.where = _flat(text)

    def find(self, quote: str, close: float = 0.88) -> Optional[Tuple[int, int, bool]]:
        """(start, end, exact) of a quote in the source, or None.

        Small models change a word here and there. A passage that is nearly the same is accepted only
        if it has the same numbers and the same "not", and the caller then shows the source's own words.
        """
        wanted = _flat(quote)[0].strip(" .\"'\u2026,;:")
        if len(wanted) < 2:
            return None
        at = self.flat.find(wanted)
        while at >= 0:                                       # whole words only: "5 lei" is not in "15 lei"
            end = at + len(wanted)
            left = at == 0 or not (self.flat[at - 1].isalnum() and wanted[0].isalnum())
            right = end >= len(self.flat) or not (self.flat[end].isalnum() and wanted[-1].isalnum())
            if left and right:
                return self.where[at], self.where[end - 1] + 1, True
            at = self.flat.find(wanted, at + 1)
        if len(wanted) < 25 or len(wanted) > 1500:
            return None
        return self._near(wanted, close)

    def everywhere(self, quote: str) -> List[Tuple[int, int]]:
        """Every place where exactly these words stand."""
        wanted = _flat(quote)[0].strip(" .\"'\u2026,;:")
        out, at = [], self.flat.find(wanted) if len(wanted) >= 2 else -1
        while at >= 0:
            out.append((self.where[at], self.where[at + len(wanted) - 1] + 1))
            at = self.flat.find(wanted, at + len(wanted))
        return out

    def _near(self, wanted: str, close: float) -> Optional[Tuple[int, int, bool]]:
        words = [w for w in re.findall(r"\w+", wanted) if len(w) >= 4] or re.findall(r"\w+", wanted)
        votes: Counter = Counter()
        for word in set(words):
            offset = wanted.find(word)
            for found in list(re.finditer(re.escape(word), self.flat))[:200]:
                votes[(found.start() - offset) // 40] += 1
        best = None
        for spot, _ in votes.most_common(6):
            begin = max(0, spot * 40 - 40)
            window = self.flat[begin:begin + len(wanted) + 120]
            blocks = [b for b in difflib.SequenceMatcher(None, wanted, window, autojunk=False).get_matching_blocks() if b.size >= 3]
            if not blocks:
                continue
            start, end = blocks[0].b - min(blocks[0].a, blocks[0].b), blocks[-1].b + blocks[-1].size + (len(wanted) - blocks[-1].a - blocks[-1].size)
            start, end = max(0, start), min(len(window), end)
            same = window[start:end]
            score = difflib.SequenceMatcher(None, wanted, same, autojunk=False).ratio()
            if score >= close and (best is None or score > best[0]) and _same_facts(wanted, same):
                best = (score, begin + start, begin + end)
        if best is None:
            return None
        start, end = best[1], best[2]
        while start > 0 and self.flat[start - 1].isalnum():
            start -= 1
        while end < len(self.flat) and self.flat[end].isalnum():
            end += 1
        return self.where[start], self.where[end - 1] + 1, False


_NOT = {"not", "no", "never", "without", "nu", "niciodata", "fara", "nici", "sin", "nunca", "nicht", "kein", "keine", "ohne", "pas", "jamais", "sans", "aucun"}


def _same_facts(a: str, b: str) -> bool:
    def facts(text: str) -> Tuple[List[str], List[str]]:
        words = re.findall(r"\w+", plain(text))
        return sorted(re.findall(r"\d+", text)), sorted(w for w in words if w in _NOT)
    return facts(a) == facts(b)
