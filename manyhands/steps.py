"""Check a worked-out answer line by line.

A small model often knows what to calculate and then miscalculates: "44.16 x 1.75 = 77.40". Every line that
holds a complete calculation can be worked out by code. The first wrong one is put right, and the model goes
on from there, so that the rest is built on the right number.
"""

from __future__ import annotations

import math
import re
from typing import Optional, Tuple

from . import calc
from .amounts import month_of, point_of, value_of, write

_NUMBER = r"\d+(?:[.,\u00a0' ]?\d{3})*(?:[.,]\d+)?|\d+"
_TOKEN = re.compile(rf"[ \u00a0]*(?:(?P<number>(?:{_NUMBER})(?![\d]|[.,:]\d))|(?P<sign>[-+*/()\u00d7\u00f7\u2212\u2013\u00b7]|[xX](?=[ ]*[($\u20ac\u00a3\d])|(?<= ):(?= ))|(?P<unit>[$\u20ac\u00a3%\u00b2\u00b3]|[^\W\d_]+[23]?\.?))")
_WORDS = {"of", "per", "minus", "plus", "times", "by", "off", "from", "to", "and", "la", "din", "ori", "mal", "von", "de", "por", "fois", "or", "is"}    # they may change what is meant
_RIGHT = re.compile(rf"[ ]*[$\u20ac\u00a3]?[ ]?(-?(?:{_NUMBER}))(?![\d:]|[.,]\d)")
_CLOCK = re.compile(r"(?<![\d:.])(\d{1,2}):(\d{2})[ ]*([-+\u2212\u2013])[ ]*(\d{1,2}):(\d{2})[ ]*=[ ]*(\d{1,2}):(\d{2})(?![\d:])")
_SIGNS = {"x": "*", "X": "*", "\u00d7": "*", "\u00b7": "*", "\u00f7": "/", ":": "/", "\u2212": "-", "\u2013": "-"}


def first_slip(text: str, like: str = "") -> Optional[Tuple[str, str, str]]:
    """The first calculation that is wrong: (the text up to and with the right result, what was written, what is right)."""
    point = point_of(like + "\n" + text)
    at = 0
    for line in text.split("\n"):
        if re.fullmatch(r"\s*-{3,}\s*", line):
            break                                            # the final reply is compared in other ways
        for m in re.finditer("=", line):
            wrong = _clock(line, m.start()) or _sum(line, m.start(), point, like or text)
            if wrong:
                start, end, right = wrong
                return text[:at + start] + right, line[start:end], right
        at += len(line) + 1
    return None


def _clock(line: str, sign: int) -> Optional[Tuple[int, int, str]]:
    m = next((m for m in _CLOCK.finditer(line) if m.start() < sign < m.end()), None)
    if not m:
        return None
    first, second, said = (60 * int(m.group(k)) + int(m.group(k + 1)) for k in (1, 4, 6))
    right = first + second if m.group(3) == "+" else first - second
    if (right - said) % (12 * 60) == 0:
        return None
    right %= 24 * 60
    return m.start(6), m.end(7), f"{right // 60}:{right % 60:02d}"


def _expression(left: str, point: Optional[str]) -> str:
    """What stands before "=" as Python would write it, or nothing when some of it cannot be read."""
    left = re.split(r"[=\u2248]", left)[-1]
    left = re.split(r"(?<=[^\s\d]):[ ]|(?<=\w):[ ](?=[^:]*$)", left)[-1]           # "4 Tuesdays: 4 x 34"
    begin = re.search(r"[(\d$\u20ac\u00a3]", left)
    if not begin or re.search(r"[-\u2212\u2013]$", left[:begin.start()].rstrip()) and left[:begin.start()].strip(" -\u2212\u2013*\u2022"):
        return ""
    left, out, at = left[begin.start():].rstrip(), [], 0
    while at < len(left):
        m = _TOKEN.match(left, at)
        if not m:
            return ""
        at = m.end()
        if m.group("number"):
            out.append(repr(value_of(m.group("number"), point)))
        elif m.group("sign"):
            out.append(_SIGNS.get(m.group("sign"), m.group("sign")))
        elif m.group("unit") == "%":
            if not out or not out[-1][0].isdigit():
                return ""
            out[-1] = f"({out[-1]} / 100)"
        elif m.group("unit").lower() in _WORDS or month_of(m.group("unit").rstrip(".")):
            return ""
    if not any(o in "+-*/" for o in out) or any(o.endswith("/ 100)") for o in out) and any(o in "+-" for o in out):
        return ""                                            # "460 - 15%": nobody can say of what
    return " ".join(out)


def _near(said: float, value: float, places: int) -> bool:
    """The same number, rounded to so many places or simply cut off there."""
    unit = 10.0 ** -places
    return abs(said - value) <= 0.5001 * unit + 1e-9 or 0 <= (value - said) * (1 if value >= 0 else -1) < unit - 1e-9


def _sum(line: str, sign: int, point: Optional[str], like: str) -> Optional[Tuple[int, int, str]]:
    expression, right = _expression(line[:sign], point), _RIGHT.match(line, sign + 1)
    if not expression or not right or re.match(r"[ ]*[-+*/x\u00d7\u00f7][ ]*[\d(]", line[right.end():]):
        return None                                          # "= 3 x 4 = 12": the next sign shows the result
    raw = right.group(1)
    try:
        value = float(calc.run(f"answer = {expression}")[0])
        said = value_of(raw.lstrip("-"), point) * (-1 if raw.startswith("-") else 1)
    except (calc.CalcError, TypeError, ValueError):
        return None
    behind = re.search(r"[.,](\d+)$", raw)
    places = len(behind.group(1)) if behind and abs(said) != value_of(re.sub(r"\D", "", raw), point) else 0
    if _near(said, value, places) or line[right.end():].lstrip()[:1] == "%" and _near(said, 100 * value, places):
        return None
    if "/" in expression and said == int(said) and said in (math.floor(value), math.ceil(value)):
        return None                                          # whole packs, whole people
    start, end = right.span(1)
    return start, end, write(value, like, max(2, min(places, 4)) if abs(value) >= 1 else 4)
