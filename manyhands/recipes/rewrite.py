"""A long text that is wanted once more: translated, corrected or written differently, part by part.

In one pass a small model skips paragraphs of a long text or stops before its end. Here every part is
done on its own, sees how the part before it ended, and code compares numbers and paragraphs.
"""

from __future__ import annotations

import re
from typing import List, Optional

from .. import split
from ..amounts import amounts, day_there, find_dates, hide_days, meanings, number_words, point_of, same, whole_numbers
from ..work import Answer, Job, Label, OutOfTime, system, user
from .base import ROLE, safe

PART = 500                        # tokens
SMALL = 12                        # numbers up to this are often written as words


def rewrite(job: Job, order: str, text: str) -> Answer:
    parts = split.pieces(text, job.letters(min(PART, job.model.context // 6)), chapter=0.5)
    tokens = job.tokens(text)
    job.permit(f"Writing the whole text again in {len(parts)} parts", 1.3 * tokens + len(parts) * 250, 1.3 * tokens)
    rules = (f"{ROLE}\n\nThis is the person's order for a long text:\n<message>\n{safe(order)}\n</message>\nYou get the text part by part. Do what the order asks with the part, completely: every sentence, every paragraph, every number. "
             "Write only the finished part, no introduction and no remarks. Keep blank lines, lists and headings as they are.")
    done: List[str] = []
    trouble: List[str] = []
    try:
        for index, part in enumerate(parts):
            job.say("progress", title="Writing the text part by part", done=index, of=len(parts))
            body = text[part.start:part.end].strip()
            before = f"The part before this one ended like this. It is finished, do not write it again:\n<part>\n{safe(_end(done[-1]))}\n</part>\n\n" if done else ""
            messages = [system(rules), user(f"{before}This is the part to do now:\n<part>\n{safe(body)}\n</part>")]
            limit = max(200, int(job.tokens(body) * 2.5))
            best, wrong = "", ""
            for attempt in (0, 1):
                reply = job.ask(messages, what=f"part {index + 1}", limit=limit, temperature=0.3 * attempt, seed=job.seed + attempt)
                said = re.sub(r"^\s*</?part>\s*|\s*</?part>\s*$", "", reply.text).strip()
                problem = "it is not finished" if reply.finish != "stop" else compare(body, said)
                if not best or not problem:
                    best, wrong = said, problem or ""
                if not problem:
                    break
                messages = messages[:2] + [{"role": "assistant", "content": reply.text[:6000]}, user(f"Something is wrong with this: {problem}. Write the whole part again, correctly.")]
            if wrong:
                trouble.append(f"part {index + 1} ({wrong})")
            job.say("text", piece=("\n\n" if done else "") + best)
            done.append(best)
    except OutOfTime:
        if not done:
            raise
        return job.answer("\n\n".join(done), Label("open", f"Only {len(done)} of {len(parts)} parts are done, because {job.ended}."), "rewrite")
    job.say("progress", title="Done", done=len(parts), of=len(parts))
    words = f"The text was done in {len(parts)} parts. Code compared the dates, the numbers above {SMALL} and the paragraphs of each part with your text" + \
        ("." if trouble else " and found all of them.") + " Smaller numbers, units and the wording were not checked."
    if trouble:
        words += f" Please look at {', '.join(trouble[:4])}{' and more' if len(trouble) > 4 else ''}."
    return job.answer("\n\n".join(done), Label("open" if trouble else "partly", words), "rewrite")


def _end(text: str) -> str:
    """The last two sentences."""
    sentences = re.split(r"(?<=[.!?\u2026])\s+", text.strip())
    return " ".join(sentences[-2:])[-400:]


def compare(before: str, after: str) -> Optional[str]:
    """What code can see: is a number, a date or a paragraph missing? In words for the model."""
    if not after:
        return "nothing was written"
    there, single, words = meanings(after, point_of(after) or None), whole_numbers(after), number_words(after)

    def found(value: float) -> bool:
        return any(same(value, m) for m in there) or value == int(value) and (int(value) in single or value in words)
    all_dates, named = find_dates(before), any(None in way or month for _, ways in find_dates(after) for way in ways for month in [way[1]])
    lost = [said for said, ways in all_dates if not day_there(ways, after) and (named or not any(None in way for way in ways))]
    small, there_before = [], {a.value for a in amounts(before)} | number_words(before)
    for a in amounts(hide_days(before)):
        day = re.fullmatch(r"(\d{1,2})[.](0[1-9]|1[0-2])", a.raw)        # 12.03. may have become "12 March"
        if found(a.value) or day and day_there({(None, int(day.group(2)), int(day.group(1)))}, after):
            continue
        if a.value == int(a.value) and abs(a.value) <= SMALL and not a.unit:
            small.append(a.raw)
        else:
            lost.append(a.raw)
    # A small number may have become a word. It only counts as lost when another one stands there that the text does not have.
    if small and any(1 < v <= SMALL and v not in there_before for v in {a.value for a in amounts(hide_days(after))} | words):
        lost += small
    lost = list(dict.fromkeys(lost))
    if lost:
        return f"the number {lost[0]} is missing" if len(lost) == 1 else f"the numbers {', '.join(lost[:4])} are missing"
    a, b = (len([p for p in re.split(r"\n\s*\n", t.strip()) if p.strip()]) for t in (before, after))
    if a != b:
        return f"the part has {a} paragraph{'s' if a > 1 else ''}, but {b} {'were' if b > 1 else 'was'} written"
    if not 0.4 <= len(after) / max(1, len(before)) <= 2.5 and len(before) > 60:
        return "it is much shorter than the original" if len(after) < len(before) else "it is much longer than the original"
    return None
