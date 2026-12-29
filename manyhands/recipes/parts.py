"""Several questions in one message: asked one after the other, like in a conversation, so that a small model drops none of them."""

from __future__ import annotations

import re
from typing import List, Tuple

from ..split import Listing
from ..work import Answer, Job, Label, Message, OutOfTime, user
from .base import Task

# "Only the finished answer" keeps a small model from thinking: one short sentence first makes clearly fewer mistakes.
HOW = 'Say in one short sentence how you get to the answer. Then write on a new line "Answer:" and only the answer, in the language of the question.'


def parts(job: Job, task: Task, found: Listing) -> Answer:
    """Every question is a message of its own, with the questions and answers before it."""
    done: List[Tuple[str, str]] = []
    cut, total = 0, len(found.items)
    job.permit(f"{total} questions, one at a time", job.tokens(task.full) + total * 90, total * 60)
    talk: List[Message] = task.before
    stopped = False
    for index, item in enumerate(found.items):
        job.say("progress", title=f"Question {index + 1} of {total}", done=index, of=total)
        around = f"I have {total} questions. I ask them one at a time.\n{found.before.strip()}".strip() + "\n\n" if not index else ""
        talk = talk + [user(f"{around}Question {item.name}: {item.text}\n\n{HOW}")]
        try:
            reply = job.ask(talk, what=f"question {item.name}", limit=job.words(90, 300, 900))
        except OutOfTime:
            stopped = True
            break
        cut += reply.finish != "stop"
        talk = talk + [{"role": "assistant", "content": reply.text.strip()}]
        done.append((item.name, _bare(_answer(reply.text), item.name) or "(no answer)"))
        job.say("row", item=item.name, values={"answer": done[-1][1]})
    if stopped and not done:
        raise OutOfTime()
    mark = _mark(task.message, found)
    text = "\n".join(mark.replace("1", name, 1) + " " + answer for name, answer in done)
    if stopped:
        return job.answer(text, Label("open", f"Only {len(done)} of {total} questions were answered, because {job.ended}."), "parts")
    job.say("progress", title="Done", done=total, of=total)
    words = f"Each of the {total} questions was answered on its own. {f'{cut} may be cut off.' if cut else 'Whether the answers are right was not checked.'}"
    return job.answer(text, Label("open" if cut else "none", words), "parts", cut=cut > 0)


_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")


def _answer(text: str) -> str:
    """What stands behind the last "Answer:"; everything in one line when the model did not write it."""
    said = re.findall(r"^\W*Answer\W*:\W*?([^\s*].*?)[ *]*$", text, re.M | re.I)
    if not said:
        return re.sub(r"\s+", " ", text).strip()
    first, rest = said[-1].strip(), text[text.rindex(said[-1]) + len(said[-1]):].strip("* \n").split("\n")
    if first.endswith(":") or _ITEM.match(first):            # the answer is a list below it: "Three things:\n- a\n- b"
        entries = [first] if _ITEM.match(first) else []
        for line in rest:
            if not _ITEM.match(line):
                break
            entries.append(line)
        if entries:
            return ("" if entries[0] is first else first + " ") + ", ".join(_ITEM.sub("", e).strip(" *") for e in entries)
    return first


def _bare(text: str, name: str) -> str:
    """The answer without the number the model may have put in front of it."""
    text = text.strip()
    return re.sub(rf"^\W*(?:(?:no|nr|question|answer|[\u00een]ntrebarea|r\u0103spuns\w*)\.?\s+)?{re.escape(name)}\s*(?:[.)]+\s+|[:\-]+\s+(?!\d))", "", text, count=1, flags=re.I)


def _mark(message: str, found: Listing) -> str:
    """How the person wants the numbers written: "1:" in 'Answer as "1: ..."', else as in their own list."""
    wanted = re.search(r"[\"'\u201c\u201e\u00ab(\s]1\s?([:.)=-])\s?\S", found.after or "")
    if wanted:
        return "1" + wanted.group(1)
    used = re.search(r"^\s*\(?1\s?([.):])", message, re.M)
    return "1" + (used.group(1) if used else ".")
