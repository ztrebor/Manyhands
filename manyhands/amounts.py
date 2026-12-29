"""Numbers, units and dates the way people write them: 1.234,50 lei, $1,234.50, 12.03.2024, 2 h 30.

The same digits can mean two things: 1.850 is 1850 in a Romanian bill and 1.85 in an English table.
One text is always read in one way, and the way is taken from the text itself.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

MONEY = {"lei", "leu", "ron", "eur", "euro", "euros", "usd", "dollar", "dollars", "dolari", "gbp", "pound", "pounds", "lire", "chf", "franci", "sek", "nok",
         "dkk", "kr", "pln", "zl", "z\u0142", "czk", "k\u010d", "huf", "ft", "bgn", "\u043b\u0432", "jpy", "yen", "inr", "rs", "cad", "aud", "mdl", "bani", "cents",
         "\u20ac", "$", "\u00a3", "\u00a5", "\u20b9"}
SAME_UNIT = {"leu": "lei", "ron": "lei", "eur": "euro", "euros": "euro", "\u20ac": "euro", "usd": "$", "dollar": "$", "dollars": "$", "dolari": "$", "gbp": "\u00a3",
             "pound": "\u00a3", "pounds": "\u00a3", "gr": "g", "grame": "g", "litri": "l", "litru": "l", "hours": "h", "hour": "h", "hrs": "h", "ore": "h", "ora": "h",
             "minute": "min", "minutes": "min", "mins": "min", "bucati": "buc", "pieces": "pcs", "piece": "pcs"}
MEASURES = {"%", "kg", "g", "gr", "grame", "mg", "t", "l", "litri", "litru", "ml", "cl", "dl", "km", "m", "cm", "mm", "mp", "m2", "h", "hour", "hours", "hrs", "ore",
            "ora", "min", "mins", "minute", "minutes", "sec", "s", "buc", "bucati", "pcs", "piece", "pieces", "kwh", "gb", "mb"}

_CURRENCY = "(?i:" + "|".join(re.escape(w) + (r"(?!\w)" if w.isalpha() else "") for w in sorted(MONEY, key=len, reverse=True)) + ")"
_DATE = re.compile(r"(?<![\w.,/-])(?:\d{4}([-/.])\d{1,2}\1\d{1,2}|\d{1,2}([-/.])\d{1,2}\2(?:\d{4}|\d{2}))(?![\w/-]|[.,]\d)")
_TIME = re.compile(r"(?<![\w.,:])\d{1,2}(?::\d{2}(?::\d{2})?(?:\s?[ap]\.?m\b\.?)?|\s?[ap]m\b)(?![\w:])", re.I)
_DAY = re.compile(r"^(\W{0,6})((?:0?[1-9]|[12]\d|3[01])[./](?:0?[1-9]|1[0-2])\.?)(?=[\s,;:|)\]-]+\S)", re.M)
# Months in the languages most of our people write in. Those that are also ordinary words ("2 mai mari", "1 set") count only at the end of a phrase.
_MONTHS = (r"(?:(?:jan(?:uary|uar|uari|eiro)?|janv(?:ier)?|j\u00e4nner|ianuarie|ian|enero|gennaio|stycznia|janu\u00e1r|"
           r"feb(?:ruary|ruar|ruari|ruarie|rero|braio)?|f\u00e9vr(?:ier)?|fevereiro|lutego|febru\u00e1r|"
           r"mar(?:ch|tie|zo|\u00e7o|ca)?|m\u00e4rz|maart|m\u00e1rcius|apr(?:il|ilie|ile)?|avr(?:il)?|abr(?:il)?|kwietnia|\u00e1prilis|"
           r"maio|mayo|maggio|maja|m\u00e1jus|june?|juni|junho|junio|juin|iunie|iun|giugno|czerwca|j\u00fanius|"
           r"july?|juli|julho|julio|juil(?:let)?|iulie|iul|luglio|lipca|j\u00falius|aug(?:ust|ustus|usztus)?|agosto|ao\u00fbt|sierpnia|"
           r"sept?(?:ember|embrie|embre|iembre)?|setembro|settembre|wrze\u015bnia|szeptember|o[ck]t(?:ober|ombrie|obre|ubre)?|octubre|outubro|ottobre|pa\u017adziernika|okt\u00f3ber|"
           r"nov(?:ember|embre|iembre|embro)?|noiembrie|listopada|de[cz](?:ember|embrie|embre|embro)?|d\u00e9c(?:embre)?|dic(?:iembre|embre)?|grudnia)(?![^\W\d_])\.?|"
           r"(?-i:May|Mai|Mei)\b|(?:may|mai|mei|mars|noi|set|ago|mag|giu|lug|gen|ott|ene)\b\.?(?=\s*(?:$|[,;:)\u2013\u2014-]|\d{4}\b)))")
_NTH = r"(?:0?[1-9]|[12]\d|3[01])"
_TH = r"(?:st|nd|rd|th|er|\u00ba|\.)?"
_MONTH_DAY = re.compile(rf"(?<![\w.,])(?P<d1>{_NTH}){_TH}(?:\s+(?:of|de|di))?\s*(?P<m1>{_MONTHS})(?:,?\s+(?:de\s+|of\s+)?(?P<y1>(?:19|20)\d\d)\b)?"
                        rf"|(?<!\w)(?P<m2>{_MONTHS})\s+(?P<d2>{_NTH}){_TH}(?![\w]|[.,:]\d)(?:,?\s+(?P<y2>(?:19|20)\d\d)\b)?"
                        rf"|(?<!\w)(?P<m3>{_MONTHS})\s+(?:de\s+)?(?P<y3>(?:19|20)\d\d)(?!\d|[.,]\d|\s?{_CURRENCY})", re.I | re.M)
_MONTH_OF = {name: i + 1 for i, names in enumerate((
    "jan ian ene gen sty", "feb fev lut", "mar maa", "apr avr abr kwi", "may mai mag maj mei", "jun iun giu cze", "jul iul lug lip", "aug ago aou sie",
    "sep set wrz sze", "oct okt out ott paz", "nov noi lis", "dec dez dic gru")) for name in names.split()}
# Words for small numbers. "due" and "once" are left out: they are everyday English words as well.
_WORDS = {name: i for i, names in enumerate((
    "zero", "one un una ein eine einen uno une um uma een", "two doi doua zwei deux dos dois duas twee dwa dwie ket ketto", "three trei drei trois tres tre drie trzy harom",
    "four patru vier quatre cuatro quattro quatro cztery negy", "five cinci funf cinq cinco cinque vijf piec ot", "six sase sechs seis zes szesc", "seven sapte sieben sept siete sette sete zeven siedem",
    "eight opt acht huit ocho otto oito osiem nyolc", "nine noua neun neuf nueve nove negen dziewiec kilenc", "ten zece zehn dix diez dieci dez tien dziesiec tiz",
    "eleven unsprezece elf onze undici", "twelve doisprezece douasprezece zwolf douze doce dodici doze twaalf")) for name in names.split()}
_PART = "[\u00bc-\u00be\u2150-\u215e]"                        # one half, three quarters ...
_PAID = r"(?:(?<=[\u20ac$\u00a3\u00a5\u20b9])|(?<=[\u20ac$\u00a3\u00a5\u20b9] )|(?<=(?i:eur|usd|ron|lei|chf|gbp|sek|nok|dkk|pln|czk|huf|bgn) ))"     # right behind a currency
_CENTS = r"(?:[.,]\d+|[.,][-\u2013\u2014]{1,2}(?![\d\w]))?"        # 12.50, and 12,- for twelve and no cents
_BODY = (r"\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?(?!\d)|"            # 12,34,567.00 in India
         rf"\d{{1,3}}(?:(?:[.,'\u2019\u00a0\u202f\u2009]\d{{3}})+|(?: \d{{3}})+(?=[.,](?:\d{{1,2}}(?!\d)|[-\u2013\u2014])| ?{_CURRENCY})){_CENTS}(?!\d)|{_PAID}\d{{1,3}}(?: \d{{3}})+(?![\d.,]\d)|\d+{_CENTS}")
_NUMBER = re.compile(rf"(?<![\w.])(?<!\d,)(?<![^\W\d][-\u2212])(?:(?<![)\]])[-+\u2212\u2013](?=\d))?(?:(?:{_BODY})(?:[kK](?!\w)|\s?{_PART})?|{_PART})(?![.,]?\d)")
_MINUS = re.compile(r"(?<![\w.)\]])(?<!\d,)[-\u2212\u2013]([\u20ac$\u00a3\u00a5\u20b9]|[A-Za-z]{3})\s?$")     # -$1,200.00
_AFTER = re.compile(r"\s?(?:de\s)?([%\u20ac$\u00a3\u00a5\u20b9]|[^\W\d_]{1,8}(?![\w]))")
_BEFORE = re.compile(r"([\u20ac$\u00a3\u00a5\u20b9]|\b[A-Za-z]{3})\s?[-\u2212]?$")


@dataclass
class Amount:
    raw: str
    start: int
    end: int
    value: float
    unit: str = ""                    # "lei", "kg", "%" or ""

    @property
    def decimals(self) -> int:
        found = re.search(r"[.,](\d{1,2}|\d{4,})$", self.raw)
        return len(found.group(1)) if found else 0


@functools.lru_cache(maxsize=32)                             # the same long texts are asked about for every number of a table
def hide_dates(text: str) -> str:
    """The text with dates and times blanked out, letter by letter, so that places stay the same."""
    def blank(m: "re.Match[str]") -> str:
        return " " * len(m.group())

    def day(m: "re.Match[str]") -> str:                      # "12.03 Lidl 234,50": a day, since an amount follows
        rest = text[m.end():].split("\n", 1)[0]
        return m.group(1) + " " * len(m.group(2)) if re.search(r"\d", rest) else m.group()

    text = _TIME.sub(blank, _DATE.sub(blank, text))
    return _DAY.sub(day, text)


def hide_days(text: str) -> str:
    """The same for a day with the name of its month: "3 March", "March 3rd, 2024", "12 mai"."""
    return _MONTH_DAY.sub(lambda m: " " * len(m.group()), text)


def names_apart(text: str) -> str:
    """"Ap 1 245 lei, Ap 2 310 lei, Ap 3 198 lei", each on its own line: the first number counts the flats and is no thousand."""
    lines: Dict[str, List["re.Match[str]"]] = {}
    for m in re.finditer(r"^\W{0,3}([^\W\d_]+\.?) (\d{1,3})( )\d{3}(?!\d)", text, re.M):
        lines.setdefault(m.group(1).casefold(), []).append(m)
    out = text
    for same_word in lines.values():
        counted = [int(m.group(2)) for m in same_word]
        if len(counted) >= 3 and all(a < b for a, b in zip(counted, counted[1:])):
            for m in same_word:
                out = out[:m.start(3)] + "\t" + out[m.end(3):]
    return out


# ------------------------------------------------------------------------------------------ dates

Day = Tuple[Optional[int], Optional[int], Optional[int]]     # year, month, day; None: not said


def _bare(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c)).casefold().strip(" .")


def month_of(word: str) -> Optional[int]:
    """1 for "January", "ianuarie" and "janv.", None when it is no name of a month we know."""
    bare = _bare(word)
    if not re.fullmatch(_MONTHS, word.strip(), re.I):
        return None
    return 6 if bare.startswith("juin") else 7 if bare.startswith("juil") else _MONTH_OF.get(bare[:3])


def find_dates(text: str) -> List[Tuple[str, Set[Day]]]:
    """The dates of a text as written, each with all ways to read it: 03/04/2026 is the third of April or the fourth of March."""
    out: List[Tuple[str, Set[Day]]] = []
    for m in _DATE.finditer(text):
        a, b, c = (int(n) for n in re.findall(r"\d+", m.group()))
        ways = {(a, b, c)} if a > 31 else {(year, *pair) for year in ((c,) if c > 99 else (2000 + c, 1900 + c)) for pair in ({(b, a)} if "." in m.group() else {(b, a), (a, b)})}
        ways = {w for w in ways if 1 <= w[1] <= 12 and 1 <= w[2] <= 31}
        if ways:
            out.append((m.group(), ways))
    for m in _MONTH_DAY.finditer(text):
        day, year = m.group("d1") or m.group("d2"), m.group("y1") or m.group("y2") or m.group("y3")
        out.append((m.group().strip(" ."), {(int(year) if year else None, month_of(m.group("m1") or m.group("m2") or m.group("m3")), int(day) if day else None)}))
    out += [(m.group(), {(int(m.group(1)), int(m.group(2)), int(m.group(3)))}) for m in re.finditer(r"(\d{4})\u5e74(\d{1,2})\u6708(\d{1,2})\u65e5", text)]
    return out


def whole_numbers(text: str) -> Set[int]:
    """Numbers without decimals and thousands marks that are no piece of a longer one: 250 is not in 1.250."""
    return {int(n) for n in re.findall(r"(?<![\d.,])\d{1,15}(?![.,]?\d)", text)}


def day_there(ways: Set[Day], text: str) -> bool:
    """Does a date stand in a text, in any of the usual ways of writing it? What the text does not say beside it ("March 2026 ... on the 15th") must stand elsewhere."""
    numbers = whole_numbers(text)
    there = [way for _, some in find_dates(text) for way in some]
    for a, b in re.findall(r"(?<![\d.,/])(\d{1,2})[./](\d{1,2})(?![\d/]|\.\d)", text):           # 15.03. without a year
        there += [(None, int(b), int(a)), (None, int(a), int(b))]
    for year, month, day in ways:
        for y, m, d in there:
            if month in (m, None) and (day in (d, None) or d is None and day in numbers) and (year in (y, None) or y is None and year in numbers):
                return True
        if day and year:                                     # the name of the month in a language that is not in our list
            word = r"(?<![^\W\d_])([^\W\d_]{3,})(?![^\W\d_])"
            for m_ in re.finditer(rf"(?<!\d)0?{day}(?!\d)\D{{0,4}}{word}\D{{0,6}}{year}(?!\d)|{word}\.?\s+0?{day}(?!\d)\D{{0,4}}{year}(?!\d)", text):
                if month_of(m_.group(1) or m_.group(2)) is None:
                    return True
    return False


# ------------------------------------------------------------------------------------------ units


def _unit(text: str, start: int, end: int) -> str:
    after = _AFTER.match(text, end)
    word = after.group(1).lower() if after else ""
    if word in MONEY or word in MEASURES:
        return SAME_UNIT.get(word, word)
    before = _BEFORE.search(text[max(0, start - 5):start])
    word = before.group(1).lower() if before else ""
    return SAME_UNIT.get(word, word) if word in MONEY else ""


@functools.lru_cache(maxsize=32)
def point_of(text: str) -> Optional[str]:
    """The decimal mark this text uses, "." or ",", or None when it shows neither."""
    votes = {".": 0, ",": 0}
    for m in _NUMBER.finditer(hide_dates(text)):
        marks = re.findall(r"[.,]", m.group())
        if not marks:
            continue
        last, other = marks[-1], "," if marks[-1] == "." else "."
        if len(set(marks)) == 2:
            votes[last] += 3
        elif len(marks) > 1:
            votes[other] += 3
        elif not re.search(r"[.,]\d{3}$", m.group()) or re.match(r"\W?0[.,]", m.group()):          # 0,350 is no thousand
            votes[last] += 2
    return None if votes["."] == votes[","] else max(votes, key=lambda k: votes[k])


def value_of(raw: str, point: Optional[str], money: bool = False) -> float:
    """One written number. `money`: it stands for an amount of money, which never has three decimals."""
    raw = re.sub(r"[\s'\u2019\u00a0\u202f\u2009+]", "", raw).replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    if raw[-1:] in ("k", "K"):                               # 2k, 1.5k
        return 1000 * value_of(raw[:-1], None if re.fullmatch(r"-?\d+[.,]\d{1,3}k", raw, re.I) else point)
    if re.search(_PART + "$", raw):                          # 1 1/2 in one sign
        whole, part = raw[:-1], unicodedata.numeric(raw[-1])
        return part if not whole else -part if whole == "-" else value_of(whole, point) + (-part if whole[0] == "-" else part)
    price = re.search(r"([.,])-{1,2}$", raw)                 # 1.045,- is 1045
    if price:
        point, raw = price.group(1), raw[:price.start()]
        return float(re.sub(r"[.,]", "", raw))
    marks = re.findall(r"[.,]", raw)
    if not marks:
        return float(raw) if len(raw) <= 15 else int(raw)    # a longer number is a code, and no digit of it may change
    last = marks[-1]
    if len(set(marks)) == 2:
        point = last
    elif len(marks) > 1:
        point = "," if last == "." else "."
    elif not re.search(r"[.,]\d{3}$", raw):
        point = last                                         # 12,5 and 12.50 can be read in one way only
    elif re.match(r"-?0[.,]", raw):
        point = last
    elif money or point is None and last == ",":
        point = "," if last == "." else "."
    elif point is None:
        point = "."
    return float(raw.replace("," if point == "." else ".", "").replace(point, "."))


def amounts(text: str, point: Optional[str] = None, money: bool = False) -> List[Amount]:
    """All numbers of a text that are not dates or times. `point`: the decimal mark, if already known."""
    hidden = names_apart(hide_dates(text))
    point = point or point_of(text)
    found = [(m, _unit(hidden, *m.span())) for m in _NUMBER.finditer(hidden) if len(m.group()) <= 60]      # longer ones count nothing
    thousands = [m.group() for m, _ in found if re.fullmatch(r"[1-9]\d{0,2}[.,]\d{3}", m.group())]
    several = point is None and len(thousands) >= 2          # 1.850, 2.100, 2.350: nobody measures like that
    out = []
    for m, unit in found:
        minus = _MINUS.search(hidden[max(0, m.start() - 8):m.start()]) if m.group()[0] not in "-+\u2212\u2013" else None
        raw = "-" + m.group() if minus and (not minus.group(1).isalpha() or minus.group(1).lower() in MONEY) else m.group()
        out.append(Amount(raw, m.start(), m.end(), value_of(raw, point, money or several or unit in MONEY), unit))
    return out


@functools.lru_cache(maxsize=32)
def _marks(like: str) -> Tuple[str, str]:
    """(the decimal mark, the mark between thousands or "") of this text. Without a sign of either: 1234.5"""
    marks = re.findall(r"(?<![\d.,])\d{1,3}(?:([.,'\u2019])\d{3})+(?!\d)|(?<![\d.,])(?<!\d )\d{1,3}(?:([\u00a0\u202f ])\d{3})+(?!\d)", hide_dates(like))      # no telephone number
    marks = [a or b for a, b in marks]
    group, point = max(marks, key=marks.count, default=""), point_of(like)
    point = point or ("," if group == "." else ".")
    return point, "," if group == point == "." else "." if group == point else group


def write(value: float, like: str = "", most: int = 2) -> str:
    """A number for people, written the way the text `like` writes its own: 1037.9176 becomes 1.037,92."""
    if abs(value) < 1e-9:
        return "0"
    text = f"{abs(value):,.{most}f}"
    if not text.strip("0.,"):
        text = f"{abs(value):.2g}"                           # 0.001 is not nothing
    elif float(text.replace(",", "")) == int(abs(value)) or most > 2:
        text = text.rstrip("0").rstrip(".")
    point, group = _marks(like)
    whole, _, rest = text.partition(".")
    return ("-" if value < 0 and text.strip("0") else "") + whole.replace(",", group) + (point + rest if rest else "")


# -------------------------------------------------------------------------------------- comparing

def meanings(text: str, point: Optional[str] = None) -> List[Tuple[Set[float], int]]:
    """Every number of a reply with its other ways of saying it: 12% is 12 and 0.12, 2 h 30 is 2.5 and 150."""
    out: List[Tuple[Set[float], int]] = []

    def time(m: "re.Match[str]") -> str:
        hours, minutes = int(m.group(1)), int(m.group(2))
        out.append(({hours * 60 + minutes, hours + minutes / 60}, 2))
        return " " * len(m.group())

    rest = re.sub(r"\b(\d{1,3})\s*(?:h|hours?|hrs?|or[e\u0103a]|stunden?|heures?|horas?)\b[^\d\n]{0,8}(\d{1,2})\s*(?:de\s+)?(?:m|mins?|minut\w*)\b", time, text, flags=re.I)
    rest = re.sub(r"(?<![\d.,])(\d{1,3})\s?h\s?([0-5]\d)(?!\w|[.,]\d)", time, rest)                       # 2 h 30, 2h30
    rest = re.sub(r"(?<![\d:.])(\d{1,2}):(\d{2})(?![\d:])", time, rest)
    for a in amounts(rest, point):
        values = {a.value}
        if a.unit == "%":
            values.add(a.value / 100)
        if re.fullmatch(r"\d{1,3}[.,]\d{3}", a.raw):         # nobody can tell from outside: both are meant
            values |= {value_of(a.raw, "."), value_of(a.raw, ",")}
        out.append((values, a.decimals))
    return out


def same(value: float, meant: Tuple[Set[float], int]) -> bool:
    """Is this the written number, allowing for its rounding? 1038 is 1037.92, but 5.5 is not 5.4."""
    values, decimals = meant
    return any(abs(v - value) <= max(0.0051 if abs(value) >= 1 else 0.00051, abs(value) * 1e-9) or
               abs(v - value) <= 0.5 * 10 ** -decimals + 1e-9 and abs(v - value) <= 0.005 * abs(value) for v in values)


def counted(text: str) -> List[Tuple[int, str, str]]:
    """Whole numbers with the thing they count, also those written as words: (2, "months", "two months")."""
    out = []
    for m in re.finditer(r"(?<![\w.,])(\d{1,6}|[^\W\d_]+)(?:\s*\(\d{1,6}\))?\s+(?:de\s+)?(?=([^\W\d_]{3,}))", text):
        value = int(m.group(1)) if m.group(1).isdigit() else _WORDS.get(_bare(m.group(1)))
        if value is not None:
            out.append((value, _bare(m.group(2)), f"{m.group(1)} {m.group(2)}"))
    return out


def number_words(text: str) -> Set[float]:
    """The small numbers that a text writes as words."""
    return {float(_WORDS[w]) for w in map(_bare, re.findall(r"[^\W\d_]+", text)) if w in _WORDS}


def days(cells: Iterable[str]) -> bool:
    """Is this a column of days such as 12.03 or 7.3. (7 March), not of amounts?"""
    cells = [c.strip() for c in cells if c.strip()]
    return len(cells) >= 2 and all(re.fullmatch(r"(?:0?[1-9]|[12]\d|3[01])(?:[./](?:0[1-9]|1[0-2])\.?|\.[1-9]\.)", c) for c in cells)
