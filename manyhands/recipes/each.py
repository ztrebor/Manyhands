"""One job on many items: one item per request, then code puts the rows together, counts and calculates."""

from __future__ import annotations

import itertools
import re
from difflib import get_close_matches
from dataclasses import replace
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from .. import calc
from ..amounts import amounts, day_there, find_dates, hide_days, meanings, number_words, point_of, same, whole_numbers
from ..client import EngineError
from ..split import Listing, Source, plain
from ..work import SURE, Answer, BadForm, Job, Label, Offer, OutOfTime, shape, system, user
from .base import LINE, ROLE, Task, _alike, blanks_left, form, in_full, safe, show, spots, stands, strangers, told, write_up
from .overview import Fact, day_columns, day_of, group_columns, number_columns, number_of_row, overview, without_minus
from .table import TOTAL, Table, block_fields, clock, column_numbers, describe, names_in, over_rows, plain_name, warnings

Row = Dict[str, Any]
Column = Dict[str, Any]

HOW = {
    "yes/no": "yes or no",
    "amount": 'the number that stands in the item for this, exactly as written and with its unit if it has one, for example "1.850 lei"; empty if there is none',
    "date": "the date from the item, written YYYY-MM-DD; null if there is none",
    "copied text": 'only the few words asked for, exactly as they stand in the item, never the whole item: "name" from "Hello, Rita Moor here, the heating is off" is "Rita Moor"; empty if there are none',
    "new text": "written by you",
}
COUNT = ('Examples: "We are five, but only three can come" -> 3. "Ich komme mit meinem Bruder" -> 2. "Two adults and a baby" -> 3. "Sorry, not this time" -> 0.')
REST = {"other", "others", "altele", "alta", "altul", "alte", "alt", "sonstiges", "sonst", "andere", "autre", "autres", "otro", "otros", "altro", "none"}


class NotAlone(Exception):
    """The items of this list belong together: this recipe does not fit."""


def each(job: Job, task: Task, found: Listing, known: Optional[Table] = None, beside: int = 0) -> Answer:
    """`beside`: tokens that will be thought about the whole list afterwards; the person hears of that time as well."""
    like = task.like
    if known:
        found = known.items_of(found)                        # without the row of the total
    whole = len(found.items)
    if 0 < task.first < whole:
        found = replace(found, items=found.items[:task.first])
        known = replace(known, rows=known.rows[:task.first]) if known else None
    size = len(found.items)
    letters = sum(len(i.text) for i in found.items)

    def cost(n: int) -> Tuple[float, float]:                 # about what n items read and write
        return 1500 + 2 * n * (30 + letters / size / job.model.letters_per_token), 150 + n * 25.0
    if task.history:
        found = replace(found, before=in_full(job, task, found.instruction), after="")
    if not alone(job, found):                                # first of all: nobody is asked for time that this recipe would waste
        raise NotAlone()
    few = [Offer("Only the first 5", job.guess(*cost(5)), {"first": 5, "allowed": True})] if size > 8 else []
    read_in, written = cost(size)
    more = (beside + 12 * size) * job.lanes if beside else 0 # one long reply cannot be shared between lanes
    job.permit(f"{size} items, one at a time", read_in, written + more, offers=few)
    fields, read = ([], []) if known else block_fields(found, like)              # receipts, forms and mails: code reads what stands in all of them
    try:
        columns, lines_wanted, later = plan(job, found, list((known.rows if known else fields or [{}])[0]), bool(fields))
    except BadForm:
        if not fields:
            raise
        columns, lines_wanted, later = [], bool(_EVERY.search(plain(found.instruction))), "counts"
    filled, trouble, late, notes = fill_in(job, found, columns, like) if columns else ([{} for _ in found.items], {}, [], [])
    short = max(len(i.text) for i in found.items) <= 300
    rows: List[Row] = [dict(r) for r in known.rows] if known else [{"item": item.name, **({"group": item.group} if found.grouped else {}), **({"text": item.text} if short else {})} for item in found.items]
    for row, own, values in zip(rows, fields or [{}] * size, filled):
        row.update({**own, **values})
    if not known and not fields:
        given(found, rows, columns, like)
    if late:                                                 # stopped before the end: what is finished is shown, nothing is counted
        away = set(late)
        ready = [r for i, r in enumerate(rows) if i not in away]
        if not ready:
            raise OutOfTime()
        words = f"Only {len(ready)} of {size} items were done when {job.ended}. Nothing was counted or added up."
        return job.answer(markdown(ready, like), Label("open", words), "each", [{"kind": "table", "rows": ready, "trouble": {}, "whole": False}])

    noted = {c["name"] for c in columns} | set(fields[0] if fields else ())
    names = [n for n in rows[0] if n in noted or n.endswith(("_unit", "_note")) and n[:-5] in noted] or [k for k in rows[0] if k not in ("item", "group")]
    details: List[Dict[str, Any]] = [{"kind": "table", "rows": rows, "trouble": {found.items[i].name: t for i, t in trouble.items()}, "whole": size == whole}]
    whole_list, single, program, said, doubt = after(job, found, rows, columns, known, later, lines_wanted, like)
    if single is not None:
        for row, value in zip(rows, single):
            row.update(value if isinstance(value, dict) else {"result": value})
        names, lines_wanted = [k for k in rows[0] if k not in ("item", "group", "text")], True
    if program:
        details.append({"kind": "program", "program": program, "result": ""})
    reply = [as_asked(job, found, rows, names, like)] if lines_wanted else []
    failed = later != "nothing" and not whole_list and single is None
    reply += [whole_list] if whole_list else [markdown(rows, like)] if failed and not lines_wanted else []

    way = "one by one" if columns else "by code"
    words = [f"All {size} items were read {way}." if size == whole else f"The first {size} of {whole} items were read {way}."]
    if program or whole_list:
        words.append("Counts and sums come from code, not from the model." + (f" {said}" if said else ""))
    elif failed:
        words.append("The question about the whole list could not be worked out. Please take it from the table.")
    if trouble:
        there = ", ".join(found.items[i].name for i in sorted(trouble)[:8]) + (" and more" if len(trouble) > 8 else "")
        words.append(f"Please look at {len(trouble)} of them yourself: {there}.")
    kinds = {c["kind"] for c in columns}
    words += [f"Numbers of {c['name']} were understood by the model, not copied." for c in columns if c["kind"] == "count"]
    words += [f"All of them got the same word for {c['name']}: {rows[0][c['name']]}. Please check one or two." for c in columns if c["kind"] == "yes/no" and size > 4 and len({r[c["name"]] for r in rows}) == 1]
    if kinds & {"copied text", "amount", "date"}:
        words.append("Copied words, amounts and dates stand in their item; whether the right ones were taken was not checked.")
    if kinds & {"yes/no", "choice", "new text"}:
        words.append("How the model judged or worded each item was not checked.")
    words += notes + read + (known.notes if known else []) + found.rest
    rest = [Offer(f"Do all {whole}", job.guess(*cost(whole)), {"allowed": True})] if size < whole else []
    answer = job.answer("\n\n".join(r for r in reply if r), Label("open" if trouble or failed or doubt else "partly", " ".join(words)), "each", details, rest)
    answer.warnings = warnings(known.notes) if known else []
    return answer


def after(job: Job, found: Listing, rows: List[Row], columns: List[Column], known: Optional[Table], later: str, lines_wanted: bool,
          like: str) -> Tuple[str, Optional[List[Any]], str, str, bool]:
    """What the message asks about the whole list: (the text, one more value for every row or None, the program, what to tell about it, is something missing?)."""
    if later == "nothing":
        return "", None, "", "", False
    note = "The lines for the single items are added later. Do not write them.\n" if lines_wanted else ""
    done: Dict[str, str] = {}
    if later == "counts":
        judged = {c["name"]: c["words"] or ["yes", "no"] for c in columns if c["kind"] in ("choice", "yes/no")}
        texts = [n for n in rows[0] if n not in judged and n not in ("item", "group", "text") and not n.endswith(("_unit", "_note"))]
        mostly = [n for n in texts if sum(r.get(n) in (None, "") for r in rows) <= 0.5 * len(rows)]                      # not a column that is empty nearly everywhere
        repeated = group_columns(known.rows if known else rows, None if known else mostly)
        # A small model gets lost in many lines: next to words that were judged, only columns with few different ones count.
        groups = list(judged) + (["group"] if found.grouped and not known else []) + [g for g in repeated if not judged or len({str(r.get(g)) for r in rows}) <= 6]
        sums = number_columns(rows)
        minus = without_minus(rows, sums)
        row = number_of_row(rows, sums)
        first = row or (next((n for n in rows[0] if n != "group"), "") if known else "")
        if first and 10 * len({str(r[first]) for r in rows}) <= len(rows):       # the day of a log says nothing about its lines
            first = ""
        names = [r[first] for r in rows] if first else called(found, rows, columns, lines_wanted)
        counted = [{**{k: -v if k in minus and v else v for k, v in r.items()}, "#": name} for r, name in zip(rows, names)]
        planned = {c["name"] for c in columns if c["kind"] in ("amount", "count")}
        sums = [s for s in sums if s != first or s in planned]                    # 310, 155 and 420 calories can look like numbers of receipts
        all_facts = overview(counted, groups, sums, "#", like, {g: [w for w in some if plain(w) not in REST] for g, some in judged.items()}, [] if known else day_columns(rows, texts))
        order, done, left = (found.instruction, {}, []) if sums else closing(found.instruction, columns, all_facts, like, lambda line: _wants_count(job, found.instruction, line))
        if done and not left:
            return "\n".join(done.values()), None, "", "", False
        if minus:
            note = f"All amounts of {' and '.join(minus)} have a minus in the list. Here they stand without it.\n{note}"
        plainly = _plainly(all_facts, groups, like)
        counts = "\n".join((f if f.row else replace(f, more="")).line(like) for f in all_facts) + "\n" + order
        prompt = (f"{order}\n\n---\nAll items have been handled, and code counted this from the results:\n" + "\n".join(f.line(like) for f in all_facts) + f"\n\n{note}"
                  "Write the final reply to the message: only what it asks for, exactly in the form it asks for. Take every number from the lines above and calculate nothing yourself. "
                  "If these lines do not contain what is asked for, write only NO.")

        def wrong(line: str) -> bool:
            bare = _without_items(line, all_facts)
            return blanks_left(line, order) or bool(strangers(bare, counts, least=-1)) or _beside_words(bare, all_facts, like)[0] or _some_items(line, all_facts)

        def remark(text: str) -> str:
            """What the numbers and dates are for which code cannot tell whether they stand beside the right words."""
            loose = _beside_words(_without_items(text, all_facts), all_facts, like)[1]
            meant = [f"{show(f.value, like)} is the {plain_name(f.name)}{f' {f.more}' if f.name.startswith(('Highest', 'Lowest')) and f.more else ''}"
                     for f in all_facts if not isinstance(f.value, str) and any(same(f.value, m) for m in loose)]
            best = [f for f in all_facts if f.name.startswith(("Highest ", "Lowest ", "Earliest ", "Latest ")) and " for " not in f.name and not f.name.startswith("Highest sum")]
            named = {n for n in names if re.search(r"[^\W\d_]", str(n)) and stands(str(n), text)}
            said = [ways for _, ways in find_dates(text)]
            told_ = [f for f in best if isinstance(f.value, str) and (day_there({w for _, ways in find_dates(f.value) for w in ways}, text) or any(day_there(ways, f.value) for ways in said))]
            if not meant and not told_ and 0 < len(named) <= 2:                  # "Bo ran furthest": then who did?
                told_ = [f for f in best if f.more and not any(n in f.more for n in named)]
            meant += [f"{show(f.value, like)} is the {plain_name(f.name)}{f' {f.more}' if f.more else ''}" for f in told_]
            return f"In your list, {', '.join(meant[:4])}." if meant else ""
        best: List[Tuple[str, bool]] = []                    # the lines of the better attempt, and which of them are wrong
        try:
            for attempt in (0, 1):
                text = job.ask([system(ROLE), user(prompt)], what="final reply", limit=700, temperature=0.5 * attempt, seed=job.seed + attempt).text.strip()
                if re.fullmatch(r"\W*no\W*", text, re.I):
                    break
                if lines_wanted:
                    text = _without_rows(text, [i.name for i in found.items], groups_of(all_facts))
                lines = [(line, wrong(line)) for line in _with_lines(text, done).split("\n")]
                bad = [line for line, is_wrong in lines if is_wrong]
                if text and not bad:
                    text = "\n".join(line for line, _ in lines)
                    return text, None, "", remark(text), False
                if text and (not best or len(bad) < sum(is_wrong for _, is_wrong in best)):
                    best = lines
                if bad:
                    prompt += f'\n\nIn a first attempt, the line "{bad[0].strip()[:100]}" ' + (
                        "was not filled in. Write only the finished reply." if blanks_left(bad[0], order) else 'did not follow from the lines above. If they do not say it, write "not found" there.')
            else:
                asked = form(found.instruction)
                if not done and asked and best and all(is_wrong and blanks_left(line, order) for line, is_wrong in best if line.strip()):
                    raise NotAlone()                         # twice only the empty form: the counts do not hold the answer, so it is no question for a count
                kept = _confirmed(best, found.instruction, all_facts, like)
                open_ = ": not found" in kept
                said = [remark(kept)] + ["What is marked as not found could not be confirmed."] * open_
                return (kept, None, "", " ".join(s for s in said if s), open_) if kept else (plainly, None, "", "", False)
        except OutOfTime:
            return plainly, None, "", "", False
    about = describe(rows, known.about if known else None)
    try:
        work = over_rows(job, found.instruction, Table(rows, about, known.notes if known else []))
        note = "The lines for the single rows are added later. Do not write them.\n" if work.rows else note
        text, worded = write_up(job, found.instruction, work.results, note, like=like, sure=not work.doubt) if work.results else ("", False)
        said = [told(work.results, text, rows, like, found.instruction)] if worded else []
        said += [f"Please look whether this can be right, a second attempt gave nothing better: {work.doubt}."] if work.doubt else []
        text = "\n\n".join(([markdown(work.rows, like)] if work.rows else []) + ([text] if text else []))
        return text, work.each, work.program, " ".join(s for s in said if s), bool(work.doubt)
    except (calc.CalcError, OutOfTime):
        return "\n".join(list(done.values()) + [f"{name}: not found" for name in left]) if done else "", None, "", "", bool(done)


def called(found: Listing, rows: List[Row], columns: Sequence[Column], lines_wanted: bool) -> List[str]:
    """What each row is called in the counted lines: "Ella" or "Flat 21" says more than "3". A number the person can see stays in front of it."""
    size, numbers = len(rows), [i.name for i in found.items]
    seen = lines_wanted or found.kind == "numbered" or numbers != [str(k + 1) for k in range(size)]
    keys = [re.match(r"([^\W\d_]+\.?)\s?\d+(?=\s*[:,\-])", i.text) for i in found.items] if found.kind == "lines" else []
    if keys and all(keys) and len({m.group(1) for m in keys}) == 1 and len({m.group() for m in keys}) == size:
        said = [m.group() for m in keys]
    else:
        judged = {c["name"] for c in columns if c["kind"] in ("choice", "yes/no", "new text")}
        texts = [n for n in rows[0] if n not in judged and n not in ("item", "group", "text") and not n.endswith(("_unit", "_note"))]
        dates = day_columns(rows, texts)
        for name in [n for n in texts if n not in dates] + ([] if seen else dates):
            said = [r[name] if isinstance(r[name], str) and not _whole(r[name], i.text) else "" for r, i in zip(rows, found.items)]
            there = [s for s in said if s]
            if len(there) >= 0.8 * size and len(set(there)) >= 0.9 * len(there) and sorted(map(len, there))[len(there) // 2] <= 40:
                break
        else:
            return numbers
    return [f"{n} {s}" if s and seen else s or n for n, s in zip(numbers, said)]


def _same_word(a: str, b: str) -> bool:
    """"Complaints" and "complaint", "Pozitive" and "pozitiv\u0103": the same but for the end."""
    a, b = plain(a).strip(), plain(b).strip()
    return a == b or min(len(a), len(b)) >= 3 and abs(len(a) - len(b)) <= 3 and len(a.split()) == len(b.split()) and _alike(a, b)


def closing(instruction: str, columns: Sequence[Column], facts: Sequence[Fact], like: str, wants_count: Callable[[str], bool] = lambda _: True) -> Tuple[str, Dict[str, str], List[str]]:
    """The closing lines that only want a count, filled in by code: (the message with them, the finished lines by name, the names of the others).

    "Water: <number>" is the number of items with kind = water. When something else was judged as well that no line is named
    after, a count may depend on it ("only the errors, for each device"), and code cannot know: then nothing is filled in.
    The same goes for a date or a name that was noted ("only those since 9 May") when no other line asks for it.
    """
    judged = [c for c in columns if c["kind"] in ("choice", "yes/no")]
    names = {f"{c['name']} = {w}": w for c in judged for w in c["words"]}
    names.update({f"{c['name']} = yes": c["name"].replace("_", " ") for c in judged if not c["words"]})
    values, done, left, used = {f.name: f.value for f in facts}, {}, [], set()       # type: Dict[str, Any], Dict[str, str], List[str], Set[str]
    heads = [plain(m.group(2)) for m in LINE.finditer(instruction)]                   # "Water: <number>" and further down "Water: <names>": which is which?
    others = {c["kind"] for c in columns if c not in judged}
    if others - {"copied text"}:
        return instruction, {}, []
    counts: Dict[str, bool] = {}                             # "<number>" or "<names>": asked once for each kind of blank

    def fill(m: "re.Match[str]") -> str:
        label = m.group(2).strip()
        hits = [name for name, word in names.items() if _same_word(word, label)]
        fits = len(hits) == 1 and not m.group(5).strip() and heads.count(plain(m.group(2))) == 1 and "%" not in m.group(4)
        if fits and m.group(4) not in counts:
            counts[m.group(4)] = wants_count(m.group().strip())
        if not fits or not counts[m.group(4)]:
            left.append(label)
            return m.group()
        used.add(hits[0].split(" = ")[0])
        done[plain(label)] = f"{m.group(1)}{m.group(2)}{m.group(3)}{show(values.get(hits[0], 0), like)}"
        return done[plain(label)]
    order = LINE.sub(fill, instruction)
    return (order, done, left) if used == {c["name"] for c in judged} and (left or not others) else (instruction, {}, [])


def _wants_count(job: Job, instruction: str, line: str) -> bool:
    """"Fridge: ..." can ask how many things go there, or which ones. Only the message says it, in any language."""
    return job.sure(lambda choice: [system(ROLE), user(f'{instruction}\n\n---\nDo not answer the message. What belongs in its line "{line}"?\n{choice}')],
                    "a number: how many items there are", "something else: which items these are, a share or an average", what="count or list")


def counts_wanted(job: Job, instruction: str, results: Dict[str, Any]) -> Dict[str, Any]:
    """"Not sold: <number>" and the program gives the names of the things: then the line gets how many there are."""
    lines = {plain(m.group(2)).strip(" *"): m.group().strip() for m in LINE.finditer(instruction)}
    out = dict(results)
    for name, value in results.items():
        line = lines.get(plain(name).replace("_", " "))
        if line and isinstance(value, (list, tuple, set)) and len(value) > 1 and all(isinstance(v, str) for v in value) and _wants_count(job, instruction, line):
            out[name] = len(value)
    return out


def _head(line: str) -> str:
    """The name in front of a line: "- Water: 7" is about "water"."""
    m = re.match(r"\W*([^:\n]{1,60}?)\s*:", line)
    return plain(m.group(1)) if m else ""


def _with_lines(text: str, done: Dict[str, str]) -> str:
    """The reply with the lines code has finished, whatever the model made of them."""
    lines = text.split("\n")
    first = {_head(line): i for i, line in reversed(list(enumerate(lines)))}
    return "\n".join([line for name, line in done.items() if name not in first] + [done.get(_head(line), line) if first[_head(line)] == i else line for i, line in enumerate(lines)])


def _confirmed(lines: Sequence[Tuple[str, bool]], instruction: str, facts: Sequence[Fact], like: str) -> str:
    """The right lines of a reply. In the others stands what code has counted for that name, or "not found".

    Nothing when no line was right, or when a wrong line is none of the closing lines of the message: a table or a sentence
    without one of its lines would only look complete.
    """
    asked = {plain(m.group(2)) for m in LINE.finditer(instruction)}
    if not any(re.search(r"\d|:\s*\S", line) for line, wrong in lines if not wrong) or any(wrong and line.strip() and _head(line) not in asked for line, wrong in lines):
        return ""
    out = []
    for line, wrong in lines:
        counted = [f for f in facts for g, word in f.about if wrong and len(f.about) == 1 and f.name == f"{g} = {word}" and _same_word(g.replace("_", " ") if word == "yes" else word, _head(line))]
        name = line.split(":")[0].rstrip()
        out.append(line if not wrong or not line.strip() else replace(counted[0], name=name).line(like) if len(counted) == 1 else f"{name}: not found")
    return "\n".join(out).strip()


def _some_items(line: str, facts: Sequence[Fact]) -> bool:
    """Does a line name some items of a word and not all of them: "Water: 1, 3" when it is 1, 3 and 4? The 3 would pass for their count."""
    there = [(f, spot) for f in facts for _, word in f.about if len(f.about) == 1 and f.name.endswith(f" = {word}") and re.search(r"\d", f.more) and " for " not in f.name
             for spot in spots(plain(line), [plain(word)])]
    if len(there) != 1:
        return False
    fact, (_, end, _) = there[0]
    behind, own = plain(line)[end:], plain(fact.more)
    said, known = re.findall(r"\d+", behind), set(re.findall(r"\d+", own))
    more = set(re.findall(r"[^\W\d_]+", behind)) - set(re.findall(r"[^\W\d_]+", own))
    return len(said) > 1 and set(said) < known and not any(len(w) > 3 for w in more) and not (more and same(fact.value, ({float(said[0])}, 0)))


def groups_of(facts: Sequence[Fact]) -> Set[str]:
    return {plain(f.name.rsplit(" = ", 1)[1]) for f in facts if " = " in f.name}


def _without_rows(text: str, names: Sequence[str], words: Set[str]) -> str:
    """The reply without lines for single items ("5: positive"): code writes those itself."""
    own = {plain(n) for n in names} - words

    def single(line: str) -> bool:
        head = re.match(r"\W*(.+?)\s*(?:[:=|]|[.)]\s|\s[-\u2013]\s)", line)
        return bool(head) and plain(head.group(1)) in own
    return "\n".join(line for line in text.split("\n") if not single(line)).strip()


def _plainly(facts: Sequence[Fact], groups: Sequence[str], like: str) -> str:
    """The counted lines as a person would write them: "negative: 11 (1, 4)" and not "column_1 = negative: 11"."""
    if len(groups) != 1 or groups_of(facts) & {"yes", "no"}:
        return "\n".join(f.line(like) for f in facts)
    return "\n".join(replace(f, name=f.name.replace(f"{groups[0]} = ", ""), more=f.more.replace(f"{groups[0]} = ", "")).line(like) for f in facts[1:])


def _beside_words(text: str, facts: Sequence[Fact], like: str) -> Tuple[bool, List[Tuple[Set[float], int]]]:
    """Does the count of another word stand beside a word: "urgent: 13" when 4 of the 13 are urgent? And which numbers may belong to another word or to none?"""
    known: Dict[str, List[Tuple[float, List[str]]]] = {}     # word -> its values, each with the other words that must stand there as well
    other: Dict[str, List[float]] = {}                       # "water": how many are not about water
    for f in facts:
        if isinstance(f.value, str):
            continue
        called_ = [plain(column).replace("_", " ") if word in ("yes", "no") else plain(word) for column, word in f.about]
        for i, (column, word) in enumerate(f.about + list(f.row)):
            pair = [w for k, w in enumerate(called_) if k != i] if i < len(called_) else []       # "Licence: 2" when 2 have a licence and speak German
            known.setdefault(plain(word), []).append((f.value, pair))
            if word in ("yes", "no"):
                name = plain(column).replace("_", " ")
                known.setdefault(name, [])
                if word == "yes":
                    known[name].append((f.value, pair))
                else:
                    other.setdefault(name, []).append(f.value)
    words, point, loose, placed = list(known), point_of(text) or point_of(like), [], False
    before = ""                                              # "with a licence, no German: 2": what stands in front without a number belongs to it
    for part in re.split(r"(\n|[;|]|,\s(?!\d)|[.!?]\s)", plain(hide_days(text))):
        if re.fullmatch(r"\n|[;|]|,\s|[.!?]\s", part):
            before = before if part[0] == "," else ""
            continue
        around, digits = before + " " + part, bool(re.search(r"\d", part))
        before = "" if digits else around

        def numbers(piece: str) -> List[Tuple[Set[float], int]]:
            """The numbers beside a word, also "ten". Not "one": in many languages that is only "a"."""
            return meanings(piece, point) if digits else [({n}, 0) for n in number_words(piece) if n > 1]
        there = spots(part, words)
        if not there:
            loose += meanings(part, point)
        for i, (start, end, k) in enumerate(there):          # all numbers between the word before and the word after it
            near = numbers(part[there[i - 1][1] if i else 0:start]) + numbers(part[end:there[i + 1][0] if i + 1 < len(there) else len(part)])
            number = re.search(r"\d", part)
            more = re.search(r"[^\W\d_]", part[:start] + part[end:max(end, number.start() if number else end)])
            right = [m for m in near if any(same(float(v), m) and all(stands(w, around) for w in pair) for v, pair in known[words[k]])]
            if near and not right:
                turned = [m for m in near if any(same(float(v), m) for v in other.get(words[k], []))]
                if not more or not turned:
                    return True, []
                loose += turned                              # "days without rain: 19" may be right, "rain: 19" is not
            elif more and words[k] in other:
                loose += right                               # and "not vegetarian: 4" may be wrong when 4 are
            placed = placed or bool(near)
    whole = [f.value for f in facts if f.name == "Number of items"]
    return False, [m for m in loose if not placed or not any(same(float(v), m) for v in whole)]       # "Of the 14 reviews" needs no word when 4 has one


def _without_items(text: str, facts: Sequence[Fact]) -> str:
    """The reply without rows of items that code has written in the same way: "negative: 2, 4 and 9", "Flat 21, Flat 29"."""
    known = {tuple(re.findall(r"\d+", f.more)) for f in facts if re.search(r"\d", f.more)}
    named = [{s.strip() for s in f.more.strip("()").split(", ")} for f in facts if re.search(r"\d", f.more)]
    called_ = sorted({s for some in named for s in some if re.search(r"\d", s) and re.search(r"[^\W\d_]", s)}, key=lambda s: -len(s))
    between = r"\s*(?:,|;|&|\u3001|\bs\u0326i\b|[^\W\d_]{1,3})?\s*(?:and\s)?#?"

    def items(m: "re.Match[str]") -> str:
        return " " if tuple(re.findall(r"\d+", m.group())) in known else m.group()

    def names(m: "re.Match[str]") -> str:
        return " " if set(re.findall(one, m.group())) in named else m.group()
    if called_:
        one = "|".join(map(re.escape, called_))
        text = re.sub(rf"(?<!\w)(?:{one})(?:{between}(?:{one}))*(?!\w)", names, text)
    return re.sub(rf"(?<![\w.,])\d+(?:{between}\d+)+(?![\w]|[.,]\d)|(?<=\()\d+(?=\))", items, text)


# ------------------------------------------------------------------------------- does it fit at all?

def sample(found: Listing) -> str:
    """The first items in full and the others shortened, so that nobody has to guess what the list is like."""
    items = found.items
    out = [f"[{i.called}] {safe(i.text)[:400]}" for i in items[:3]]
    rest = items[3:] if len(items) <= 60 else items[3:40] + items[-3:]
    out += [f"[{i.called}] {safe(re.sub(chr(10), ' / ', i.text))[:60]}" for i in rest]
    return "\n".join(([found.header] if found.header else []) + out)


def alone(job: Job, found: Listing) -> bool:
    """Can every item be handled without the others?"""
    if len(found.items) >= 5 and (_ONE_LINE.search(plain(found.instruction)) or len(_endings(found.instruction)) > 1):
        return True                                          # the person's own form says so
    few = [found.items[i] for i in sorted({0, 1, 2, len(found.items) // 2, len(found.items) - 1}) if i < len(found.items)]
    shown = "\n".join(f"[{i.called}] {safe(i.text)[:200]}" for i in few)
    return job.sure(lambda choice: [system(ROLE), user(
        f"{found.instruction}\n\n---\nThe message above comes with a list of {len(found.items)} items. Some of them:\n{shown}\n\n"
        "Do not answer the message. How is this best done?\n" + choice)], "go through the items one by one", "look at all items together", what="alone or together")


# Worked examples: small models follow them far better than rules. They stand in front of every plan, so the engine reads them once.
_EXAMPLES = [
    ("Please put these sentences into French.", ["The door is open.", "It is late."], "note: French = new text\nshow: every item"),
    ("What did Eva and Jon each spend, and what was the single most expensive thing?\nEva: <sum>\nJon: <sum>\nMost expensive: <thing>", ["Eva got the bread, 3.20", "stamps 8.50 (Jon)", "Eva: cinema, 11"],
     "note: who = Eva / Jon\nnote: price = number\nnote: thing = copied text\nshow: only totals"),
    ("Die Antworten auf meine Einladung. Wie viele Personen kommen zusammen, und wer sagt ab?", ["Wir kommen zu dritt!", "Leider keine Zeit. Olaf", "Bin dabei, Petra"],
     "note: Personen = how many\nnote: sagt ab = yes / no\nnote: Name = copied text\nshow: only totals"),
    ("Mesajele de azi. Spune-mi pentru fiecare dac\u0103 este urgent sau poate a\u0219tepta (de exemplu \"2: urgent\"), iar la sf\u00e2r\u0219it:\nUrgente: <c\u00e2te>\nPot a\u0219tepta: <c\u00e2te>",
     ["S-a spart o \u021beav\u0103!", "C\u00e2nd ave\u021bi program de var\u0103?", "Miroase a gaz pe scar\u0103."], "note: fel = urgent / poate a\u0219tepta\nshow: both"),
    ("Which of these plants need shade, which need sun? One line for each like \"3: shade\", and at the end\nShade: <how many>\nSun: <how many>", ["Fern", "Lavender", "Hosta"],
     "note: place = shade / sun\nshow: both"),
    ("How many of my notes belong to the garden, the car and the house, and who has to be called about the car? Only these lines:\nGarden: <number>\nCar: <number>\nHouse: <number>\nCall about the car: <names>",
     ["Tim: change the tyres", "May: cut the hedge", "Ann: paint the door"], "note: kind = garden / car / house\nnote: name = copied text\nshow: only totals"),
]
_NOTES = {"number": "amount", "how many": "count", "date": "date", "copied text": "copied text", "new text": "new text"}
_PLAN = r"""root ::= note note? note? note? "show: " ("every item" | "only totals" | "both")
note ::= "note: " name " = " (words | "number" | "how many" | "date" | "copied text" | "new text") "\n"
name ::= [^=/:;,.()<>\n"]{1,30}
words ::= word (" / " word){1,9}
word ::= [^=/:;,.()<>\n" ] [^=/:;,.()<>\n"]{0,23}"""


def _plan_request(order: str, items: str, more: str = "") -> str:
    return (f"MESSAGE:\n{order}\n\nITEMS:\n{items}\n\nThe items are read one at a time. What has to be noted for each one, so that the message can be answered from the notes? "
            f"As few notes as possible. Never note a count or a total: a program works those out later from the notes.{more}")


def plan(job: Job, found: Listing, known: Sequence[str] = (), enough: bool = False) -> Tuple[List[Column], bool, str]:
    """(columns to fill in, a line for every item?, what is left to do for the whole list: nothing | counts)

    `known`: what every item already has. `enough`: that may be all that is needed, so a plan without any note is fine.
    """
    messages = [system(f"{ROLE}\n\nYou plan how a list is worked through. Do not answer the messages themselves.")]
    for order, items, answer in _EXAMPLES:
        messages += [user(_plan_request(order, "\n".join(f"[{i}] {t}" for i, t in enumerate(items, 1)))), {"role": "assistant", "content": answer}]
    have = f" Every item already has: {', '.join(known)}. Note only what is missing and has to be judged." if known else ""
    have += " If nothing is missing, write no note." if enough else ""
    grammar = _PLAN.replace('note note?', 'note? note?', 1) if enough else _PLAN
    messages.append(user(_plan_request(found.instruction, sample(found), have)))
    taken = set(known) | {"item", "text", "group"}
    ends = _endings(found.instruction)
    spare: Optional[Tuple[List[Column], str]] = None
    for attempt in (0, 1, 2):
        if attempt == 1:                                     # "Water: <number>, Lift: <number>": these are often the words
            hint = " Note nothing about the whole list." + (f" If each item belongs to one of these, note one word for it: kind = {' / '.join(ends)}. "
                                                            f"If an item can have a number for several of them, note each one as a number: {ends[0]} = number." if ends else " Use words of the message.")
            messages[-1] = user(_plan_request(found.instruction, sample(found), have + hint))
        said = job.ask(messages, what="plan", limit=200, temperature=0.5 * attempt, seed=job.seed + attempt, extra={"grammar": grammar}).text
        columns = _columns(said, found.instruction, taken)
        if any(_borrowed(c["words"], f"{found.instruction}\n{sample(found)}") for c in columns):
            columns = []
        if enough and not columns and "note:" not in said and "show:" in said:
            break
        if columns:
            own = [w for c in columns for w in c["words"] if plain(w) not in REST]
            if (attempt or all(plain(w) in plain(found.instruction) for w in own)) and _covered(ends, columns, known):
                break
            spare = spare or (columns, said)                 # words of its own, perhaps in another language, or closing words that nothing was noted for: try to get better ones
    else:
        if not spare:
            raise BadForm("no columns")
        columns, said = spare
    if found.kind in ("lines", "blocks") and any(c["kind"] == "new text" for c in columns):
        raise NotAlone()                                     # a poem, a letter, paragraphs: they are one text
    show_ = said.rpartition("show:")[2].strip().lower()
    lines = show_ != "only totals" or bool(_EVERY.search(plain(found.instruction)))
    return columns, lines, "nothing" if show_ == "every item" else "counts"


# "One line for each": small models overlook it, so code looks for it. A line too many is better than a missing one.
_LINE_EACH = (r"(?:one|a|1) (?:short )?(?:line|row) (?:for|per|each)|(?:line|row) per|line by line|cate (?:o linie|un rand)|zeile (?:pro|je|fur)|ligne (?:par|pour)|linea (?:por|para)|"
              r"riga (?:per|ogni)|linha (?:por|para)")
_ONE_LINE = re.compile(rf"\b(?:{_LINE_EACH})\b")
_EVERY = re.compile(rf"\b(?:{_LINE_EACH}|(?:for|beside|next to|behind) (?:each|every)|(?:each|every) (?:item|line|number|message|entry)|"
                    r"table|tabel|tabelle|tableau|tabla|tabella|tabela|(?:pentru|la|langa) fiecare|(?:fur|zu|bei|hinter) jede[nrsm]?|(?:pour|a cote de) chaque|(?:para|por|de) cada|(?:per|di) ogni)\b")


def _endings(text: str) -> List[str]:
    """The words of the closing lines the message asks for, when several of them want the same: "Water: <number>", "Lift: <number>"."""
    groups: Dict[str, List[str]] = {}
    for m in LINE.finditer(text):
        words = re.findall(r"[^\W\d_]+", plain(m.group(2)))
        if words and words[0] not in TOTAL:                  # "Total" is no word an item could get
            groups.setdefault(plain(m.group(4)), []).append(m.group(2).strip())
    best = max(groups.values(), key=len, default=[])
    return best if len(best) > 1 else []


def _covered(ends: Sequence[str], columns: Sequence[Column], known: Sequence[str]) -> bool:
    """Can the closing lines be answered from these notes: is there a word, or a column of that name, for at least half of them?"""
    words = [w for c in columns for w in c["words"]]
    names = [part for name in [c["name"] for c in columns] + list(known) for part in name.split("_") if len(part) > 2]
    there = [any(_same_word(end, w) for w in words) or any(_same_word(part, name) for part in re.findall(r"[^\W\d_]{3,}", end) for name in names) for end in ends]
    return sum(there) >= 0.5 * len(ends)


def _borrowed(words: Sequence[str], text: str) -> bool:
    """Words that come from a worked example and have nothing to do with this list."""
    known, here = plain(" ".join(answer for _, _, answer in _EXAMPLES)), plain(text)
    own = [plain(w) for w in words if plain(w) not in REST]
    return bool(own) and all(re.search(rf"\b{re.escape(w)}\b", known) and w not in here for w in own)


def _as_written(word: str, message: str) -> str:
    """"positive" for a message that says "pozitiv\u0103": the person's own word is the better one."""
    if plain(word) in REST:
        return word
    own = re.findall(r"[^\W\d_]+", re.sub(r"^[^:\n]{1,30}:[ \t]*(?:<|\.\.).*$", "", message, flags=re.M))     # not "Pozitive: <how many>"
    if any(plain(word) in plain(w) for w in own) or len(word) < 7 or " " in word:       # short words are alike by chance: water and after, house and hours
        return word
    near = get_close_matches(plain(word), {plain(w) for w in own if len(w) >= 6 and plain(w)[:2] == plain(word)[:2] and abs(len(w) - len(word)) <= 3}, 1, 0.75)
    return next((w for w in own if near and plain(w) == near[0]), word)


def _columns(said: str, instruction: str, taken: Set[str]) -> List[Column]:
    """The notes of a plan as columns; none at all when one of them makes no sense."""
    order, columns, used, wordy = plain(instruction), [], set(taken), []       # type: str, List[Column], Set[str], List[Column]
    for name, what in re.findall(r"^note: (.+?) = (.+)$", said, re.M):
        kind, words = _NOTES.get(what.strip().lower(), ""), []       # type: Tuple[str, List[str]]
        if not kind:
            words = list(dict.fromkeys(_as_written(w.strip(), instruction) for w in what.split(" / ") if w.strip()))
            low = [plain(w) for w in words]
            short, long = (sorted(low, key=len) + ["", ""])[:2]
            if sorted(low) == ["no", "yes"]:
                kind, words = "yes/no", []
            elif {"yes", "no"} & set(low):
                return []                                    # "German / yes"
            elif len(low) == 2 and long.endswith(f" {short}") and long not in order:
                kind, words, name = "yes/no", [], short      # "German / not German"
            elif len(set(low)) < 2:
                continue
            else:
                kind = "choice"
        key = plain_key(name) or f"column_{len(columns) + 1}"
        if key in used or re.match(r"(?:count|number|how_many)(?:_|$)", key) and kind not in ("amount", "count"):
            continue
        used.add(key)
        columns.append({"name": key, "kind": kind, "words": words})
        if any(len(plain(w).split()) > 3 and plain(w) not in order for w in words):
            wordy.append(columns[-1])                        # a description of the work instead of words to choose from: "sum of all items"
        elif kind == "choice" and not all(plain(w) in order for w in words) and not any(plain(w) in REST for w in words):
            words.append("other")                            # the model made the words up: an item must be able to say no
    if wordy and not any(c["kind"] == "amount" for c in columns):
        return []
    for c in wordy:                                          # beside a number it is mostly the name of something: "client = name only if needed"
        c.update(kind="copied text", words=[])
    return [c for c in columns if c not in wordy or any(len(part) > 2 and stands(part, instruction) for part in c["name"].split("_"))]


# ------------------------------------------------------------------------------------ one by one

def given(found: Listing, rows: List[Row], columns: Sequence[Column], like: str) -> None:
    """Add what code can read in nearly every item by itself, when nothing of the kind was planned: its only date, and its only number."""
    kinds, enough = {c["kind"] for c in columns}, 0.9 * len(rows)
    dates = [find_dates(i.text) for i in found.items]
    single = [d[0] if len(d) == 1 and day_of(d[0][0]) else None for d in dates]
    if "date" not in kinds and "date" not in rows[0] and sum(map(bool, single)) >= enough:
        days = [day_of(d[0]) if d else None for d in single]
        full = all(day[0] for day in days if day)            # "7 June" without a year stays as it is written
        for row, d, day in zip(rows, single, days):
            row["date"] = "" if not d or not day else f"{day[0]}-{day[1]:02d}-{day[2]:02d}" if full else d[0]
    numbers = [amounts(hide_days(i.text)) for i in found.items]
    there = [(n[0], i) for n, i in zip(numbers, found.items) if len(n) == 1 and n[0].raw != i.name and not re.match(r"[^\W\d_]+\.?\s?\d+\s*[:\-]", i.text)]       # not "Flat 21: ..."
    if not kinds & {"amount", "count"} and len(there) >= enough:
        behind = [(re.match(r"\s*([^\W\d_]{2,})", i.text[a.end:]) or ["", ""])[1].lower() for a, i in there]
        word = max(set(behind), key=behind.count)
        name = plain_key(word) if word and behind.count(word) >= enough else "number"
        if name not in rows[0]:
            for row, n in zip(rows, numbers):
                row[name] = f"{n[0].raw} {n[0].unit}".strip() if len(n) == 1 else ""
            _numbers(rows, name, like)


def plain_key(name: str) -> str:
    """The name of a column as a program can use it."""
    return re.sub(r"\W+", "_", plain(name)).strip("_")


def fill_in(job: Job, found: Listing, columns: List[Column], like: str) -> Tuple[List[Row], Dict[int, str], List[int], List[str]]:
    """The columns of every item, the items whose values could not be confirmed, those that were not reached in time, and notes for the person."""
    notes: List[str] = []
    seen: Dict[str, List[Optional[str]]] = {}                # columns whose word simply stands in the item
    for c in columns:
        words, ends = [w for w in c["words"] if plain(w) not in REST], {plain(e) for e in _endings(found.instruction)}
        if len(words) > 1 and all(plain(w) in ends for w in words):
            hits = names_in(found, words)
            if sum(h is not None for h in hits) >= 0.95 * len(hits):
                seen[c["name"]] = hits
                notes.append(f"Which of {', '.join(words)} an item belongs to was found by the name in it.")
    judged = [c for c in columns if c["kind"] in ("choice", "yes/no")]       # one small question for each of them
    understood = [c for c in columns if c["kind"] == "count"]                 # and for each of these
    copied = [c for c in columns if c not in judged and c not in understood]  # one form for all the others
    form = shape({c["name"]: _field(c) for c in copied})
    how = "\n".join(f"- {c['name']}: {HOW[c['kind']]}" for c in copied)
    # Everything the requests share stands in the first message: the engine keeps it and reads only the item.
    about = (f"{ROLE}\n\nThis is the person's message about a list of {len(found.items)} items:\n<message>\n{safe(found.instruction)}\n</message>\n" +
             (f"The columns of the list: {found.header}\n" if found.header else ""))
    rules = f"{about}You get one item of the list at a time. Fill in this form for that item, and for nothing else:\n{how}"
    limit = min(1200, 60 + sum({"new text": 400, "copied text": 90}.get(c["kind"], 30) for c in copied))
    trouble: Dict[int, str] = {}
    free = {c["name"] for c in columns if c["kind"] == "copied text"}       # not yet known whether they really are copied
    amounts_ = [c for c in copied if c["kind"] == "amount"]
    refused: Set[Tuple[int, str]] = set()                    # items for which the model wrote a number that does not stand there
    told_: Set[int] = set()                                  # items for which the model has heard that it copied the whole item

    def source(index: int) -> Source:
        return Source(found.items[index].text + "\n" + found.items[index].called)

    def whole(index: int, value: Row) -> List[str]:
        return [c["name"] for c in copied if c["kind"] == "copied text" and index not in told_ and _whole(value.get(c["name"]), found.items[index].text)]

    def one(index: int) -> Row:
        item = found.items[index]

        def check(value: Any) -> None:
            wrong = missing([c for c in copied if c["name"] not in free], value, source(index))
            if wrong:
                refused.update((index, c["name"]) for c in amounts_ if str(value.get(c["name"])).strip("0., ") and missing([c], value, source(index)))
                raise BadForm(wrong)
            long = [name for name in whole(index, value) if name not in free]
            if long:                                         # said once; if it stays like that it is no mistake, only of little use
                told_.add(index)
                raise BadForm(f'"{long[0]}" is the whole item. Copy only the {long[0].replace("_", " ")}.')
        text, row = f"Item {item.called}:\n{safe(item.text)}", {}
        for c in judged:
            hit = seen[c["name"]][index] if c["name"] in seen else None
            row[c["name"]], doubt = (hit, "") if hit else judge(job, about, text, c, f"item {item.name}")
            if doubt:
                trouble[index] = doubt
        for c in understood:
            try:
                row.update(_how_many(job, about, text, c, f"item {item.name}"))
            except BadForm as problem:
                trouble[index] = f"{c['name']}: {problem}"
        try:
            value = job.form([system(rules), user(text)], form, what=f"item {item.name}", limit=limit, check=check) if copied else {}
        except BadForm as problem:
            trouble[index] = str(problem)
            value = problem.value
        row.update(value if isinstance(value, dict) else {})
        job.say("row", item=item.name, values={k: show(v, like) for k, v in row.items()})
        return row

    order = list(range(len(found.items)))
    first = order[:3] if (free or amounts_) and len(order) > 3 else []
    filled: List[Any] = job.together(one, first, title="Trying the first items") if first else []
    if first and not job.over:                              # is "copied text" really copied? A translation is not.
        if any(all((i, c["name"]) in refused and (not isinstance(v, dict) or not v.get(c["name"]) or missing([c], v, source(i))) for i, v in enumerate(filled)) for c in amounts_):
            raise BadForm("the numbers do not stand in the items")               # they have to be worked out first: "19:00-22:30"
        for c in [c for c in columns if c["name"] in free]:
            if sum(1 for i, v in enumerate(filled) if isinstance(v, dict) and missing([c], v, source(i))) >= 2:
                c["kind"] = "new text"
        again = [i for i, v in enumerate(filled) if not isinstance(v, dict) or free and (missing(columns, v, source(i)) or whole(i, v))]
        free = set()
        for i, v in zip(again, job.together(one, again, title="Looking at some items again") if again else []):
            filled[i] = v
    filled += job.together(one, order[len(first):], title="Reading the items one by one", done=len(first))
    late = [i for i, v in enumerate(filled) if v is None]
    rows: List[Row] = []
    for index, value in enumerate(filled):
        if isinstance(value, Exception):
            trouble[index] = str(value)
        value = value if isinstance(value, dict) else {}
        rows.append({c["name"]: _clean(value.get(c["name"])) for c in columns})
    for c in columns:
        if c["kind"] == "copied text" and _measured([str(r[c["name"]] or "") for r in rows]):
            c["kind"] = "amount"                             # "km = copied text" holds "5.2 km" in every row: that can be added up
        if c["kind"] == "amount":
            note, unread = _numbers(rows, c["name"], like)
            notes += [note] if note else []
            trouble.update({i: f"{c['name']}: this is not one number" for i in unread})
        elif c["kind"] == "copied text":
            for row, value in zip(rows, clock([r[c["name"]] for r in rows]) or []):
                row[c["name"]] = value
    return rows, trouble, late, notes


def judge(job: Job, about: str, text: str, column: Column, what: str) -> Tuple[Optional[str], str]:
    """The word that fits an item, and a doubt if there is one.

    A quick look comes first. Only where no word is clearly ahead, the model says in a sentence what the item is
    about before it decides. That costs twenty times as much, and it pays only there.
    """
    words, name = column["words"] or ["yes", "no"], column["name"].replace("_", " ")
    asked, choices = f"{name}: which fits this item best", words
    more = (f"{asked}: {', '.join(words)}? First say in one short sentence what the item is about and what speaks for it. "
            "Then write the last line as: Answer: <one of the words>")
    if not column["words"]:                                  # "water: yes or no" alone is not understood by small models
        asked, choices = f"Is this true for the item: {name}", [f"yes, {name}", f"no, not {name}"]
        more = f"{asked}? First copy the words of the item that decide it, or write: nothing. Then write the last line as: Answer: yes or Answer: no"
    try:
        first, ahead = job.choose(lambda choice: [system(about + "You get one item of the list at a time."), user(f"{text}\n\n{asked}?\n{choice}")], choices, what=what)
    except BadForm as problem:
        return None, str(problem)
    first = words[choices.index(first)]
    job.say("lead", what=what, column=column["name"], word=first, ahead=round(ahead, 2))
    if ahead >= SURE:
        return first, ""
    said = job.ask([system(about + "You get one item of the list at a time."), user(f"{text}\n\n{more}")], what=what, limit=160).text
    last = plain(said).rpartition("answer:")[2]
    hits = [w for w in words if re.search(rf"(?<!\w){re.escape(plain(w))}(?!\w)", last)]
    if len(hits) != 1:
        return first, f"{name}: no clear answer"
    if hits[0] != first:
        return hits[0], f"{name}: {first} or {hits[0]}"
    return first, f"{name}: the model was not sure" if not column["words"] and ahead < 1 else ""


def _how_many(job: Job, about: str, text: str, column: Column, what: str) -> Row:
    """How many people or things an item means. That has to be understood ("my sister and I"), so nothing is compared with the item."""
    name = column["name"]

    def check(value: Row) -> None:
        if not 0 <= value[name] <= 999:
            raise BadForm(f'"{name}" must be a number from 0 to 999.')
    return job.form([system(f"{about}You get one item of the list at a time. {COUNT}"), user(
        f"{text}\n\n{name.replace('_', ' ')}: how many does this item mean in the end? Count people or things that are only described as well. 0 if none.")],
        shape({name: _field(column)}), what=what, limit=40, check=check)


def _numbers(rows: List[Row], name: str, like: str) -> Tuple[str, List[int]]:
    """Amounts were copied as written; now code reads the whole column in one way, and keeps units apart. (A note, the rows without a clear number.)"""
    cells = [_digits(str(r.get(name) or "")) for r in rows]
    unread: List[int] = []
    got = column_numbers(cells, like)
    if got:
        values, units, words = got.values, got.units, got.words                   # "free": no number, but it must not get lost
    else:
        point = point_of("\n".join(cells)) or point_of(like)
        there = [amounts(c, point) for c in cells]
        unread = [i for i, (c, a) in enumerate(zip(cells, there)) if c and len(a) != 1]
        values, units = [a[0].value if len(a) == 1 else None for a in there], [a[0].unit if len(a) == 1 else "" for a in there]
        words = [c if i in unread else "" for i, c in enumerate(cells)]            # "2-3 weeks"
    for row, value, word in zip(rows, values, words):
        row[name] = value
        if any(words):
            row[f"{name}_note"] = word
    kinds = {u for u, v in zip(units, values) if v is not None and u}
    if len(kinds) > 1:
        for row, unit in zip(rows, units):
            row[f"{name}_unit"] = unit
    bare = any(v is not None and not u for u, v in zip(units, values))
    return f"Amounts without a unit were taken as {next(iter(kinds))}." if len(kinds) == 1 and bare else "", unread


def _measured(cells: Sequence[str]) -> bool:
    """Does nearly every one of these copied texts hold one amount with the same unit, and nothing else?"""
    there = [amounts(c) for c in cells if c]
    units = [a[0].unit for c, a in zip([c for c in cells if c], there) if len(a) == 1 and a[0].unit and len(re.findall(r"[^\W\d_]+", c)) <= 1]
    return len(there) >= 5 and len(there) >= 0.8 * len(cells) and len(units) >= 0.9 * len(there) and len(set(units)) == 1


def _digits(given: str) -> str:
    """"three" as "3"; anything with digits, or without exactly one such word, stays as it is."""
    words = number_words(given) if not re.search(r"\d", given) else set()
    return str(int(next(iter(words)))) if len(words) == 1 else given


def _whole(value: Any, text: str) -> bool:
    """Is this copy nearly the whole item, and not a few words of it?"""
    return isinstance(value, str) and len(text.split()) > 5 and len(re.sub(r"\W", "", value)) > 0.8 * len(re.sub(r"\W", "", text))


def _field(column: Column) -> Dict[str, Any]:
    return {"amount": {"type": "string", "maxLength": 40}, "count": {"type": "integer", "minimum": 0, "maximum": 999}, "yes/no": {"enum": ["yes", "no"]}, "date": {"type": ["string", "null"], "maxLength": 10},
            "copied text": {"type": "string", "maxLength": 300}, "new text": {"type": "string", "maxLength": 1500}, "choice": {"enum": column["words"]}}[column["kind"]]


def missing(columns: Sequence[Column], value: Row, source: Source) -> Optional[str]:
    """What the form claims although the item does not contain it, in words for the model."""
    for c in columns:
        given, name = value.get(c["name"]), c["name"]
        if given in (None, ""):
            continue
        if c["kind"] == "amount":
            said, there = amounts(_digits(str(given))), amounts(source.text)
            dated = any(len(d.strip(" .")) >= len(str(given).strip(" .")) for d, _ in find_dates(str(given)))
            if dated or not said:
                return f'"{str(given)[:40]}" is {"a date, not" if dated else "not"} the number for "{name}". Copy only the number, or leave it empty if there is none.'
            if not any(a.raw == b.raw or abs(a.value - b.value) < 1e-9 for a in said for b in there) and said[0].value not in number_words(source.text):
                return f'"{str(given)[:40]}" for "{name}" does not stand in the item. Copy the amount as it is written there, or leave it empty if there is none.'
        if c["kind"] == "date" and not date_in(str(given), source.text):
            return f'the date {given} for "{name}" is not in the item. Use the date of the item, or null if there is none.'
        if c["kind"] == "copied text" and len(str(given)) > 2 and source.find(str(given)) is None and not _nearly(plain(str(given)), plain(source.text)):
            return f'the words "{str(given)[:60]}" for "{name}" are not in the item. Copy them from the item.'
    return None


def _nearly(given: str, text: str) -> bool:
    """Words may have another ending or order than in the item. Every digit, and every code with digits, must be the same."""
    digits, there = re.sub(r"\D", "", given), re.sub(r"\D", "", text)
    codes = [w for w in re.findall(r"\w+", given) if re.search(r"\d", w) and re.search(r"[^\W\d_]", w)]
    if digits not in there or any(c not in re.sub(r"[\W_]", "", text) for c in codes):
        return False
    words = [w for w in re.findall(r"[^\W\d_]+", given) if len(w) > 2]
    return sum(w[:5] in text for w in words) >= 0.7 * len(words) if words else bool(digits)


def date_in(date: str, text: str) -> bool:
    """Can this date be read from the text? The day must be there, and the month as a number or a word.

    12.03.2024 has the day first. 03/04/2024 can be read both ways and is accepted both ways.
    """
    found = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date)
    if not found:
        return False
    year, month, day = (int(x) for x in found.groups())
    written = [way for _, ways in find_dates(text) for way in ways]
    if any(m in (month, None) and d == day and y in (year, None) for y, m, d in written):
        return True
    short = [(int(a), int(b), mark) for a, mark, b in re.findall(r"(?<![\d.,/])(\d{1,2})([./])(\d{1,2})(?![\d/]|[.,]\d)", text) if 1 <= int(b) <= 12 or mark == "/"]
    if any((a, b) == (day, month) or mark == "/" and (b, a) == (day, month) for a, b, mark in short):
        return True
    if any(d for _, _, d in written) or day in {a for a, b, _ in short} and month != day:      # the item has a date, and it is another one
        return False
    numbers = whole_numbers(text)                            # "on the 12th": the month comes from the message
    years = {n for n in numbers if 1900 < n < 2200}
    return day in numbers and (year in years or not years)


def _clean(value: Any) -> Any:
    if isinstance(value, float) and value == int(value):
        return int(value)
    return value.strip() if isinstance(value, str) else value


# ---------------------------------------------------------------- the person's own form of the list

def as_asked(job: Job, found: Listing, rows: List[Row], names: Sequence[str], like: str = "") -> str:
    """All items in the form the person asked for.

    The model writes the reply for two items only. Code learns the form from the first and checks it
    against the second. If they do not match, a plain form is used.
    """
    said = [{n: show(r.get(n), like) for n in names} for r in rows]
    a, b = _unlike([_pieces(found, i, s) for i, s in enumerate(said)])
    if b:
        lines = [f"Item {found.items[i].name}: " + "; ".join(f"{n} = {v}" for n, v in said[i].items()) for i in (a, b)]
        prompt = (f"{found.instruction}\n\n---\nThe items have been handled. Two of the results:\n" + "\n".join(lines) +
                  "\nWrite the reply exactly in the form the message asks for, as if the list had only these two items. "
                  "Leave out totals and everything else about the whole list. No explanation.")
        try:
            sample = job.ask([system(ROLE), user(prompt)], what="form of the reply", limit=600)
            form = layout(sample.text.strip(), _pieces(found, a, said[a]), _pieces(found, b, said[b])) if sample.finish == "stop" else None
        except (EngineError, OutOfTime):
            form = None
        if form and all(len(v) <= 40 for one in said for v in one.values()):
            shown = form[1](_pieces(found, b, said[b]))      # "positive" alone: which item is that?
            if not re.search(rf"(?<!\w){re.escape(found.items[b].name)}(?!\w)", shown) and plain(found.items[b].text)[:20] not in plain(shown):
                form = None
        if form:
            before, render, between, after = form
            return before + between.join(render(_pieces(found, i, said[i])) for i in range(len(rows))) + after
    return "\n".join(f"{item.name}: " + ", ".join(values.values()) for item, values in zip(found.items, said))


def _pieces(found: Listing, index: int, values: Dict[str, str]) -> Dict[str, str]:
    return {**values, "#name": found.items[index].name, "#text": found.items[index].text.strip()}


def _unlike(said: List[Dict[str, str]]) -> Tuple[int, int]:
    """Two items that differ in as many columns as possible, and none with the same word twice: from "3: 3" nobody learns which one is the number of the item."""
    if len(said) < 2:
        return 0, 0
    clear = [i for i, one in enumerate(said) if len({v.casefold() for v in one.values() if v}) == sum(bool(v) for v in one.values())]
    first = clear[0] if clear else 0
    rest = [i for i in (clear if len(clear) > 1 else range(len(said))) if i != first]
    return first, max(rest, key=lambda i: (sum(said[i][k] != said[first][k] for k in said[first]), -i))


Render = Callable[[Dict[str, str]], str]


def layout(text: str, one: Dict[str, str], two: Dict[str, str]) -> Optional[Tuple[str, Render, str, str]]:
    """Take a reply for two items apart: (before, how one item looks, between, after), or None.

    Whatever stands around the values of the first item must stand around those of the second as well.
    """
    needed = [k for k in one if not k.startswith("#")]
    for extra in (["#name", "#text"], ["#name"], ["#text"], []):
        keys = needed + extra
        if any(not one[k] or not two[k] for k in extra):
            continue
        filled = [k for k in keys if one[k] and two[k]]
        if any(one[a].casefold() == one[b].casefold() and two[a].casefold() == two[b].casefold() for a, b in itertools.combinations(filled, 2)):
            return None                                      # "1: 1" and "2: 2": which one is the number of the item?
        for first in itertools.islice(_spots(text, 0, {k: one[k] for k in filled}), 12):
            order = [key for _, _, key in first]
            between_values = [text[x[1]:y[0]] for x, y in zip(first, first[1:])]
            for second in itertools.islice(_spots(text, first[-1][1], {k: two[k] for k in filled}), 12):
                if [key for _, _, key in second] == order and [text[x[1]:y[0]] for x, y in zip(second, second[1:])] == between_values:
                    def render(values: Dict[str, str], order: List[str] = order, gaps: List[str] = between_values + [""]) -> str:
                        return "".join(values[key] + gap for key, gap in zip(order, gaps))
                    before, between, after = text[:first[0][0]], text[first[-1][1]:second[0][0]], text[second[-1][1]:]
                    if len(filled) == len(keys) and _repeats(before, between, after):
                        return before, render, between, after
    return None


def _repeats(before: str, between: str, after: str) -> bool:
    """Is the text between two items only the end of one and the beginning of the next, and no other words?"""
    head = tail = 0
    while head < min(len(before), len(between)) and before[-1 - head] == between[-1 - head]:
        head += 1
    rest = between[:len(between) - head]
    while tail < min(len(after), len(rest)) and after[tail] == rest[tail]:
        tail += 1
    return not re.search(r"[^\W_]", rest[tail:])


def _spots(text: str, start: int, values: Dict[str, str]) -> Iterator[List[Tuple[int, int, str]]]:
    """Places where all these values stand near each other, the closest together first."""
    found: Dict[str, List[Tuple[int, int, str]]] = {}
    for key, value in values.items():
        left = r"(?<!\w)" if value[0].isalnum() else ""
        right = r"(?!\w)" if value[-1].isalnum() else ""
        found[key] = [(m.start(), m.end(), key) for m in re.compile(left + re.escape(value) + right, re.I).finditer(text, start)][:5]
        if not found[key]:
            return
    options = []
    for combination in itertools.islice(itertools.product(*found.values()), 4000):
        spots = sorted(combination)
        if all(x[1] <= y[0] for x, y in zip(spots, spots[1:])):
            options.append((spots[-1][1] - spots[0][0], spots[0][0], spots))
    for _, _, spots in sorted(options, key=lambda o: o[:2]):
        yield spots


def markdown(rows: List[Row], like: str = "") -> str:
    heads = list(rows[0])

    def cell(value: Any) -> str:
        return show(value, like).replace("|", "/").replace("\n", " ")
    return "\n".join(["| " + " | ".join(heads) + " |", "|" + " --- |" * len(heads)] + ["| " + " | ".join(cell(r.get(h)) for h in heads) + " |" for r in rows])
