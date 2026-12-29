"""Which table of letters was an old text file written with?

New files are UTF-8, which can be recognised for certain. Older Windows programs, and Excel when it saves a
plain CSV file, use a table made for their part of the world: the same byte is a Polish letter in one table and
a small "3" in the other. The file does not say which. So every language is tried, and the one wins whose
letters stand where letters of that language can stand.
"""

from __future__ import annotations

import ctypes
import os
import re
from typing import Dict, List, Tuple

WEST, CENTRAL, CYRILLIC, GREEK = "cp1252", "cp1250", "cp1251", "cp1253"
# The letters beyond a to z of each language, and the places where one of them cannot stand.
_LANGUAGES: Dict[str, List[Tuple[str, str]]] = {
    WEST: [
        ("àâæçèéêëîïôœùûüÿ", r"œ(?![uidnstc])|ê\b|\bè|ù\B"),                       # French
        ("äöüß", r"\bß"),                                                          # German
        ("áéíñóúü", r"ñ(?![aeiouáéíóú])"),                                         # Spanish
        ("ãâáàçéêíóôõúü", r"ã(?![oes]|\b)|(?<=[bcgjprtxz])ã\b|õ(?!e)"),            # Portuguese
        ("àèéìíîòóùú", r"[àèìòù]\B"),                                              # Italian
        ("àçèéíïòóúü", r"\b[èò]\B"),                                               # Catalan
        ("éëïóöüèêä", r"ê\b|\bè"),                                                 # Dutch
        ("æøåäöéü", ""),                                                           # Danish, Norwegian, Swedish, Finnish
        ("áðéíóúýþæö", r"\bð|\Bþ(?![rjyý])"),                                      # Icelandic
    ],
    CENTRAL: [
        ("ăâîşţ", ""),                                                             # Romanian
        ("ąćęłńóśźż", r"\b[ąęń]"),                                                 # Polish
        ("áčďéěíňóřšťúůýž", r"\b[ěů]"),                                            # Czech
        ("áäčďéíĺľňóôŕšťúýž", r"\b[ĺŕ]\b"),                                        # Slovak
        ("áéíóöőúüű", ""),                                                         # Hungarian
        ("čćđšž", ""),                                                             # Croatian, Bosnian, Serbian, Slovenian
    ],
}
_VOWEL = re.compile(r"[aeiouyáéíóúýâêîôăąęěůűőöüä]", re.I)
# Signs of the Western table that are letters in the other one, where they make sense.
_SIGN = re.compile(r"(?:(?<![^\W\d_])(?:[kcdm]?m|ft|in|yd|mi|(?!z³)[a-z])|(?<![^\W\d_]))[²³¹](?![^\W\d_])"
                   r"|(?:(?<=[\d.\s])|(?<![^\W_])[nN])[ºª](?![^\W\d_])|(?<=[\d\s])º(?=[CF]\b)|(?<![^\W_])[¿¡](?=[^\W\d_\s\"“«¡¿])|(?<![^\W\d_])[£¥¢¼½¾](?![^\W\d_])")


def table_of(data: bytes) -> str:
    """The name of the table for a text that is not UTF-8."""
    own = _of_this_computer()
    start = data[:200_000]
    if len(re.findall(rb"[\xc0-\xff]", start)) > 5 + len(re.findall(rb"[A-Za-z]", start)):      # not written with a, b, c at all
        if own not in (WEST, CENTRAL):
            return own
        # The most frequent letters of the one are rare in the other.
        return GREEK if len(re.findall(rb"[\xe1\xef\xe9\xf4]", start)) > len(re.findall(rb"[\xe0\xee\xe8\xe2]", start)) else CYRILLIC
    # Only words with such a letter say anything.
    sample = b" ".join(re.findall(rb"[^\s]*[\x80-\xff][^\s]*", data))[:100_000]
    texts = {table: sample.decode(table, "replace") for table in (WEST, CENTRAL)}
    spots = [m.start() for m in re.finditer(rb"[\x80-\xff]", sample)]
    points = {table: max(_fits(text, spots, texts[CENTRAL if table == WEST else WEST], *rules) for rules in _LANGUAGES[table]) for table, text in texts.items()}
    if points[WEST] == points[CENTRAL]:
        return own if own in points else WEST
    return max(points, key=lambda table: points[table])


def _fits(text: str, spots: List[int], other: str, letters: str, odd: str) -> int:
    """One point for each sign that makes sense in this language, one less for each that does not."""
    small = text.lower()
    small = small if len(small) == len(text) else text
    wrong = {i for m in re.finditer(odd, small) for i in range(m.start(), m.end())} if odd else set()
    signs = {i for m in _SIGN.finditer(text) for i in range(m.start(), m.end())}
    points = 0
    for i in spots:
        c, before, after = text[i], text[i - 1] if i else " ", text[i + 1] if i + 1 < len(text) else " "
        if not c.isalpha() or c in "ºª":
            points += 0 if c == other[i] else 1 if i in signs else -1
        elif small[i] not in letters:
            points -= 1
        elif c != other[i]:
            fine = i not in wrong and not before.isdigit() and not after.isdigit() and not (c.isupper() and before.islower())
            if fine and (not other[i].isalpha() or other[i] in "ºª"):          # "m³" is no Polish word
                a, b = i, i + 1
                while a and text[a - 1].isalpha():
                    a -= 1
                while b < len(text) and text[b].isalpha():
                    b += 1
                fine = b - a > 1 and bool(_VOWEL.search(text[a:b])) or small[a:b] == "zł"          # Polish money
            points += 1 if fine else -1
    return points


def _of_this_computer() -> str:
    """Windows has one such table for the country it was set up for, and most of the files come from there."""
    if os.name != "nt":
        return WEST
    try:
        return f"cp{ctypes.windll.kernel32.GetACP()}" if 1250 <= ctypes.windll.kernel32.GetACP() <= 1258 else WEST      # type: ignore[attr-defined]
    except Exception:
        return WEST
