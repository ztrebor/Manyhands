"""One job: its questions to the engine, what they cost, and what the person sees of it."""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .client import Cancel, Client, EngineError, Reply, Stopped
from .engine import Speed

Message = Dict[str, Any]
Say = Callable[[Dict[str, Any]], None]


class BadForm(ValueError):
    """The model's form cannot be used. The message is written for the model, so that it can do better."""

    def __init__(self, text: str, value: Any = None):
        super().__init__(text)
        self.value = value            # what the model did fill in, when that much could be read


class OutOfTime(Exception):
    """No more requests: the time is up, the person wants the result now, or the model is gone. `text`: what was already written."""

    def __init__(self, text: str = "", why: str = "There was not enough time."):
        super().__init__(why)
        self.text = text


class AskFirst(Exception):
    """This work takes long. The person has to say yes before it starts."""

    def __init__(self, what: str, seconds: float, offers: Sequence["Offer"] = ()):
        super().__init__(f"{what}: about {spoken(seconds)}")
        self.what, self.seconds, self.offers = what, seconds, list(offers)


@dataclass
class Offer:
    """Something the person can choose: a button. `send` goes along with the same request."""
    words: str
    seconds: float
    send: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {"words": f"{self.words} (about {spoken(self.seconds)})" if self.seconds >= 20 else self.words, "send": self.send}


class _Loop(Exception):
    """The answer repeats itself."""


@dataclass
class Model:
    """What the recipes need to know about the running model."""
    name: str = "model"
    context: int = 8192               # tokens one request may use, question and answer together
    reads_well: int = 4000            # tokens in which this model still finds facts reliably
    can_think: bool = False
    letters_per_token: float = 3.5    # measured while working; differs between languages


@dataclass
class Label:
    """What was checked, in words that promise no more than that."""
    kind: str                         # agreed | quoted | partly | none | open (look at this one yourself)
    text: str


@dataclass
class Answer:
    text: str
    label: Label
    recipe: str
    details: List[Dict[str, Any]] = field(default_factory=list)   # rows, quotes, programs: what the page can show
    offers: List[Offer] = field(default_factory=list)             # what could be done next
    cut: bool = False                 # it ends before its end: the time was up, or it became too long
    calls: int = 0
    tokens_in: int = 0
    tokens_read: int = 0              # of those, really read (the rest was known from before)
    tokens_out: int = 0
    seconds: float = 0.0
    warnings: List[str] = field(default_factory=list)             # doubts about the material itself, which a second opinion does not remove


NOT_CHECKED = Label("none", "Not checked: one answer from the model, as it is.")
ASK_FROM = 120.0                  # seconds of work that nobody should start without being asked
LEAST = -15.0                     # a letter that is not among the twenty most likely ones
SURE = 6.0                         # so far ahead (both orders together) a word needs no second look
LETTERS = "ABCDEFGHIJKLMNOP"
SLOW_WRITER = 8.0                 # tokens per second; below this every written word is dear


def spoken(seconds: float) -> str:
    """A rough time in words. It is rounded up: nobody minds when it is ready sooner."""
    if seconds < 55:
        return f"{max(5, int(-(-seconds // 10) * 10))} seconds"
    minutes = seconds / 60
    minutes = next((m for m in (1, 2, 3, 4, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120) if minutes <= m), 0) or int(-(-minutes // 60) * 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes <= 90 else f"{minutes // 60} hours"


# Marks with which a model's own format begins its parts. In a text they must not be taken for such marks.
_MARKS = re.compile(r"<(?=\||/?(?:think|tool_call|tool_response|function)\b)", re.I)


class Job:
    """Runs questions, at most `lanes` at once, and keeps count."""

    def __init__(self, client: Client, model: Optional[Model] = None, speed: Optional[Speed] = None, lanes: int = 1,
                 say: Optional[Say] = None, cancel: Optional[Cancel] = None, seconds: Optional[float] = None, seed: int = 1, allowed: bool = True):
        self.client, self.model, self.speed = client, model or Model(), speed
        self.lanes, self.cancel, self.seed = max(1, lanes), cancel or Cancel(), seed
        self.allowed = allowed                               # False: ask the person before work that takes long
        self.hurry = False                                   # the person wants the result now
        self.lost = ""                                       # why the engine cannot be asked any more
        self._running = Cancel(self.cancel)                  # ends the requests, but not the job
        self._say, self._lock = say, threading.Lock()
        self.start = time.monotonic()
        self.end = self.start + seconds if seconds else None
        self.calls = self.tokens_in = self.tokens_read = self.tokens_out = 0
        self.log: List[Dict[str, Any]] = []
        self.known: Dict[str, str] = {}                      # what was already found out and may be needed twice
        self._letters = self._tokens = 0

    # ------------------------------------------------------------------------------ telling

    def say(self, kind: str, **more: Any) -> None:
        if self._say:
            with self._lock:
                self._say({"type": kind, **more})

    # ------------------------------------------------------------------------------ measuring

    def tokens(self, text: str) -> int:
        """About how many tokens a text has, without asking the engine."""
        return int(len(text) / self.model.letters_per_token) + 1

    def letters(self, tokens: int) -> int:
        return int(tokens * self.model.letters_per_token)

    def measure_text(self, text: str) -> None:
        """Learn this text's letters per token from a sample: Romanian needs far more tokens than English."""
        if len(text) < 400:
            return
        third = max(1, len(text) // 3)
        sample = "".join(text[i:i + 1200] for i in (0, third, 2 * third))
        try:
            count = self.client.count(sample)
        except EngineError:
            return
        if count > 20:
            self.model.letters_per_token = max(1.0, min(6.0, int(len(sample) / count * 0.97 * 4) / 4))      # in steps, so that it does not change with every message

    def seconds(self, tokens_in: float, tokens_out: float, lanes: int = 1) -> float:
        speed = self.speed or Speed(200.0, 10.0)
        return speed.seconds(int(tokens_in), int(tokens_out), lanes)

    @property
    def slow(self) -> bool:
        return bool(self.speed) and self.speed.write < SLOW_WRITER

    def words(self, seconds: float, least: int, most: int) -> int:
        """How many tokens an answer may have: what this computer writes in that time, within limits."""
        return int(max(least, min(most, seconds * (self.speed.write if self.speed else 10.0))))

    def permit(self, what: str, tokens_in: float, tokens_out: float, offers: Sequence[Offer] = ()) -> None:
        """Before work that takes more than two minutes, the person decides. `offers`: cheaper ways."""
        seconds = self.guess(tokens_in, tokens_out)
        if seconds > ASK_FROM and not self.allowed:
            raise AskFirst(what, seconds, offers)
        self.say("time", seconds=round(seconds))

    def guess(self, tokens_in: float, tokens_out: float) -> float:
        """Seconds for work on many parts, on the careful side."""
        return 1.3 * self.seconds(tokens_in, tokens_out, self.lanes)

    def finish(self) -> None:
        """The person wants the result now. Finished parts are kept, running requests end."""
        self.hurry = True
        self._running.stop()

    @property
    def left(self) -> float:
        return self.end - time.monotonic() if self.end else float("inf")

    @property
    def over(self) -> bool:
        """No more requests: put together what is ready."""
        return self.hurry or self.left <= 0

    @property
    def ended(self) -> str:
        """Why the work ends early, in words that follow "when"."""
        return self.lost or ("the time was up" if self.left <= 0 else "it was stopped")

    def check(self) -> None:
        self.cancel.check()
        if self.over:
            raise OutOfTime()

    # ------------------------------------------------------------------------------ asking

    def ask(self, messages: Sequence[Message], *, what: str = "answer", limit: int = 1024, temperature: float = 0.0,
            schema: Optional[Dict[str, Any]] = None, think: bool = False, seed: Optional[int] = None,
            listen: Optional[Callable[[str, str], None]] = None, extra: Optional[Dict[str, Any]] = None, repeats: bool = False) -> Reply:
        """One question. A broken connection is tried again once. If that fails too, the engine is gone: like at the end of the
        time, there are no more requests, and what is finished is kept. Everything else is the caller's business.

        An answer that starts to repeat itself is stopped at once and has the finish "loop", unless `repeats` says that this is fine.
        """
        heard: Dict[str, str] = {"text": "", "thinking": ""}
        checked = {"text": 0, "thinking": 0}

        def hear(kind: str, piece: str) -> None:
            if kind == "reading":
                if self.left <= 0:
                    raise OutOfTime()
                if listen:
                    listen(kind, piece)
                return
            heard[kind] += piece
            if len(heard[kind]) - checked[kind] >= 120:
                checked[kind] = len(heard[kind])
                if not repeats and looping(heard[kind]):
                    raise _Loop()
                if self.left <= 0:
                    raise OutOfTime(heard["text"])
            if listen:
                listen(kind, piece)

        messages = [{**m, "content": _MARKS.sub("\u2039", m["content"])} if isinstance(m.get("content"), str) else m for m in messages]
        kept = ""
        for attempt in (0, 1):
            self.check()
            heard.update(text="", thinking="")
            checked.update(text=0, thinking=0)
            start = time.monotonic()
            try:
                reply = self.client.chat(messages, limit=limit, temperature=temperature, schema=schema, think=think,
                                         seed=self.seed if seed is None else seed, listen=hear, cancel=self._running, extra=extra)
                break
            except Stopped:
                self.cancel.check()
                raise OutOfTime(heard["text"]) from None
            except _Loop:
                reply = Reply(heard["text"], heard["thinking"], "loop", tokens_in=sum(self.tokens(str(m.get("content"))) for m in messages),
                              tokens_out=self.tokens(heard["text"] + heard["thinking"]), seconds=time.monotonic() - start)
                break
            except EngineError as problem:
                kept = heard["text"] or kept
                if not problem.retry or attempt and problem.code:
                    raise
                if attempt:
                    self.lost = "the model stopped answering"
                    self.finish()
                    raise OutOfTime(kept, "The model stopped answering.") from None
                time.sleep(0.5)
        with self._lock:
            self.calls += 1
            self.tokens_in += reply.tokens_in
            self.tokens_read += max(0, reply.tokens_in - reply.tokens_cached)
            self.tokens_out += reply.tokens_out
            self.log.append({"what": what, "in": reply.tokens_in, "known": reply.tokens_cached, "out": reply.tokens_out,
                             "seconds": round(reply.seconds, 2), "finish": reply.finish, "reply": reply.text})
        return reply

    def pick(self, messages: Sequence[Message], words: Sequence[str], *, what: str = "choice") -> str:
        """One of these words: the cheapest answer there is."""
        return self.form(messages, {"enum": list(words)}, what=what, limit=max(12, max(len(w) for w in words)))

    def sure(self, ask: Callable[[str], Sequence[Message]], yes: str, no: str, *, what: str = "choice") -> bool:
        """Yes or no, asked twice with the letters exchanged: small models like one letter better than the other.

        What counts is how strongly the model leans to yes in both together, so a liking for one letter cancels out.
        When the engine does not tell how strongly, both answers must be yes.
        """
        word, margin = self.choose(ask, [yes, no], what=what)
        return word == yes and margin > 0

    def choose(self, ask: Callable[[str], Sequence[Message]], words: Sequence[str], *, what: str = "choice") -> Tuple[str, float]:
        """One of these words, and how far it is ahead of the next one (0: the model does not know).

        Asked twice, the second time with the words in the opposite order.
        """
        letters = LETTERS[:len(words)]
        ahead, said, told_ = {w: 0.0 for w in words}, [], True
        for order in (list(words), list(words)[::-1]):
            lines = "\n".join(f"{letter}: {word}" for letter, word in zip(letters, order))
            for attempt in (0, 1):
                reply = self.ask(ask(f"{lines}\nAnswer only with the letter."), what=what, limit=12, schema={"enum": list(letters)}, temperature=0.4 * attempt, seed=self.seed + attempt)
                try:
                    said.append(order[letters.index(read_form(reply.text, {"enum": list(letters)}))])
                    break
                except BadForm:                              # an engine without forms
                    if attempt:
                        raise
            told_ = told_ and any(letter in reply.first for letter in letters)
            for letter, word in zip(letters, order):
                ahead[word] += reply.first.get(letter, LEAST)
        if not told_:                                        # the engine does not say how strongly: both answers count the same
            return said[0], SURE if said[0] == said[1] else 0.0
        best = sorted(words, key=lambda w: -ahead[w])
        return best[0], ahead[best[0]] - ahead[best[1]]

    def form(self, messages: Sequence[Message], schema: Dict[str, Any], *, what: str = "form", limit: int = 400,
             check: Optional[Callable[[Any], None]] = None, tries: int = 2, repeats: bool = False) -> Any:
        """A filled-in form (JSON). A bad one is sent back once with the reason. Raises BadForm when it stays bad."""
        messages = list(messages)
        for attempt in range(tries):
            value = None
            reply = self.ask(messages, what=what, limit=limit, schema=schema, temperature=0.0 if attempt == 0 else 0.4,
                             seed=self.seed + attempt, repeats=repeats)
            try:
                if reply.cut_off or reply.finish == "loop":
                    raise BadForm("The form was too long. Use fewer words.")
                value = read_form(reply.text, schema)
                if check:
                    check(value)
                return value
            except BadForm as problem:
                if attempt == tries - 1:
                    problem.value = value
                    raise
                messages = messages + [{"role": "assistant", "content": reply.text[:2000]},
                                       {"role": "user", "content": f"That form cannot be used: {problem} Fill in the form again."}]
        raise BadForm("no usable form")

    def together(self, work: Callable[[Any], Any], items: Sequence[Any], title: str = "", done: int = 0) -> List[Any]:
        """work(item) for every item, `lanes` at a time, results in the order of the items.

        The first one runs alone when there are several lanes: it fills the engine's memory with the
        part all of them share, so the others do not have to read it again. A failed item gives its
        exception as result. When the time is up or the engine is gone, items that were not finished give None. `done` counts
        items that were already finished before this call.
        """
        items = list(items)
        results: List[Any] = [None] * len(items)
        total = done + len(items)

        def one(index: int) -> Any:
            if self.over:
                return None
            try:
                return work(items[index])
            except Stopped:
                raise
            except OutOfTime:
                return None
            except (EngineError, BadForm, ValueError) as problem:
                return problem

        def note() -> None:
            self.say("progress", title=title, done=done, of=total)

        note()
        first = 1 if self.lanes > 1 and len(items) > 2 else 0
        if first:
            results[0] = one(0)
            done += 1
            note()
        if self.lanes == 1:
            for i in range(first, len(items)):
                results[i] = one(i)
                done += 1
                note()
            return results
        with ThreadPoolExecutor(self.lanes) as pool:
            waiting = {pool.submit(one, i): i for i in range(first, len(items))}
            try:
                while waiting:
                    ready, _ = wait(waiting, return_when=FIRST_COMPLETED)
                    for future in ready:
                        results[waiting.pop(future)] = future.result()
                        done += 1
                    note()
            except BaseException:
                for future in waiting:
                    future.cancel()
                raise
        return results

    def answer(self, text: str, label: Label, recipe: str, details: Optional[List[Dict[str, Any]]] = None, offers: Sequence[Offer] = (), cut: bool = False) -> Answer:
        return Answer(text.strip(), label, recipe, details or [], list(offers), cut or self.over, self.calls, self.tokens_in, self.tokens_read, self.tokens_out,
                      round(time.monotonic() - self.start, 2))


# -------------------------------------------------------------------------------------------- forms

def read_form(text: str, schema: Dict[str, Any]) -> Any:
    """The JSON in a reply, checked against its description. The engine's own limits are not trusted alone."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    if "enum" in schema:                                     # one word, with or without its quotation marks
        word = text.strip(" \t\n\"'.").lower()
        for choice in schema["enum"]:
            if str(choice).lower() == word:
                return choice
        raise BadForm(f"Answer with one of these words: {', '.join(map(str, schema['enum']))}.")
    if not text.startswith("{") and "{" in text:
        text = text[text.index("{"):]
    try:
        value, _ = json.JSONDecoder(strict=False).raw_decode(text)
    except (ValueError, RecursionError):
        raise BadForm("It is not valid JSON.") from None
    fits(value, schema, "")
    return value


def fits(value: Any, schema: Dict[str, Any], where: str) -> None:
    """Raise BadForm unless the value has the described shape."""
    name = where or "The form"
    if "enum" in schema:
        if value not in schema["enum"]:
            raise BadForm(f"{name} must be one of: {', '.join(map(str, schema['enum']))}.")
        return
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds or []
    right = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
    for kind in kinds:
        if kind in ("number", "integer"):
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf") \
                    and (kind == "number" or value == int(value)):
                break
        elif isinstance(value, right[kind]):
            break
    else:
        if kinds:
            raise BadForm(f"{name} must be of type {' or '.join(kinds)}.")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise BadForm(f'"{key}" is missing.')
        for key, part in schema.get("properties", {}).items():
            if key in value:
                fits(value[key], part, f'"{key}"')
    if isinstance(value, list):
        del value[schema.get("maxItems", len(value)):]       # more than was asked for does no harm
        if len(value) < schema.get("minItems", 0):
            raise BadForm(f"{name} has too few entries.")
        for part in value:
            fits(part, schema.get("items", {}), name)
    if isinstance(value, str) and len(value) > schema.get("maxLength", 10 ** 9) + 1:
        raise BadForm(f"{name} is too long.")


def shape(properties: Dict[str, Dict[str, Any]], required: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """A JSON schema for one flat form; every field is required unless said otherwise."""
    return {"type": "object", "properties": properties, "required": list(properties if required is None else required), "additionalProperties": False}


# -------------------------------------------------------------------------------------- free checks

def looping(text: str) -> bool:
    """Does the end of the text repeat itself? Small models sometimes get stuck."""
    for size in range(1, 241):
        piece = text[-size:]
        if piece.strip() and text.endswith(piece * max(5, 200 // size + 1)):
            return True
    return False


def code_problem(text: str) -> Optional[str]:
    """The first error in a Python or JSON block of a reply. The code is only parsed, never run."""
    import ast
    import warnings
    for kind, body in re.findall(r"```(\w*)[^\n]*\n(.*?)```", text, re.S):
        try:
            if kind.lower() in ("python", "py", "python3"):
                if ">>>" in body or re.search(r"^\s*\.\.\.\s*$", body, re.M):
                    continue
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(body)
            elif kind.lower() == "json":
                json.loads(body)
        except SyntaxError as problem:
            return f"Python cannot read line {problem.lineno} of the code: {problem.msg}."
        except (ValueError, RecursionError, MemoryError) as problem:
            return f"The {kind or 'code'} block is not valid: {problem}."
    return None


def has_code(text: str) -> bool:
    return bool(re.search(r"```(?:python3?|py|json)\b[^\n]*\n.*?```", text, re.S | re.I))


def system(text: str) -> Message:
    return {"role": "system", "content": text}


def user(text: str) -> Message:
    return {"role": "user", "content": text}


Pair = Tuple[str, str]
