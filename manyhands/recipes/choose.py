"""Which recipe fits a request? Code looks first; the model is asked only when code cannot tell.

One pass is the rule. A recipe has to have a reason: many items, a table, a calculation, or a text that is longer than this model reads well.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterator, List, Optional, Sequence, Tuple

from .. import split
from ..calc import CalcError
from ..client import EngineError
from ..split import plain
from ..work import Answer, AskFirst, BadForm, Job, Label, Message, Offer, system, user
from .base import ROLE, SEEN, Task, affordable, direct, files_in, in_full, in_lines, recent, safe, show, shown, stands
from .calculate import calculate
from .each import NotAlone, each
from .parts import parts
from .read import look_again, material, read, wanted, without
from .rewrite import rewrite
from .second import TOKENS, affordable as both_ways, compared
from .table import NeedsJudgement, Table, earlier, table_of, tables

EACH_FROM = 12                # with fewer items one pass does well enough
TABLE_FROM = 5                # rows
LONG = 4000                   # tokens: a text of this length with many paragraphs is not simply a list
SHORT = 1200                  # tokens: several questions below a longer text are about that text, and belong together
REWRITE_FROM = 900            # tokens of a text that is wanted once more: translated or corrected
ITEM_MOST = 0.7               # of the length this model reads well: a longer item needs reading of its own
Plan = Tuple[str, str, Callable[[], Answer]]


def run(job: Job, task: Task, mode: str = "auto", again: bool = False) -> Answer:
    """Answer a request. A recipe that fails gives way to the next one, and the last one is always one plain pass.

    Raises AskFirst when the work would take long and the person has not said yes yet, and OutOfTime when it had to end without any result.
    """
    whole = "\n".join([str(m.get("content")) for m in task.history] + [task.full])
    if job.tokens(whole) > 0.4 * job.model.context:          # near the limit it matters that Greek or Chinese need more tokens than English
        job.measure_text(whole)
    about = gather(job, task) if mode in ("auto", "careful") and task.role == ROLE and not task.so_far else About(task)
    task, dropped = shortened(job, about.task)
    note = ""
    for name, why, action in plans(job, task, "quick" if about.direct else mode):
        job.say("recipe", name=name, why=why)
        if name == "direct" and not job.over:
            job.end = None                                   # the limit is for split work: one plain pass takes as long as it takes
        try:
            answer = action() if name != "direct" else direct(job, task, think=mode == "think", note=note, first_think=mode in ("auto", "careful") and not about.direct and worth_thinking(job, task))
        except (NotAlone, NeedsJudgement):
            continue
        except AskFirst as question:
            for offer in question.offers if about.wide else ():
                offer.send["every_file"] = True
            raise
        except (BadForm, CalcError, EngineError) as problem:
            if name == "direct" and isinstance(problem, EngineError) and problem.code == 400 and "context" in str(problem) and not again:
                job.model.letters_per_token *= 0.7           # it was longer than thought: leave out more of the conversation
                return run(job, about.task, "quick" if mode == "quick" or about.direct else mode, again=True)
            if name == "direct" and isinstance(problem, EngineError) and problem.code == 400 and "context" in str(problem):
                raise EngineError("This is longer than the running model can take in at once. Ask about a shorter part of it, or begin a new conversation.", code=400) from problem
            if name == "direct" or isinstance(problem, EngineError) and not problem.retry and problem.code != 400:
                raise
            note = "Splitting this request did not work, so this is one plain answer from the model. It was not checked."
            job.say("restart", why="Splitting this request did not work. Trying another way.")
            continue
        if name in ("table", "each") and mode in ("auto", "careful"):
            answer = compared(job, task, answer, LONG)
        if not answer.text.strip():                          # whatever the reason: nobody should look at an empty page
            answer.text, answer.label = "No answer was found.", Label("open", answer.label.text)
        answer.text = in_lines(answer.text, task.message)
        for offer in answer.offers if about.wide else ():
            offer.send["every_file"] = True
        if about.only and name in ("table", "each", "read", "rewrite"):
            answer.label = replace(answer.label, text=f"{answer.label.text} {about.only}")
            answer.offers.append(Offer("Read the earlier ones as well" if len(about.aside) != 1 else f"Read {about.aside[0]} as well", 0, {"every_file": True}))
        if dropped and name in ("direct", "calculate", "parts", "document"):       # the others do not look at the conversation anyway
            answer.label = replace(answer.label, text=answer.label.text + " This conversation has become long, so its beginning was left out.")
            if about.aside:
                answer.offers.append(Offer(f"Look it up in {about.aside[0]}" if len(about.aside) == 1 else "Look it up in the files", 0, {"goal": "find", "allowed": True}))
        return answer
    raise EngineError("no answer")


# ----------------------------------------------------------------------- what is the message about?

@dataclass
class About:
    """The task with the material that this message is about."""
    task: Task
    aside: Sequence[str] = ()         # names of files that it is not about
    only: str = ""                    # what the person should know: earlier files were not read
    wide: bool = False                # the earlier files are meant as well
    direct: bool = False              # one pass over the whole conversation


def gather(job: Job, task: Task) -> About:
    """Usually a message is about the newest file. "And both months together?" needs the earlier ones as well, and "write a poem" none.

    Only the model can tell. It is asked once, and only when a recipe would look at some of the files and not at the others.
    """
    given = _given(task)                                     # [(place in the conversation, name, text)], oldest first
    came = bool(task.files) and task.at >= len(task.history)
    own = split.listing(task.message) if not came else None
    if task.every_file:
        return About(_all_of(task, given, own), wide=True)
    if task.goal or not given and not task.table:
        return About(task)
    new = came or own is not None or job.tokens(task.message) > 400       # the message brings its own material
    last = given[-1][0] if given else -1
    if task.table and task.table_at < last:                  # something newer was written or attached since that answer
        task = replace(task, table=[])
    now = [(name, text) for place, name, text in given if place == last] if came or not new else []
    old = [(name, text) for place, name, text in given if place != last or not now]
    if new and not old:
        return About(task)
    whole = _all_of(task, given, own)
    called = any(stands(name, task.message) or len(stem) >= 4 and stands(stem, task.message) for name, _ in old for stem in [name.rsplit(".", 1)[0]])
    if not heavy(job, task) and not (own and heavy(job, replace(task, files=[], table=[]))) and not (old and heavy(job, whole)):
        return About(task)                                   # one pass sees everything anyway
    about = "all" if called else concerns(job, task, now, old, new, own is not None)       # "and in april.csv?" leaves no doubt
    if about == "all":
        found = split.listing(whole.message, whole.files)
        if found and found.kind != "files" or job.tokens(whole.full) > job.model.reads_well:
            return About(whole, wide=True)
        return About(task, direct=True)
    names, missed = _named([name for name, _ in now]) or "this message", _named([name for name, _ in old])
    if about == "new" and (came or not new):
        return About(_typed(task, last) if now and last != task.at and not came else task, [name for name, _ in old], f"Only {names} was read for this, not {missed}." if old else "")
    # The files go back to their place in the conversation: the model can see them, but no recipe reads them.
    history = task.history[:task.at] + shown(task.files) + task.history[task.at:]
    return About(replace(task, files=[], table=[], history=history, at=0), [name for name, _ in task.files], f"Only this message was read for this, not {missed}." if new else "")


def _typed(task: Task, place: int) -> Task:
    """A list that was typed into an earlier message becomes the material. The files go back to their place in the conversation."""
    text = split.tidy(str(task.history[place]["content"]))
    found, lines = split.listing(text), text.split("\n")
    if not found:
        return task
    first, stop = (found.before.count("\n") + 1 if found.before else 0), len(lines) - (found.after.count("\n") + 1 if found.after else 0)
    history = task.history[:task.at] + shown(task.files) + task.history[task.at:]
    at = place + (2 if task.files and task.at <= place else 0)
    history[at] = user(found.instruction or "(a list)")
    return replace(task, files=[("the list from before", "\n".join(lines[first:stop]))], history=history, at=at)


def _named(names: Sequence[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _given(task: Task) -> List[Tuple[int, str, str]]:
    """Files and lists that came before this message, or with it as a file: (place in the conversation, name, text)."""
    out: List[Tuple[int, str, str]] = []
    for place in range(len(task.history) + 1):
        if place == task.at or place == len(task.history) < task.at:
            out += [(place, name, text) for name, text in task.files]
        message = task.history[place] if place < len(task.history) else {}
        inside = files_in(message)
        if inside:
            out += [(place, name, text) for name, text in inside]
        elif message.get("role") == "user" and str(message["content"]).count("\n") >= TABLE_FROM - 1:
            found = split.listing(str(message["content"]))
            if found and len(found.items) >= TABLE_FROM:
                words = re.sub(r"\s+", " ", found.instruction).strip()
                out.append((place, f'the list under "{words[:40]}{"..." if len(words) > 40 else ""}"' if words else "the list from before", _as_file(found)))
    return out


def _as_file(found: split.Listing) -> str:
    return "\n".join(([found.header] if found.header else []) + [item.text for item in found.items])


def _all_of(task: Task, given: Sequence[Tuple[int, str, str]], own: Optional[split.Listing]) -> Task:
    """The task with everything that was given so far as its files."""
    files = [(name, text) for _, name, text in given] + ([("the list in this message", _as_file(own))] if own else [])
    history = [m for i, m in enumerate(task.history) if not files_in(m) and not (m["content"] == SEEN and i and files_in(task.history[i - 1]))]
    return replace(task, message=own.instruction if own else task.message, files=files, table=[], history=history, at=len(history), every_file=False)


def heavy(job: Job, task: Task) -> bool:
    """Would the files lead to a recipe? If not, one pass sees everything and nobody has to ask what the message is about."""
    if task.table or job.tokens(task.full) > job.model.reads_well:
        return True
    found = split.listing(task.message, task.files)
    return bool(found) and (len(found.items) >= EACH_FROM or len(found.items) >= TABLE_FROM and table_of(found, task.like) is not None)


def concerns(job: Job, task: Task, now: Sequence[Tuple[str, str]], old: Sequence[Tuple[str, str]], new: bool, own: bool) -> str:
    """What has to be read for the answer: "new" (the newest material), "all" (earlier material as well) or "none"."""
    def begins(some: Sequence[Tuple[str, str]]) -> List[str]:
        return [f'{name}, which begins like this: {safe(re.sub(chr(10), " / ", text.strip())[:200])}' for name, text in some[-4:]]
    given = begins(old) + begins(now) + ([f"a table with {len(task.table)} rows, made for an answer before, with the columns {', '.join(task.table[0])}"] if task.table else [])
    newest = "what stands in this message itself" if new and not now else _named([name for name, _ in now]) or "that table"
    ways = [("new", f"only {newest}" if old else "look it up in what was given")]
    if old:
        ways.append(("all", f"{_named([name for name, _ in old])} as well, or instead"))
    if not new:
        ways.append(("none", "none of this: it is about something else"))
    talk = recent(task, 2)
    message = f"{own_words(task.message)}\n(and a list)" if own else task.message
    try:
        said = job.pick([system(ROLE), user(
            (f"This is how a conversation went so far:\n<part>\n{safe(talk)}\n</part>\n" if talk else "") + "The person has given this, the oldest first:\n<part>\n" + "\n".join(given) +
            f"\n</part>\n\nNow the person writes:\n<message>\n{safe(message[:6000])}\n</message>\n\nDo not answer this message. What has to be read to answer it?\n" +
            "\n".join(f"{letter}: {words}" for letter, (_, words) in zip("ABC", ways)) + "\nAnswer only with the letter.")], list("ABC"[:len(ways)]), what="which files?")
        return ways["ABC".index(said)][0]
    except BadForm:
        return ways[0][0]


def own_words(message: str) -> str:
    """A message without the list in it."""
    found = split.listing(message)
    return found.instruction if found else message


def plans(job: Job, task: Task, mode: str) -> Iterator[Plan]:
    """The recipes that fit, best first."""
    careful = mode == "careful"
    size = job.tokens(task.full)
    fits_well = size <= job.model.reads_well
    # Another program that brings its own rules, or an answer that goes on, gets exactly one pass.
    if mode not in ("quick", "think") and task.role == ROLE and not task.so_far:
        asked = split.questions(task.message) if not task.goal and size <= SHORT else None
        several = bool(asked)
        alone = careful and not affordable(job)              # one at a time was no better than all at once, neither in practice nor in the exam
        if asked and (alone or len(asked.items) >= TABLE_FROM or size >= REWRITE_FROM) and not wants_answers(job, task, asked):
            asked = None                                     # with a few short ones nothing else comes into question anyway
        if asked and alone:
            yield "parts", f"{len(asked.items)} questions, one at a time", lambda: parts(job, task, asked)
        found = split.listing(task.message, task.files) if not asked and not task.goal else None
        known = table_of(found, task.like) if found else None
        if task.table and not asked and not task.goal:
            found, known = finished(task, found, known)
        if known and len(known.rows) >= TABLE_FROM and not task.first:
            yield "table", f"a table with {len(known.rows)} rows, read by code", lambda: tables(job, task, found, known)
        goal = task.goal
        if found and not known and (not fits_well or size > LONG) and found.kind != "files":
            # Every long text with many paragraphs looks like a list. Its entries are only taken one at a time when all of them matter.
            question, text, _ = material(job, task)
            goal = wanted(job, in_full(job, task, question) if task.files else question, text)
            found = found if goal == "every" else None
        if found and (len(found.items) >= EACH_FROM or found.kind == "files") and all(job.tokens(i.text) <= job.model.reads_well * ITEM_MOST for i in found.items):
            yield "each", f"{len(found.items)} items, one at a time", lambda: each(job, task, found, known, TOKENS if both_ways(job, task, LONG) else 0)
        if not fits_well or task.goal:
            yield "read", "a long text, read part by part", lambda: read(job, replace(task, goal=goal), careful)
        elif not several and _numbers(task) >= 2 and size < 1500 and needs_calculation(job, task):
            yield "calculate", "a calculation, done in two different ways", lambda: calculate(job, task, careful)
        elif not asked and size >= REWRITE_FROM:
            order, text = _order_and_text(job, task)
            wish = (goal or wanted(job, order, text)) if order else ""
            if wish == "rewrite":
                yield "rewrite", "a long text, written again part by part", lambda: rewrite(job, in_full(job, task, order), text)
            elif wish in ("find", "every"):
                yield "document", "a question about a text, looked at twice", lambda: look_again(job, task)
    if size > job.model.context - 300:
        raise EngineError("This text is longer than the running model can take in at once, and reading it in parts did not work.")
    yield "direct", "one pass", lambda: direct(job, task)


def finished(task: Task, found: Optional[split.Listing], known: Optional[Table]) -> Tuple[Optional[split.Listing], Optional[Table]]:
    """The rows of an earlier answer take the place of the list they came from: what was read once is not read again."""
    table = earlier(task.table)
    if not table:
        return found, known
    if not found or not _same_rows(table, found, known):     # the list itself is not at hand, it had a line for the total, or the rows were sorted
        first = next(iter(table.rows[0]))
        items = [split.Item(str(r[first]), str(r["text"]) if "text" in r else "; ".join(f"{k}: {show(v, task.like)}" for k, v in r.items())) for r in table.rows]
        found = split.Listing("rows", items, task.message)
    return found, table


def _same_rows(table: Table, found: split.Listing, known: Optional[Table]) -> bool:
    """Do the rows of an earlier answer belong to these items, one by one?"""
    def alike(new: Any, old: Any) -> bool:                   # long texts may have been cut short
        return new == old or isinstance(new, str) and isinstance(old, str) and bool(new) and plain(old).startswith(plain(new)[:60])
    if len(found.items) != len(table.rows):
        return False
    if known:
        return all(alike(row[k], old[k]) for row, old in zip(table.rows, known.rows) for k in old if k in row)
    return all(alike(row.get("text", item.text), item.text) and alike(str(row.get("item", item.name)), item.name) for row, item in zip(table.rows, found.items))


def _numbers(task: Task) -> int:
    """How many numbers the message has. "And with 19% on top?" also counts on those of the messages before."""
    own = split.count_numbers(task.message)
    return own + (split.count_numbers("\n".join(str(m["content"])[:4000] for m in task.history[-2:])) if own else 0)


def _order_and_text(job: Job, task: Task) -> Tuple[Optional[str], str]:
    order, text, own = material(job, task)
    text = without(text, own)
    return (order, text) if order.strip() and job.tokens(text) >= 0.6 * REWRITE_FROM and len(order) < 0.4 * len(text) else (None, text)


def wants_answers(job: Job, task: Task, asked: split.Listing) -> bool:
    """Does the person want a short answer to each question? "How many of these quiz questions are about animals?" wants something else,
    and for long texts one question after the other has not been shown to be better."""
    ways = ("a short answer to each one of them (a word, a number, a sentence)", "a longer text for each one of them (explain, describe, write)",
            "something else (count, sort, translate, correct or sum them up, or they only stand in a text of somebody else)")
    try:
        word, lead = job.choose(lambda choice: task.ask(f"Do not answer yet. This message holds {len(asked.items)} questions or points, from \"{safe(asked.items[0].text)[:80]}\" to \"{safe(asked.items[-1].text)[:80]}\". What does the person want with them?\n" + choice),
                                ways, what="what the questions are for")
        return word == ways[0] and lead > 0
    except BadForm:
        return False


def worth_thinking(job: Job, task: Task) -> bool:
    """May the model think before it answers? Measured with the 2B model: trick questions 18 of 25 right instead of 11, everyday questions 23 of 30
    instead of 19 and none made worse. Asking the model first whether a message is worth it lost a third of that, so nobody is asked."""
    return not job.over and affordable(job) and task.role == ROLE and not task.so_far and not task.most and job.tokens(task.full) <= LONG


def needs_calculation(job: Job, task: Task) -> bool:
    """Numbers alone do not make a calculation: "What happened in 1989 and in 1990?" """
    return job.sure(lambda choice: task.ask(f"Do not answer yet. Does somebody have to calculate with the numbers of this message to answer it (add, multiply, percent, prices, time)?\n{choice}"),
                    "yes, a calculation is needed", "no, nothing has to be calculated", what="kind of question")


def shortened(job: Job, task: Task) -> Tuple[Task, bool]:
    """Make a long conversation fit: (the task, was something left out?).

    The latest long text becomes a file, so that it can still be searched. Older ones are left out, and
    then the oldest messages.
    """
    def size(some: Sequence[Message]) -> int:
        return sum(job.tokens(str(m.get("content"))) for m in some)

    def room_beside(files: Sequence[Tuple[str, str]]) -> int:
        """Tokens for the conversation. A short message does not count, so that the room is the same from question to question."""
        text, message = sum(job.tokens(t) for _, t in files), job.tokens(task.message)
        well = job.model.reads_well - text - (message if message > 600 else 0)
        return max(0, min(max(well, job.model.reads_well // 2), job.model.context - text - message - 1200))

    history, files, at, dropped = list(task.history), list(task.files), task.at, False
    room = room_beside(files)
    if size(history) <= room:
        return task, False
    long = [i for i, m in enumerate(history) if m.get("role") == "user" and job.tokens(str(m.get("content"))) > max(400, 0.4 * room)] if task.role == ROLE else []
    for i in long:
        text = str(history[i]["content"])
        names = re.findall(r'^<file name="([^"\n]*)">$', text, re.M) if text.startswith("<file name=") else []
        if i == long[-1] and not names and (i >= at or not files):    # newer than the files: now the messages are about this one
            dropped = dropped or bool(files)
            files, at = [("earlier text", text)], i
            history[i] = user(f"{text[:200].strip()} ... (the whole text is attached)")
        else:
            dropped = True
            history[i] = user(f"(Files that were attached here: {', '.join(names)}. They are left out now.)" if names else f"{text[:200].strip()} ... (the rest is left out now)")
    room = room_beside(files)                                # none beside a very long text: that one is read in parts anyway
    cut = beginning([size([m]) for m in history], [m.get("role") == "user" for m in history], room or job.model.reads_well // 2)
    return replace(task, history=history[cut:], files=files, at=max(0, at - cut)), dropped or cut > 0


def beginning(sizes: Sequence[int], own: Sequence[bool], most: int) -> int:
    """With which message the conversation begins when only `most` tokens of it fit. `own`: which messages are the person's.

    The conversation is followed from its first message on: whenever it outgrows its room, half of it goes.
    So the beginning stays the same for many questions, and the engine need not read everything again each time.
    """
    start = 0
    for end in range(1, len(sizes) + 1):
        if sum(sizes[start:end]) > most:
            while start < end and (sum(sizes[start:end]) > most / 2 or not own[start]):
                start += 1
    while start < len(own) and not own[start]:
        start += 1
    return start
