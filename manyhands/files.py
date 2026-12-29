"""Get the plain text out of the files people have. Nothing leaves the computer and nothing in a file is run."""

from __future__ import annotations

import datetime
import html.parser
import io
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as xml
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from typing import List, Optional, Tuple

from .amounts import MONEY
from .letters import table_of

MOST_TEXT = 20_000_000                 # characters; far more than any model here could read in a day
MOST_XML = 80 * 1024 ** 2


class CannotRead(ValueError):
    """The reason, in words for the person."""


def read_text(name: str, data: bytes) -> str:
    """The text of a file, from its content and ending. Raises CannotRead."""
    ending = name.lower().rpartition(".")[2] if "." in name else ""
    if data.startswith(b"%PDF"):
        text = _pdf(data)
    elif data.startswith(b"PK"):
        text = _office(name, data)
    elif data.startswith(b"\xd0\xcf\x11\xe0"):
        raise CannotRead(f"{name}: this is an old Office file. Save it as .docx, .xlsx or .txt first.")
    elif ending in ("html", "htm", "xhtml") or re.match(rb"\s*(<!doctype html|<html)", data[:300], re.I):
        text = _html(decode(data))
    elif b"\x00" in data[:4000] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise CannotRead(f"{name}: this is not a text file.")
    else:
        text = decode(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if not text.strip():
        raise CannotRead(f"{name}: no text was found in it. It may be a scan, which is a picture of text.")
    if len(text) > MOST_TEXT:
        raise CannotRead(f"{name}: this file is too long.")
    return text


def decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(table_of(data), "replace")


class _Page(html.parser.HTMLParser):
    BREAKS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol", "blockquote", "pre"}
    HIDDEN = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in ("td", "th"):
            self.out.append("\t")
        elif tag in self.BREAKS:
            self.out.append("\n")
        if tag in ("h1", "h2", "h3", "h4"):
            self.out.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BREAKS and tag != "br":
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.out.append(re.sub(r"\s+", " ", data))


def _html(text: str) -> str:
    page = _Page()
    try:
        page.feed(text)
        page.close()
    except (AssertionError, NotImplementedError):            # Python 3.9 gives up at "<![something["
        raise CannotRead("this web page has an unusual form and could not be read.") from None
    lines = [re.sub(r" *\t *", "\t", line).strip() for line in "".join(page.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _part(box: zipfile.ZipFile, name: str) -> Optional[xml.Element]:
    try:
        item = box.getinfo(name)
    except KeyError:
        return None
    if item.file_size > MOST_XML:
        raise CannotRead("this file is too big to read.")
    with box.open(item) as handle:
        raw = handle.read(MOST_XML + 1)
    if len(raw) > MOST_XML or b"<!DOCTYPE" in raw[:4000] or b"<!ENTITY" in raw:      # no Office program writes these
        raise CannotRead("this file has an unusual form and was not opened.")
    return xml.fromstring(raw)


def _office(name: str, data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            for part, reader in (("word/document.xml", _word), ("xl/workbook.xml", None), ("content.xml", _open_document)):
                root = _part(box, part)
                if root is not None:
                    return reader(root) if reader else _excel(box)
            if "ppt/presentation.xml" in box.namelist():
                return _slides(box)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, xml.ParseError, RuntimeError, NotImplementedError, ArithmeticError, ValueError, KeyError) as problem:
        raise CannotRead(f"{name}: {problem if isinstance(problem, CannotRead) else 'this file is damaged or locked with a password.'}") from None
    raise CannotRead(f"{name}: this kind of file cannot be read yet.")


def _local(node: xml.Element) -> str:
    return node.tag.rpartition("}")[2] if isinstance(node.tag, str) else ""


def _words(node: xml.Element) -> str:
    """The text of a paragraph or a cell, for Word, Excel, PowerPoint and LibreOffice alike."""
    out: List[str] = []

    def walk(part: xml.Element) -> None:
        kind = _local(part)
        if kind in ("Fallback", "annotation", "instrText", "delText", "rPh"):         # the same text once more, or none that is shown
            return
        if kind in ("tab", "br", "cr", "line-break"):
            out.append("\t" if kind == "tab" else "\n")
        elif kind == "s" and part.tag.endswith("text:1.0}s"):                          # several spaces in LibreOffice
            out.append(" " * min(200, int(next((v for k, v in part.attrib.items() if k.endswith("}c")), "1"))))
        if kind == "t" or part.tag.endswith(("text:1.0}p", "text:1.0}h", "text:1.0}span", "text:1.0}a")):
            out.append(part.text or "")
        for child in part:
            walk(child)
            if part.tag.endswith(("text:1.0}p", "text:1.0}h", "text:1.0}span", "text:1.0}a")):
                out.append(child.tail or "")
    walk(node)
    return "".join(out)


def _word(root: xml.Element) -> str:
    room = _Room()

    def blocks(node: xml.Element) -> List[str]:
        out = []
        for part in node:
            kind = _local(part)
            if kind == "p":
                style = next((v for s in part.iter() if _local(s) == "pStyle" for v in s.attrib.values()), "")
                level = re.match(r"(?:Heading|Titlu|berschrift|Titre)\s?(\d)", style, re.I)
                body = _words(part).strip()
                out.append(("#" * int(level.group(1)) + " " if level and body else "") + body)
            elif kind == "tbl":
                rows = [[re.sub(r"\s+", " ", " ".join(room.text(_words(p)) for p in cell.iter() if _local(p) == "p")).strip() for cell in row if _local(cell) == "tc"] for row in part if _local(row) == "tr"]
                out.append("\n".join("\t".join(row) for row in rows))
            elif kind in ("body", "sdt", "sdtContent"):
                out += blocks(part)
        return out
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(blocks(root)))


def _slides(box: zipfile.ZipFile) -> str:
    out, room = [], _Room()
    for name in sorted((n for n in box.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1])):
        root = _part(box, name)
        lines = [room.text(_words(p)).strip() for p in root.iter() if _local(p) == "p"] if root is not None else []
        out.append(f"# Slide {len(out) + 1}\n" + "\n".join(line for line in lines if line))
    return "\n\n".join(out)


# ------------------------------------------------------------------------------------------ tables

def _number(value: float) -> str:
    """12.5 for 12.500000000000002. Never three decimals: 1.125 would look like one thousand one hundred and twenty-five."""
    if value == int(value) and abs(value) < 1e18:
        return str(int(value))
    text = f"{value:.15g}"
    return text + "0" if re.search(r"\.\d{3}$", text) else text


def _percent(value: float) -> str:
    return f"{_number(round(value * 100, 10))}%"


class _Room:
    """How much text one file may still give. A few letters of a file can stand for a million cells, so it is counted before the text is built."""

    def __init__(self) -> None:
        self.left = MOST_TEXT

    def take(self, letters: int) -> None:
        self.left -= letters
        if self.left < 0:
            raise CannotRead("this file is too long.")

    def text(self, words: str) -> str:
        """A paragraph. One inside another comes with both of them."""
        self.take(len(words))
        return words

    def row(self, cells: List[str], times: int = 1) -> List[str]:
        """A row that comes so many times, without the empty cells at its end."""
        self.take(times * sum(map(len, cells)))
        while cells and not cells[-1].strip():
            cells.pop()
        self.take(times * len(cells))
        return cells


def _sheets(sheets: List[Tuple[str, List[List[str]]]], room: _Room) -> str:
    """Tables with a tab between the cells. With several sheets each has its name above it, like a heading. The rows come from room.row()."""
    sheets = [(name, [row for row in rows if row]) for name, rows in sheets]
    sheets = [(name, rows) for name, rows in sheets if rows]
    out = []
    for name, rows in sheets:
        room.take(len(name) + 4)
        lengths = Counter(map(len, rows))
        for width in sorted(lengths, reverse=True):          # one note far to the right of a long table: the other rows get the next smaller width
            more = sum((width - length) * times for length, times in lengths.items() if length < width)
            if more <= room.left:
                break
        room.take(more)
        out.append((f"# {name}\n" if len(sheets) > 1 else "") + "\n".join("\t".join(" ".join(cell.split()) for cell in row) + "\t" * (width - len(row)) for row in rows))
    return "\n\n".join(out)


def _open_document(root: xml.Element) -> str:
    room = _Room()

    def attribute(node: xml.Element, name: str) -> str:
        return next((v for k, v in node.attrib.items() if k.endswith("}" + name)), "")

    def value(cell: xml.Element) -> str:
        kind, number = attribute(cell, "value-type"), attribute(cell, "value")
        if kind == "date":
            return attribute(cell, "date-value").replace("T00:00:00", "").replace("T", " ")
        if kind == "time":
            found = re.match(r"PT(\d+)H(\d+)M", attribute(cell, "time-value"))
            return f"{int(found.group(1)):02d}:{found.group(2)}" if found else ""
        if kind in ("float", "currency", "percentage") and re.fullmatch(r"-?[\d.]+(?:[eE][-+]?\d+)?", number):
            return _percent(float(number)) if kind == "percentage" else f"{_number(float(number))} {attribute(cell, 'currency')}".strip()
        return " ".join(_words(p) for p in cell if _local(p) == "p")

    def rows(table: xml.Element) -> List[List[str]]:
        out: List[List[str]] = []
        for row in (r for r in table.iter() if _local(r) == "table-row"):
            cells: List[str] = []
            for cell in (c for c in row if _local(c) in ("table-cell", "covered-table-cell")):
                cells += [value(cell)] * min(500 - min(len(cells), 500), int(attribute(cell, "number-columns-repeated") or 1))
            times = max(0, min(1000, int(attribute(row, "number-rows-repeated") or 1))) if any(cells) else 1
            out += [room.row(cells, times)] * times
        return out

    def blocks(node: xml.Element) -> List[str]:
        out = []
        for part in node:
            kind = _local(part)
            if kind == "h":
                out.append("#" * min(6, int(attribute(part, "outline-level") or 1)) + " " + _words(part))
            elif kind == "p":
                out.append(_words(part))
            elif kind == "table":
                out.append(_sheets([("", rows(part))], room))
            elif kind not in ("annotation", "tracked-changes", "forms", "sequence-decls"):
                out += blocks(part)
        return out
    book = next((n for n in root.iter() if _local(n) == "spreadsheet"), None)
    if book is not None:
        return _sheets([(attribute(sheet, "name"), rows(sheet)) for sheet in book if _local(sheet) == "table"], room)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocks(root) if b.strip()))


def _formats(box: zipfile.ZipFile) -> List[str]:
    """How each kind of cell of a workbook shows its number: "date", "time", "both", "hours", "%", a currency, or ""."""
    root = _part(box, "xl/styles.xml")
    if root is None:
        return []
    own = {n.get("numFmtId"): n.get("formatCode") or "" for n in root.iter() if _local(n) == "numFmt"}
    known = {**dict.fromkeys((9, 10), "%"), **dict.fromkeys((14, 15, 16, 17, *range(27, 32), 36, *range(50, 59)), "date"), **dict.fromkeys((18, 19, 20, 21, 32, 33, 34, 35, 45, 47), "time"), 22: "both", 46: "hours"}

    def kind(number: str) -> str:
        code = own.get(number)
        if code is None:
            return known.get(int(number or 0), "")
        first = code.split(";")[0]
        if re.search(r"\[h+\]", first, re.I):
            return "hours"
        bare = re.sub(r"\[[^\]]*\]|\"[^\"]*\"|\\.|_.|\*.", "", first)
        if "%" in bare:
            return "%"
        date, time_ = re.search(r"[dy]", bare, re.I) or re.search(r"m", bare, re.I) and not re.search(r"[hs]", bare, re.I), re.search(r"[hs]", bare, re.I)
        if (date or time_) and "general" not in bare.lower():
            return "both" if date and time_ else "date" if date else "time"
        money = re.search(r"\[\$([^\]\-]+)", first) or re.search(r"\"\s*([^\"\d]{1,5}?)\s*\"", first) or re.search(r"([$\u20ac\u00a3])", bare)
        return money.group(1).strip() if money and money.group(1).strip().lower() in MONEY else ""
    cells = next((n for n in root if _local(n) == "cellXfs"), None)
    return [kind(x.get("numFmtId") or "0") for x in cells if _local(x) == "xf"] if cells is not None else []


def _shown(raw: str, how: str, first_day: datetime.datetime) -> str:
    """The number of an Excel cell the way a person sees it. A date is stored as a count of days."""
    try:
        value = float(raw)
    except ValueError:
        return raw
    if how == "%":
        return _percent(value)
    if how == "hours":
        minutes = round(value * 1440)
        return f"{minutes // 60}:{minutes % 60:02d}"
    if how in ("date", "time", "both") and 0 <= value < 2_958_466:
        moment = first_day + datetime.timedelta(minutes=round(value * 1440))
        return moment.strftime("%H:%M") if how == "time" else moment.strftime("%Y-%m-%d" if how == "date" else "%Y-%m-%d %H:%M")
    return f"{_number(value)} {how}" if how and how not in ("date", "time", "both") else _number(value)


def _excel(box: zipfile.ZipFile) -> str:
    shared = _part(box, "xl/sharedStrings.xml")
    words = [_words(item) for item in shared if _local(item) == "si"] if shared is not None else []
    formats, book = _formats(box), _part(box, "xl/workbook.xml")
    first_day = datetime.datetime(1899, 12, 30)
    names: List[Tuple[str, str]] = []                        # (name of the sheet, its file), in the order of the workbook, without hidden ones
    if book is not None:
        if any(n.get("date1904") in ("1", "true") for n in book.iter() if _local(n) == "workbookPr"):
            first_day = datetime.datetime(1904, 1, 1)
        links = _part(box, "xl/_rels/workbook.xml.rels")
        files = {n.get("Id"): "xl/" + (n.get("Target") or "").replace("/xl/", "").lstrip("/") for n in links} if links is not None else {}
        for n in (n for n in book.iter() if _local(n) == "sheet"):
            file = files.get(next((v for k, v in n.attrib.items() if k.endswith("}id")), ""))
            if file in box.namelist() and file not in (f for _, f in names) and not (n.get("state") or "").lower().endswith("hidden"):
                names.append((n.get("name") or "", file or ""))
    if not names:
        files_ = sorted((n for n in box.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
        names = [(f"Sheet {i + 1}", n) for i, n in enumerate(files_)]
    out, room = [], _Room()
    for name, file in names:
        root = _part(box, file)
        lines = []
        for row in (r for r in root.iter() if _local(r) == "row") if root is not None else ():
            cells: List[str] = []
            for cell in (c for c in row if _local(c) == "c"):
                place = re.match(r"[A-Z]+", cell.get("r", ""))
                column = 0
                for letter in place.group() if place else "":
                    column = column * 26 + ord(letter) - 64
                while place and len(cells) < min(column, 500) - 1:
                    cells.append("")
                value, kind = next((v.text or "" for v in cell.iter() if _local(v) == "v"), ""), cell.get("t")
                if kind == "s":
                    value = words[int(value)] if value.isdigit() and int(value) < len(words) else value
                elif kind == "inlineStr":
                    value = _words(cell)
                elif kind == "b":
                    value = "yes" if value == "1" else "no"
                elif kind in (None, "n") and value:
                    style = cell.get("s") or "0"
                    value = _shown(value, formats[int(style)] if style.isdigit() and int(style) < len(formats) else "", first_day)
                cells.append(value)
            lines.append(room.row(cells))
        out.append((name, lines))
    return _sheets(out, room)


_MAC = """ObjC.import("PDFKit"); function run(argv) { const d = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));
if (d.isNil() || d.isLocked) return "LOCKED"; const out = []; for (let i = 0; i < d.pageCount; i++) out.push(ObjC.unwrap(d.pageAtIndex(i).string) || ""); return out.join("\\n\\n"); }"""


def _pdf(data: bytes) -> str:
    """With what the system already has: pdftotext where it is installed, on a Mac its own PDF reader."""
    tool = shutil.which("pdftotext")
    if not tool and sys.platform != "darwin":
        raise CannotRead("PDF files need the free program pdftotext (part of 'poppler') on this computer. Or copy the text out of the PDF and paste it.")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "file.pdf"
        file.write_bytes(data)
        command = [tool, "-layout", "-enc", "UTF-8", str(file), "-"] if tool else ["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC, str(file)]
        try:
            done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            raise CannotRead("this PDF could not be read.") from None
    text = done.stdout.decode("utf-8", "replace")
    if done.returncode or text.strip() == "LOCKED":
        raise CannotRead("this PDF could not be opened. It may be locked with a password.")
    return text.replace("\f", "\n\n")
