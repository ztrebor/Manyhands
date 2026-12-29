"""A question that needs arithmetic: worked out in two different ways, and code compares the results."""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .. import calc
from ..amounts import MONEY, amounts, meanings, point_of, same
from ..split import plain
from ..steps import first_slip
from ..work import Answer, Job, Label, Message, Offer, OutOfTime, user
from .base import Task, beside, blanks_left, direct, form, in_lines, news, show, stands, strangers, values_in, write_up

STEPS = """Work out the answer step by step, in at most 10 short lines with one calculation each. Some numbers of the message may not matter.
Then write a line with only three dashes (---) and after it the final reply, exactly in the form the message asks for."""

PROGRAM = """Do not answer yet. Write a short Python program that works out the answer to {what}.
- First give every amount that matters its own variable with a clear name. Leave out numbers that do not matter.
- Then calculate step by step.
- The last line sets answer: a number or text, or a dict with one entry per result if several are asked for, in the order of the message and named with its words.
Write only the program."""

# Small models follow an example far better than a rule: (message, step by step). For the program it is the other way round:
# with examples the 2B model wrote shorter programs with less thought in them, and 10 instead of 19 of 40 were right.
_EXAMPLES = (
    ("The film starts at 19:45 and runs 2 hours 10 minutes, with a break of 15 minutes in the middle. The ticket is 9 euros. Then I walk 20 minutes. "
     "When am I home, and how many minutes was I away if I leave at 19:20?\n\nHome at: <time>\nMinutes away: <number>",
     "19:45 + 2:10 = 21:55\n21:55 + 0:15 = 22:10\n22:10 + 0:20 = 22:30, so I am home at 22:30\nFrom 19:20 to 22:30 it is 3 hours 10 minutes\n3 x 60 + 10 = 190 minutes\n---\n"
     "Home at: 22:30\nMinutes away: 190"),
    ("I rent a ladder from 27 April to 6 May, both days count. The first 3 days cost 12 euros each, every further day 7.50. What do I pay?\n\nTotal: <amount>",
     "27 April to 30 April: 4 days\n1 May to 6 May: 6 days\n4 + 6 = 10 days\n3 x 12 = 36\n10 - 3 = 7 further days\n7 x 7.50 = 52.50\n36 + 52.50 = 88.50\n---\nTotal: 88.50"),
    ("An oven costs 460, today there is 15% off, and the delivery is 29. My sister pays half of everything. What is my share?",
     "460 x 0.15 = 69\n460 - 69 = 391\n391 + 29 = 420\n420 / 2 = 210\n---\nYour share is 210."),
)

THINK_SECONDS = 120               # longer than this nobody is made to wait without being asked
THINK_TOKENS = 1500               # what thinking a sum through usually takes
LIMIT = 800                       # tokens for the steps
SLIPS = 5                         # so many wrong calculations are put right; after that the working is given up


def program_in(text: str) -> str:
    found = re.findall(r"```(?:python3?|py)?[ \t]*\n(.*?)(?:```|\Z)", text, re.S)
    return "\n".join(found) if found else text


def with_examples(messages: List[Message]) -> List[Message]:
    """The examples stand before the conversation, right after the first message with the rules."""
    out = messages[:1]
    for message, steps in _EXAMPLES:
        out += [user(f"{message}\n\n---\n{STEPS}"), {"role": "assistant", "content": steps}]
    return out + messages[1:]


def worked_out(job: Job, messages: List[Message], like: str, what: str, **more: Any) -> str:
    """The answer step by step. Code checks every single calculation: a wrong one is put right, and the model goes on from there."""
    text = ""
    for attempt in range(SLIPS + 1):
        reply = job.ask(messages + ([{"role": "assistant", "content": text}] if text else []), what=what if not text else f"{what}, going on", limit=LIMIT, **more)
        if reply.finish != "stop":
            return ""
        text += reply.text if text else reply.text.lstrip()
        slip = first_slip(text, like)
        if not slip:
            return text.strip()
        text = slip[0] + "\n"
        if more.get("listen"):                               # what the person sees goes back to the corrected line as well
            job.say("restart", why=f"A calculation was put right: {slip[2]} and not {slip[1]}.")
            more["listen"]("text", text)
    return ""


def run_program(job: Job, messages: List[Message], what: str, given: Optional[Dict[str, Any]] = None, temperature: float = 0.0,
                seed: int = 0, look: Optional[Callable[[str], None]] = None, judge: Optional[Callable[[str, Any], None]] = None) -> Tuple[str, Any]:
    """Let the model write a program and the calculator run it. One repair with the real error message.

    `look` sees every program first. It may refuse it (CalcError) or end the attempt with an exception of its own.
    `judge` sees the first program with its result. It may send it back once (CalcError); if nothing better comes, the first result stays.
    """
    problem, first = "", None
    for attempt in (0, 1):
        try:
            reply = job.ask(messages, what=what, limit=500, temperature=temperature, seed=job.seed + seed + attempt)
        except OutOfTime:
            if first:
                return first
            raise
        if reply.cut_off and given is None and temperature == 0:
            raise calc.CalcError("the program is too long")  # it types in the list, and would do so again
        program = program_in(reply.text)
        if given:
            program = calc.without_copy(program, next(iter(given)))
        try:
            if look:
                look(program)
            if reply.cut_off or reply.finish == "loop":
                raise calc.CalcError("the program is too long")
            value = calc.run(program, given=given)[0]
            if not values_in(value):
                raise calc.CalcError("the program does not set answer")
            if judge and attempt == 0:
                first = program, value
                judge(program, value)
            return program, value
        except calc.CalcError as trouble:
            problem = str(trouble)
            messages = messages + [{"role": "assistant", "content": reply.text[:3000]},
                                   user(f"The program did not work: {problem}. Write the whole program again, corrected.")]
    if first:
        return first
    raise calc.CalcError(problem)


def as_python(text: str) -> str:
    """How Python writes the numbers of a message that people write differently: "50.000 is 50000"."""
    said, there = {}, amounts(text)
    three = [a for a in there if a.unit not in MONEY and re.fullmatch(r"[1-9]\d{0,2}[.,]\d{3}", a.raw)]
    doubt = {a.raw for a in three} if len(three) == 1 and point_of(text) is None else set()          # 120.000 people: code cannot know
    for a in there:
        python = str(a.value) if isinstance(a.value, int) else f"{a.value:.15g}"
        if a.raw.replace("\u2212", "-") != python and (len(a.raw) > 3 or not a.raw.isdigit()) and a.raw not in doubt:
            said[a.raw] = python
    out = "The numbers as Python writes them: " + ", ".join(f"{raw} is {python}" for raw, python in list(said.items())[:12]) + ".\n" if said else ""
    return out + "".join(f"If {raw} means thousands here, write {re.sub('[.,]', '', raw)}.\n" for raw in doubt)


# -------------------------------------------------------------------------------------- comparing

def final_part(text: str) -> Tuple[str, str]:
    """(the working, the final reply) of a worked-out answer."""
    line = r"(?:-{3,}|\*{3,}|={3,}|_{3,}|\u2014+)"
    text = re.sub(rf"(?:\s*\n[ \t]*{line}[ \t]*)+\Z", "", text.strip())
    for cut in reversed(list(re.finditer(rf"^[ \t]*{line}[ \t]*$", text, re.M))):
        if text[cut.end():].strip():
            return text[:cut.start()].strip(), text[cut.end():].strip()
    head, gap, tail = text.rpartition("\n\n")
    if gap and amounts(tail):
        return head.strip(), tail.strip()
    head, _, tail = text.rpartition("\n")
    return head.strip(), tail.strip()


def agrees(reply: str, value: Any, message: str) -> Optional[bool]:
    """Does a final reply give the program's result, and no other? None when code cannot tell.

    True stands for the best label there is, so everything doubtful is None: a second new number in the
    reply, several numbers that all stood in the message already, a word instead of a number, a number
    that does not clearly stand beside its own name.
    """
    lines = _line_by_line(reply, value)
    if lines:
        return {"right": True, "wrong": False}.get(lines)
    named = beside(reply, value, message)
    if named == "wrong":
        return False
    values = [_as_number(v) for v in values_in(value)]
    if not values or all(isinstance(v, bool) for v in values):
        return None
    point = point_of(message + "\n" + reply)
    if len(values) == 1 and isinstance(values[0], str):
        text, wanted = plain(reply).strip(" .!*\"'"), plain(values[0]).strip(" .!*\"'")
        if wanted in ("yes", "no", "true", "false"):
            return None
        return True if text == wanted else None if stands(values[0], reply) or len(text.split()) > 3 else False
    if any(isinstance(v, str) for v in values):
        return None if all(stands(v, reply) if isinstance(v, str) else any(same(v, m) for m in meanings(reply, point)) for v in values if not isinstance(v, bool)) else False
    numbers = [calc.to_number(v) or 0.0 for v in values if not isinstance(v, bool)]
    there = news(reply, message)
    if named == "right" and all(any(same(n, m) for m in meanings(reply, point)) for n in numbers):
        return True if all(any(same(n, m) for n in numbers) for m in there) else None
    new = there != meanings(reply, point) or not any(any(abs(v - a.value) < 1e-6 for a in amounts(message)) for m in there for v in m[0])
    fits = [[_fits(n, m, reply) for m in there] for n in numbers]
    if not all(any(f is not False for f in row) for row in fits):        # one of the results is not in the reply
        at = meanings(reply, point)
        repeated = [n for n, row in zip(numbers, fits) if not any(f is not False for f in row)]
        return None if len(repeated) < len(numbers) and all(any(same(n, m) for m in at) for n in repeated) else \
            None if len(numbers) == 1 and any(same(n, m) for n in numbers for m in at) else False
    if any(all(row[k] is not True for row in fits) for k in range(len(there))) or not new and len(there) > len(numbers):
        return None                                          # it says something else as well
    if named == "unclear" or named == "absent" and isinstance(value, dict) and len(value) > 1:
        return None                                          # which number is which?
    places = [next(k for k, f in enumerate(row) if f) for row in fits]
    return places == sorted(places)


def _line_by_line(reply: str, value: Any) -> str:
    """{"Home at": "22:30", "Minutes": 190} against "Home at: 22:30" and "Minutes: 190": "right", "wrong" or "unclear".

    Empty when the reply is not written that way.
    """
    if not isinstance(value, dict) or len(value) < 2 or not any(isinstance(v, str) for v in value.values()):
        return ""                                            # numbers alone are compared by beside()
    unsure = False
    for name, result in value.items():
        line = re.search(rf"^\W*{re.escape(plain(str(name)))}\W*:(.*)$", plain(reply), re.M)
        if not line:
            return ""
        said = line.group(1).strip(" .!*\"'")
        if isinstance(result, str) and plain(result).strip() not in ("yes", "no", "true", "false"):
            if said != plain(result).strip(" .!*\"'"):
                if not (stands(result, said) or len(said.split()) > 3 or re.search(r"[^\W\d_]", said + plain(result))):
                    return "wrong"                           # two times that differ; the same date can be written in many ways
                unsure = True
        elif isinstance(result, bool) or calc.to_number(result) is None:
            unsure = True
        else:
            there = meanings(said, point_of(reply))
            if not any(same(calc.to_number(result) or 0.0, m) for m in there):
                return "wrong"
            unsure = unsure or len(there) > 1
    return "unclear" if unsure else "right"


def _as_number(value: Any) -> Any:
    """"75 lei" is a number too."""
    if isinstance(value, str):
        there = amounts(value)
        left = re.sub(r"[\W\d_]+", " ", value).split()
        if len(there) == 1 and len(left) <= 1:
            return there[0].value / 100 if there[0].unit == "%" and there[0].value < 1 else there[0].value
    return value


def _fits(number: float, meant: Tuple[Set[float], int], reply: str) -> Optional[bool]:
    """Is this number of the reply the result? None: 0.05 against "0.05%", which may be a hundred times too little."""
    if not same(number, meant):
        return False
    if len(meant[0]) == 2 and abs(number) <= 1 and "%" in reply:
        small, large = sorted(meant[0])
        if abs(large - 100 * small) < 1e-9 and abs(number - large) < abs(number - small):
            return None
    return True


def same_end(a: str, b: str, message: str) -> bool:
    """Do two replies give the same results?"""
    one, two = news(a, message), news(b, message)
    if not one or not two:
        return False
    small, large = (one, two) if len(one) <= len(two) else (two, one)
    return all(any(same(v, m) for v in values for m in large) for values, _ in small)


# ------------------------------------------------------------------------------------- the recipe

def calculate(job: Job, task: Task, careful: bool = False) -> Answer:
    """The model thinks it through, and a program that the calculator runs is the second opinion.

    Measured with a 2B model on 40 questions: thinking alone had 35 right, short steps 17, a program 19. When steps and
    program gave the same result, it was wrong 6 times out of 16 (the same model misreads the question twice in the same way);
    when thinking and program did, never. So only that is labelled as agreed. Where thinking takes too long, the short steps
    take its place, and the person is offered the long way.
    """
    message = task.full
    seen = "\n".join([str(m["content"])[:2000] for m in task.history[-2:]] + [message])
    can = job.model.can_think
    long = can and (careful or job.seconds(0, THINK_TOKENS) <= THINK_SECONDS)

    def one(way: str) -> Any:
        if way == "program":
            return run_program(job, task.ask(as_python(seen) + PROGRAM.format(what="the message above")), "program")
        return _thought(job, task) if long else _steps(job, task, "step by step", listen=lambda kind, piece: job.say(kind, piece=piece))

    text, program = job.together(one, ["text", "program"], title="Working it out in two different ways")
    working, reply = text if isinstance(text, tuple) else ("", "")
    code, value = program if isinstance(program, tuple) else ("", None)
    deep = long and bool(reply)
    left = _left_out(code, message)

    def done(label: Label, said: str = "", offers: Sequence[Offer] = ()) -> Answer:
        return job.answer(said or reply or show(value, task.like), label, "calculate", _details(code, value, working, task.like), list(offers))
    more = [Offer("Think it through", job.seconds(0, THINK_TOKENS), {"mode": "careful", "allowed": True})] if can and not long else []
    first = agrees(reply, value, message) if reply and code else False
    if reply and code and not first and agrees(_head(reply), value, message):
        first = True                                         # the result, and below it an explanation with all its numbers
    if first:
        reply = _in_form(reply, value, task)
        if deep:
            return done(Label("agreed", f"Worked out in two different ways, by thinking it through and by a program that was run. Both gave the same result.{left}"))
        return done(Label("partly", f"Short steps and a program that was run gave the same result. Both can have misread the question in the same way.{left}"), offers=more)
    if first is None:
        return done(Label("partly", f"A program that was run says: {show(value, task.like)}. Please compare it with the answer.{left}"), offers=more)
    if job.over:
        if not reply and not code:
            raise OutOfTime()
        return done(Label("open", f"Not compared, because {job.ended}: only one of two ways of working this out was finished."))
    if not reply and not code:
        return direct(job, task)
    if job.slow and not careful:                             # a third attempt takes minutes here: only when the person wants it
        both = [s for s in (show(value, task.like) if code else "", reply[:80]) if s]
        words = f"Not settled: two ways of working this out gave different results ({' / '.join(both)})." if len(both) > 1 else "Only one of two ways of working this out succeeded, so nothing could be compared."
        return done(Label("open", f"{words} Please check it yourself."), offers=more or [Offer("Try once more", job.guess(0, 500), {"mode": "careful", "allowed": True})])

    job.say("progress", title="The two results differ, trying once more", done=2, of=3)
    try:
        third_working, third = _steps(job, task, "short steps") if long else _steps(job, task, "step by step again", temperature=0.7, seed=job.seed + 5)
    except OutOfTime:                                        # then the two results stand side by side
        third_working, third = "", ""
    if third and code and agrees(third, value, message) and not deep:
        reply, working = _in_form(third, value, task), third_working
        return done(Label("partly", f"Two of three attempts, one of them a program that was run, gave the same result. Another one differed.{left}"), offers=more)
    if third and reply and same_end(third, _head(reply), message):
        return done(Label("partly", "Two of three attempts gave the same result. A program came to another one." if code else "Two attempts gave the same result. No program worked for this."), offers=more)
    results = list(dict.fromkeys(([show(value, task.like)] if code else []) + [_head(r)[:60] for r in (reply, third) if r]))
    label = Label("open", f"Not settled: different attempts gave different results ({' / '.join(results)}). Please check this one yourself.") if len(results) > 1 else \
        Label("open", "Only one of the ways of working this out succeeded, so the result could not be compared.")
    if not third and not reply:
        return done(label, write_up(job, message, value if isinstance(value, dict) else {"Result": value}, history=task.history, like=task.like)[0], more)
    return done(label, reply or third, more)


def _thought(job: Job, task: Task) -> Tuple[str, str]:
    """(what stands around the result, the reply) after thinking at length. Nothing when it got stuck."""
    said = job.ask(task.ask(), what="thinking it through", limit=min(6000, max(2500, int(THINK_SECONDS * 3 * (job.speed.write if job.speed else 10)))), think=True)
    reply = in_lines(said.text.strip(), task.full) if said.finish == "stop" else ""
    names = form(task.message)
    if reply and (blanks_left(reply, task.full) or not all(re.search(rf"{re.escape(plain(n))}\W*:", plain(reply)) for n in names)):
        # The result is there, but not as the message wants it: "Each person pays 26.57" instead of "Per person: 26.57".
        again = job.ask(task.ask() + [{"role": "assistant", "content": reply}, user("Now write only the last lines, exactly in the form my message asks for, with these results.")], what="in the form", limit=300)
        short = in_lines(again.text.strip(), task.full)
        if again.finish == "stop" and short and not blanks_left(short, task.full) and not strangers(short, f"{reply}\n{task.full}"):
            return reply, short
        return ("", "") if blanks_left(reply, task.full) else ("", reply)
    return "", reply


def _steps(job: Job, task: Task, what: str, **more: Any) -> Tuple[str, str]:
    """(the working, the reply) in short steps, with every calculation checked by code."""
    text = worked_out(job, with_examples(task.ask(STEPS)), task.full, what, **more)
    return _finished(*final_part(text), task.full) if text else ("", "")


def _head(reply: str) -> str:
    """The result without the explanation that may stand below it."""
    return reply.split("\n\n")[0]


def _finished(working: str, reply: str, message: str) -> Tuple[str, str]:
    """The working and the reply, or no reply when only the empty form of the message stands there."""
    reply = in_lines(reply, message)
    return working, "" if blanks_left(reply, message) else reply


def _in_form(reply: str, value: Any, task: Task) -> str:
    """"You pay 26.57 each" when the message asks for "Per person: <amount>": code writes that line itself. Only for a reply that agrees with the program."""
    names = form(task.message)
    if not names or any(re.search(rf"{re.escape(plain(n))}\W*:", plain(reply)) for n in names):
        return reply
    results = list(value.values()) if isinstance(value, dict) else [value]
    same_names = isinstance(value, dict) and [plain(str(k)) for k in value] == [plain(n) for n in names]
    return "\n".join(f"{n}: {show(v, task.like)}" for n, v in zip(names, results)) if len(results) == len(names) == 1 or same_names else reply


def _left_out(program: str, message: str) -> str:
    """Numbers of the message that the program did not use: the person sees at once when one of them matters."""
    if not program:
        return ""
    used = {round(float(n), 6) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", program.replace("_", ""))}
    out = [a.raw + ("%" if a.unit == "%" else "") for a in amounts(message) if round(abs(a.value), 6) not in used and round(abs(a.value) / 100, 6) not in used]
    out = list(dict.fromkeys(out))
    return f" The program did not use {', '.join(out)}." if 0 < len(out) <= 4 else ""


def _details(program: str, value: Any, working: str, like: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = [{"kind": "steps", "text": working}] if working else []
    return out + ([{"kind": "program", "program": program, "result": show(value, like)}] if program else [])
