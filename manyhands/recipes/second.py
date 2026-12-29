"""A list that was read entry by entry, and thought through as a whole besides: do both ways come to the same result?

The answer that was thought through is the one that is shown; the single entries only confirm it or cast doubt on it. Measured with a
2B model: on 40 practice lists entry by entry had 20 right and thinking 25. In the exam the answer from the single entries was still
shown when code could not compare the two, and in those 14 cases of `each` it was never right, the thought behind it 7 times.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..amounts import Day, find_dates
from ..split import plain
from ..work import Answer, Job, Label, OutOfTime
from ..client import EngineError
from .base import Task, form, stands
from .calculate import _thought

TOKENS = 2000                     # what thinking about a list usually takes
SECONDS = 120                     # longer than this nobody should wait for the second opinion
MOST = 6                          # numbers in a reply without closing lines: more than that is a table, not a result
Said = Tuple[List[float], List[str]]

# A minus only counts directly in front of a number or its currency, and not in 10-20 or INV-222.
_NUMBER = r"(?:(?<![\w)\]])(?<!\d )([-\u2212\u2013])[$\u20ac\u00a3]?)?(\d+(?:[.,:\u2009\u00a0']\d+)*)"


def affordable(job: Job, task: Task, most: int) -> bool:
    """Will the list be thought through as a whole as well? `most`: tokens of a list to think about."""
    return not (job.over or task.first or task.table) and job.model.can_think and job.seconds(0, TOKENS) <= SECONDS and job.tokens(task.full) <= min(most, job.model.context - 3000)


def compared(job: Job, task: Task, one: Answer, most: int) -> Answer:
    """The answer `one` came from the single entries. Where the model can think the whole list through, that answer takes its place.

    Not when the rows come from an earlier answer (they are settled, and the thinking would not know them), and not when the
    thinking lost some of the entries.
    """
    names = form(task.message)
    if one.cut or not affordable(job, task, most):
        return one
    job.say("progress", title="Thinking the whole list through, to compare", done=0, of=1)
    try:
        reply = _thought(job, task)[1]
    except (OutOfTime, EngineError):
        reply = ""
    if not reply or lost(one, reply):
        return job.answer(one.text, one.label, one.recipe, one.details, one.offers)
    where = differ(one.text, reply, names)
    how = "Code also read the rows, and a program worked on them" if one.recipe == "table" else "The entries were also read one by one and counted by code"
    if where == []:
        said = f"The model thought the whole list through. {how}. Both gave the same final results."
        if one.label.kind == "open" or one.warnings:         # the doubt is about the list itself, and both ways share it
            return job.answer(one.text, Label("partly", f"{said} But: {one.label.text}"), one.recipe, one.details, one.offers)
        return job.answer(one.text, Label("agreed", f"{said} The lines for single entries were not compared."), one.recipe, one.details, one.offers)
    # The words of the first label are about the first answer. Only the doubts about the list itself go for this one as well.
    tables, doubts = [d for d in one.details if d["kind"] == "table"], list(one.warnings)
    trouble = list(tables[0].get("trouble") or {}) if tables else []
    if trouble:
        doubts.append(f"Please look at {len(trouble)} of them yourself: {', '.join(trouble[:8])}{' and more' if len(trouble) > 8 else ''}.")
    if tables:
        doubts.append("The table below comes from the second way and may say something else.")
    # Otherwise the next question would be worked out from a table that this answer does not rest on.
    details = [{**d, "whole": False} if d["kind"] == "table" else d for d in one.details]
    if where is None:
        words = f"The model thought the whole list through. {how}, but code cannot tell whether both say the same. Not checked."
        return job.answer(reply, Label("open" if trouble or one.warnings else "none", " ".join([words] + doubts)), one.recipe, details, one.offers)
    words = f"Not settled: the model thought the whole list through. {how}, with different results{f' ({chr(59).join(where[:3])})' if where[0] else ''}."
    return job.answer(reply, Label("open", " ".join([words, "The answer is the one that was thought through. Please check it yourself."] + doubts)), one.recipe, details, one.offers)


def lost(one: Answer, reply: str) -> bool:
    """Did the thinking leave out entries of an answer that has a line for every one of them?"""
    rows = next((d["rows"] for d in one.details if d["kind"] == "table"), [])
    if len(rows) < 5:
        return False
    names = {str(next(iter(row.values()))) for row in rows}

    def there(text: str) -> int:                             # "41" has to begin a line, a name may stand anywhere
        return sum(bool(re.search(rf"(?m)(?:^|[|,;])\W*{re.escape(n)}(?!\w)", text)) if n.isdigit() else stands(n, text) for n in names)

    def lines_in(text: str) -> int:
        return len([line for line in text.split("\n") if line.strip()])
    if there(one.text) < len(names) or lines_in(one.text) < len(rows):
        return False                                         # not a line for every entry
    return there(reply) < len(names) or lines_in(reply) < len(rows)


def differ(one: str, two: str, names: List[str]) -> Optional[List[str]]:
    """Where two replies say different things: nothing when they agree, None when that cannot be told."""
    if not names:
        a, b = results(one), results(two)
        if not a or not b:
            return None
        if sorted(a) != sorted(b):
            return [""]
        # "paid 160, open 200" and "paid 200, open 160" have the same numbers: only one number leaves no doubt
        return [] if len(a) == 1 and called(one) == called(two) else None
    a_, b_ = lines(one, names), lines(two, names)
    out = [f"{name}: {a_.get(name, '-')[:60]} / {b_.get(name, '-')[:60]}" for name in names if name not in a_ or name not in b_ or not alike(a_[name], b_[name])]
    if not out and any(not numbers(a_[n]) and words_of(a_[n]) != words_of(b_[n]) and sorted(words_of(a_[n])) == sorted(words_of(b_[n])) for n in names):
        return None                                          # the same names in another order: right for a list, wrong for a ranking
    return out


def lines(text: str, names: List[str]) -> Dict[str, str]:
    """What stands behind every closing line. The last one counts."""
    out: Dict[str, str] = {}
    for line in text.split("\n"):
        head, colon, said = line.partition(":")
        for name in names:
            if colon and plain(head).strip(" *_-#>\u2022") == plain(name).strip() and said.strip(" *"):
                out[name] = said.strip(" *")
    return out


def alike(one: str, two: str) -> bool:
    """The same days, the same numbers in the same order, and the same words: "808.32 EUR" and "808.32" say the same, "Ana" and "Ana, Bo" do not."""
    days, others = find_dates(one), find_dates(two)
    if len(days) != len(others) or not all(any(_same_day(x, y) for x in a for y in b) for (_, a), (_, b) in zip(days, others)):
        return False
    for written, _ in days:
        one = one.replace(written, " ", 1)
    for written, _ in others:
        two = two.replace(written, " ", 1)
    if numbers(one) != numbers(two):
        return False
    a, b = set(words_of(one)), set(words_of(two))
    if a == b:
        return True
    money, coins = a & _MONEY, b & _MONEY
    if money and coins and money != coins or bool(a & _NOT) != bool(b & _NOT):
        return False
    return bool(days or numbers(one)) and (a <= b or b <= a)


def _same_day(one: Day, two: Day) -> bool:
    return all(a is None or b is None or a == b for a, b in zip(one, two))


_SIGNS = {"\u20ac": "eur", "$": "usd", "\u00a3": "gbp"}
_WORDS = {"euro": "eur", "euros": "eur", "dollar": "usd", "dollars": "usd", "pound": "gbp", "pounds": "gbp", "lei": "ron", "leu": "ron"}
_MONEY = set(_SIGNS.values()) | {"ron", "chf"}
_NOT = {"not", "no", "none", "never", "nu", "niciun", "nicio", "nicht", "nein", "kein", "keine", "non", "ne", "pas", "ningun", "ninguna"}


def words_of(text: str) -> List[str]:
    """The words of a reply, with the currency always written the same way."""
    return [_SIGNS.get(w) or _WORDS.get(w, w) for w in re.findall(r"[^\W\d_]+|[\u20ac$\u00a3]", plain(text).lower())]


def called(text: str) -> List[str]:
    """The names in a reply: words with a capital letter that do not begin a sentence."""
    return sorted(set(re.findall(r"(?<=[^\s.:!?*#-] )[^\W\d_a-z][^\W\d_]+", text)))


def results(text: str) -> List[float]:
    """The numbers of a reply that is short enough to be a result."""
    found = numbers(text)
    return found if len(found) <= MOST else []


def numbers(text: str) -> List[float]:
    out = []
    for sign, word in re.findall(_NUMBER, text):
        bare = re.sub(r"[\u2009\u00a0']", "", word)
        if ":" in bare:                                      # a time
            out.append(float(re.sub(r"\D", "", bare)))
            continue
        bare = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", bare)    # 1.850 and 1,850: both ways of writing count as the same here
        value = round(float(re.sub(r"[.,](?=.*[.,])", "", bare).replace(",", ".")), 4)
        out.append(-value if sign else value)
    return out
