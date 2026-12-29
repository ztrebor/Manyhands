"""A text that is longer than this model reads well: part by part, and only confirmed quotes count."""

from __future__ import annotations

import re
from typing import List, Optional, Sequence, Set, Tuple

from .. import split
from ..split import Source, headings, title_at
from ..work import Answer, BadForm, Job, Label, Offer, OutOfTime, shape, system, user
from .base import ROLE, THOUGHT, Task, affordable, blanks_left, direct, in_full, safe, strangers

Spot = Tuple[int, int]
PART = 800                        # tokens of one part when something has to be found
PASSAGES = 10                     # so many of them go into the answer when one fact is looked for
MOST = 30                         # mentions that are copied from one part
GOALS = {
    "find": "an answer that stands in one or a few places of the text",
    "every": "all places where something is mentioned, or something about every single entry, to sort, list, count or add them up",
    "summary": "what the text as a whole says, in short",
    "rewrite": "the whole text once more, translated, corrected or written differently",
}


def read(job: Job, task: Task, careful: bool = False) -> Answer:
    question, text, asked = material(job, task)
    job.measure_text(text)
    if task.files:
        question = in_full(job, task, question)
    goal = task.goal or wanted(job, question, text)
    if goal == "rewrite":
        from .rewrite import rewrite
        return rewrite(job, question, without(text, asked))
    if goal in ("summary", "skim"):
        answer = summary(job, question, text, goal == "skim")
        if answer:
            return answer
        # Not one note from the whole text: most likely it was a question and no summary was wanted. The person agreed to
        # the time for the summary, so only the parts that fit best are searched, and the rest is offered.
        return quotes(job, question, text, asked, False, False, ask_first=False)
    return quotes(job, question, text, asked, goal == "every", careful)


def wanted(job: Job, question: str, text: str) -> str:
    """What the message wants with the text. One word, before anything is read."""
    try:
        return job.pick([system(ROLE), user(
            f"{question}\n\n---\nThe message above is about a long text. It begins like this:\n<part>\n{safe(text[:400].strip())}\n</part>\n\n"
            "Do not answer the message. What does it want?\n" + "\n".join(f"{k}: {v}" for k, v in GOALS.items()) + "\nAnswer only with one of these four words.")], list(GOALS), what="kind of question")
    except BadForm:
        return "find"


def material(job: Job, task: Task) -> Tuple[str, str, List[Spot]]:
    """(the question, the text to read, places in the text that are only the question itself)."""
    if len(task.files) == 1:
        return task.message, task.files[0][1], []
    if task.files:                                          # the file's name stands above each of its parts
        texts = [f"# {name}\n\n" + re.sub(r"^(#+ )", r"#\1", text.strip(), flags=re.M) for name, text in task.files]
        return task.message, "\n\n".join(texts), []

    def which(first: str, last: str) -> Optional[int]:
        try:
            return "AB".index(job.pick([system(ROLE), user(
                "A person sent a long text and said in the same message what is wanted with it. This is the first and the last paragraph of the message:\n"
                f"A:\n<part>\n{safe(first)}\n</part>\nB:\n<part>\n{safe(last)}\n</part>\n\n"
                "Which of the two says what the person wants? The other one belongs to the text. Do not do it now. Answer only with the letter.")], ["A", "B"], what="where the order stands"))
        except BadForm:
            return None
    question, asked = split.question_in(task.message, which)
    return question, task.message, asked


def without(text: str, spots: Sequence[Spot]) -> str:
    """The text without the person's own words around it: nobody wants "Translate this" translated."""
    for a, b in sorted(spots, reverse=True):
        text = text[:a].rstrip() + "\n\n" + text[b:].lstrip()
    lines = text.strip().split("\n")
    while len(lines) > 1 and split.DASHES.fullmatch(lines[0]):
        lines = lines[1:]
    while len(lines) > 1 and split.DASHES.fullmatch(lines[-1]):
        lines = lines[:-1]
    return "\n".join(lines).strip()


# --------------------------------------------------------------------------------- finding something

def quotes(job: Job, question: str, text: str, asked: List[Spot], every: bool, careful: bool, ask_first: bool = True) -> Answer:
    """Collect sentences part by part, look each of them up in the text, and answer from those that are there."""
    cut = split.pieces(text, job.letters(max(300, min(PART, job.model.reads_well // 3))))
    bodies = [text[p.start:p.end].strip() for p in cut]
    heads, source = headings(text), Source(text)
    form = shape({"sentences": {"type": "array", "maxItems": MOST if every else 4, "items": {"type": "string", "maxLength": 500}}})
    rules = (f"{ROLE}\n\nThis is the person's message about a long text:\n<message>\n{safe(question)}\n</message>\nYou get one part of the text at a time. "
             + ("Copy from it, word for word, every sentence with a mention of what is asked for, one entry for each mention."
                if every else "Copy from it, word for word, the sentences that help to answer the message, also exceptions and later changes.")
             + " If this part does not help, give an empty list. Do not answer the message.")
    read_, lost, failed, crowded = [], 0, 0, 0               # type: ignore[var-annotated]
    found: Set[Spot] = set()

    def one(index: int) -> List[str]:
        head = f"({cut[index].title})\n" if cut[index].title else ""
        return job.form([system(rules), user(f"<part>\n{safe(head + bodies[index])}\n</part>\n\nCopy now, or give an empty list.")], form,
                        what=f"part {index + 1}", limit=1600 if every else 400, repeats=every)["sentences"]

    def go(some: Sequence[int], of: int) -> None:
        nonlocal lost, failed, crowded
        some = list(some)
        for index, value in zip(some, job.together(one, some, title="Reading the text part by part", done=len(read_)) if some else []):
            if value is None:
                continue
            read_.append(index)
            if isinstance(value, Exception):
                failed += 1
                continue
            crowded += len(value) >= MOST and every
            begin, inside = cut[index].start, Source(text[cut[index].start:cut[index].end])
            taken: Set[Spot] = set()
            for quote in value:
                places = [(a + begin, b + begin) for a, b in inside.everywhere(quote)]
                place = next((p for p in places if p not in taken), None)       # the same sentence twice is two mentions
                if place is None and not places:
                    near = inside.find(quote)
                    place = (near[0] + begin, near[1] + begin) if near else (source.find(quote) or (None,))[:2]
                if place is None or place[0] is None or len(re.findall(r"\w+", quote)) < (1 if every else 3):
                    lost += 1
                    continue
                taken.add(place)
                a, b = place
                for x, y in asked:                           # the question itself is not an answer
                    if x <= a < y:
                        a = min(b, y + len(text[y:]) - len(text[y:].lstrip()))
                if a < b:
                    found.add((a, b))

    def best(query: str) -> List[int]:
        rest = [i for i in range(len(cut)) if i not in read_]
        return [rest[k] for k, _ in split.rank([f"{cut[i].title} {bodies[i]}" for i in rest], query)] if rest else []

    def time_for(parts: int) -> float:
        return job.guess(parts * (PART + 60), parts * (60 if every else 40))

    offers: List[Offer] = []
    if every or careful or len(cut) <= 3:
        if ask_first:
            job.permit(f"Reading all {len(cut)} parts of the text", len(cut) * (PART + 60), len(cut) * (60 if every else 40),
                       [Offer("Only the parts that fit best", time_for(6), {"goal": "find", "mode": "auto", "allowed": True})])
        go(range(len(cut)), len(cut))
    else:
        at_once = 3 if job.seconds(3 * PART, 0) > 10 else 6
        go(best(question)[:at_once], len(cut))
        if found and not job.over and not job.slow:          # a passage may point to another place: "except as stated in Annex 2"
            go(best(" ".join(text[a:b] for a, b in sorted(found)))[:2], len(cut))
        elif not found and not job.over and len(read_) < len(cut):
            try:
                words = job.ask([system(ROLE), user(f"{question}\n\n---\nDo not answer. Write 5 single words that may stand near the answer in the text, in the language of the text, separated by commas.")],
                                what="other words", limit=40).text
                go(best(f"{question} {words}")[:at_once], len(cut))
            except OutOfTime:
                pass
        rest = len(cut) - len(read_)
        if not found and rest and not job.over and time_for(rest) <= 60:
            go(best(question), len(cut))
        rest = len(cut) - len(read_)
        if rest:
            offers = [Offer("Read the rest too", time_for(rest), {"goal": "find", "mode": "careful", "allowed": True})]

    spots = merge(sorted(found))
    if not every:
        spots = _best(text, spots, question)
    how = f"{len(read_) if len(read_) < len(cut) else 'All'} {'of ' if len(read_) < len(cut) else ''}{len(cut)} parts of the text were read" + (f", {failed} of them could not be used" if failed else "") + \
        (f", {crowded} of them held so many places that some may be missing" if crowded else "")
    shown = [(title_at(heads, a), with_context(text, a, b)) for a, b in spots]
    details = [{"kind": "quotes", "quotes": [{"where": where, "text": t} for where, t in shown], "dropped": lost}]
    if job.over and not read_:
        raise OutOfTime()

    def early(written: str = "") -> Answer:
        """The end has come before the answer: the passages are worth having all the same."""
        listed = written.strip() or "\n".join(f"- {f'({where}) ' if where else ''}{t}" for where, t in shown)
        words = "The passages it is written from are below." if written.strip() else "These passages were found so far." if shown else "Nothing was found so far."
        return job.answer(listed, Label("open", f"Not finished, because {job.ended}. {how}. {words}"), "read", details)
    if job.over:
        return early()
    if not spots:
        reply = job.ask([system(ROLE), user(f"{question}\n\n---\n{'The whole text' if len(read_) == len(cut) else 'A part of the text'} was searched and nothing about this was found in it. "
                                            "Say so in one short sentence, in the language of the message. If the message says what to write in this case, write that.")], what="final reply", limit=200)
        sure = len(read_) == len(cut) and not failed and not lost
        return job.answer(reply.text, Label("partly" if sure else "open", f"{how}. No passage about this was found."), "read", details, offers)

    room, used = job.letters(int(job.model.reads_well * 0.7)), 0
    fits = 0
    for where, t in shown:
        used += len(t) + len(where) + 10
        if used > room and fits:
            break
        fits += 1
    if every and fits < len(shown):                          # too many for one more request: code writes the list
        listed = "\n".join(f"{i + 1}. {f'({where}) ' if where else ''}{t}" for i, (where, t) in enumerate(shown))
        return job.answer(listed, Label("open" if failed or crowded else "quoted", f"{how}. {len(shown)} places were found. They are listed word for word and counted by code."), "read", details)
    passages = "\n".join(f"[{i + 1}] {f'({where}) ' if where else ''}{safe(t)}" for i, (where, t) in enumerate(shown[:fits]))
    count = f"Code counted them: {len(shown)} places. " if every else ""
    try:
        reply = job.ask([system(ROLE), user(
            f"{question}\n\n---\nThe text was searched. These passages stand in it, in this order:\n<part>\n{passages}\n</part>\n{count}"
            "Answer the message from these passages only. If they say different things, mind which one applies. If they do not contain the answer, say so. "
            "Write only the final reply, in the form the message asks for.")],
            what="final reply", limit=job.words(90, 300, 1000), listen=lambda kind, piece: job.say(kind, piece=piece))
    except OutOfTime as stop:
        return early(stop.text)
    if not reply.text.strip():
        listed = "\n".join(f"- {f'({where}) ' if where else ''}{t}" for where, t in shown)
        return job.answer(listed, Label("open", f"{how}. The model wrote no answer. These are the passages that were found."), "read", details, offers)
    # The numbers in front of the passages are not part of the text: neither as a source nor in the reply.
    strange = strangers(re.sub(r"\[\d{1,3}\]", " ", reply.text), "\n".join(f"{where}\n{t}" for where, t in shown[:fits]) + f"\n{question}" + (f"\n{len(shown)}" if every else ""), nouns=True)
    one_ = fits == 1
    words_ = f"{how}. The answer was written from {fits} passage{'' if one_ else 's'} that stand{'s' if one_ else ''} word for word in your text."
    if fits < len(shown):
        label = Label("open", f"{how}. {len(shown)} passages were found, but only the first {fits} fit into the answer.")
    elif strange:
        label = Label("open", f"{words_} But it contains {', '.join(strange[:3])}, which {'does' if len(strange) == 1 else 'do'} not stand in them. Please compare.")
    elif reply.finish != "stop":
        label = Label("open", f"{words_} It may be cut off.")
    elif every and (failed or crowded):
        label = Label("open", words_)
    elif not every and not _holds(job, question, passages):
        label = Label("open", f"{how}. The passages that were found may not contain what you asked for. Please check them below.")
    else:
        label = Label("partly", f"{words_} Whether it draws the right conclusion from them was not checked.")
    return job.answer(reply.text, label, "read", details, offers, reply.finish != "stop")


PROOF = """Now check this. Copy from the text, word for word, the sentences that your answer stands on, one per line. If the text does not say it, write only NO."""
AGAIN = "Now write the final reply to my message, corrected if necessary, exactly in the form it asks for."


def look_again(job: Job, task: Task) -> Answer:
    """A text that the model can read in one go: answer, copy the sentences the answer stands on, write the final reply.

    Measured with a 2B model on 40 documents: 15 right with a quick first answer, 25 when the model thinks before it; the thought-through
    answers alone had 20. Reading part by part had 2 right on the documents where one pass had 7.
    """
    order, text, _ = material(job, task)
    think = affordable(job) and not task.most
    try:
        first = job.ask(task.ask(), what="thinking it through" if think else "answer", limit=THOUGHT if think else job.words(180, 600, 2000), think=think, listen=lambda kind, piece: job.say(kind, piece=piece))
        if think and (first.finish != "stop" or not first.text.strip() or blanks_left(first.text, order)):
            job.say("restart", why="Thinking it through led nowhere. Answering directly.")
            first = job.ask(task.ask(), what="answer", limit=job.words(180, 600, 2000), listen=lambda kind, piece: job.say(kind, piece=piece))
    except OutOfTime as stop:
        if not stop.text.strip():
            raise
        return job.answer(stop.text, Label("open", f"The answer is not finished: it ends here because {job.ended}."), "document", cut=True)
    said = first.text.strip()
    if first.finish != "stop" or not said:
        return direct(job, task)
    talk = task.ask() + [{"role": "assistant", "content": said}, user(PROOF)]
    final, places = "", []                                   # type: ignore[var-annotated]
    try:
        proof = job.ask(talk, what="where it stands", limit=500).text.strip()
        source = Source(text)
        for line in proof.split("\n"):
            quote = line.strip(" \t\"'-*\u2022\u201c\u201d\u201e")
            place = source.find(quote) if len(quote.split()) >= 3 else None
            if place:
                places.append((place[0], place[1]))
        reply = job.ask(talk + [{"role": "assistant", "content": proof}, user(AGAIN)], what="final reply", limit=job.words(180, 600, 2000))
        final = reply.text.strip() if reply.finish == "stop" and not blanks_left(reply.text, order) else said
    except OutOfTime:                                        # the first answer is there
        pass
    heads = headings(text)
    spots = merge(sorted(set(places)))
    details = [{"kind": "quotes", "quotes": [{"where": title_at(heads, a), "text": with_context(text, a, b)} for a, b in spots], "dropped": 0}] if spots else []
    strange = strangers(final or said, f"{text}\n{order}")
    if not final:
        label = Label("open", "Not looked at a second time, because " + (job.ended or "that did not work") + ".")
    elif strange:
        label = Label("open", f"The answer contains {', '.join(strange[:3])}, which {'does' if len(strange) == 1 else 'do'} not stand in your text. Please check it.")
    elif spots:
        label = Label("partly", "The model read the whole text and looked a second time. The passages below stand word for word in your text. Whether the answer draws the right conclusion from them was not checked.")
    else:
        label = Label("none", "The model read the whole text and looked a second time, but gave no passage that stands in it. Not checked.")
    return job.answer(final or said, label, "document", details)


def _holds(job: Job, question: str, passages: str) -> bool:
    """Is the answer in the passages at all? "It does not say" must not be called quoted."""
    try:
        return job.sure(lambda choice: [system(ROLE), user(
            f"<part>\n{passages}\n</part>\n\nSomebody asks:\n{question}\n\n---\nDo not answer. Is what is asked for written in the passages above?\n{choice}")],
            "yes, it is written there", "no, it is not written there", what="is it there")
    except OutOfTime:
        return False


def _best(text: str, spots: List[Spot], question: str) -> List[Spot]:
    """The same sentence only once, and not more passages than a small model can weigh: some copy whatever they see."""
    first = {split.plain(text[a:b]).strip(" .!?"): (a, b) for a, b in reversed(spots)}
    out = [spot for spot in spots if spot in set(first.values())]
    if len(out) <= PASSAGES:
        return out
    ranked = [i for i, _ in split.rank([text[a:b] for a, b in out], question)][:PASSAGES]
    return [spot for i, spot in enumerate(out) if i in ranked]


def merge(spots: List[Spot]) -> List[Spot]:
    out: List[Spot] = []
    for start, end in spots:
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def with_context(text: str, start: int, end: int, most: int = 250) -> str:
    """The quote with the sentence before and after it from the same paragraph, so that it is not misread."""
    left, right = text.rfind("\n\n", 0, start) + 2, text.find("\n\n", end)
    left, right = max(left, 0) if left != 1 else 0, right if right >= 0 else len(text)
    before = [m.end() for m in re.finditer(r"[.!?:;\u2026][\"'\u201d\u00bb)]?\s+|\n", text[left:start])]
    after = [m.end() for m in re.finditer(r"[.!?\u2026][\"'\u201d\u00bb)]?(?=\s)|\n", text[end:right])]
    begin = left + (before[-2] if len(before) > 1 else 0) if before else left
    # The quote may end at its own full stop or just before it.
    own = 0 if re.search(r"[.!?\u2026]$", text[start:end].strip()) else 1
    stop = end + (after[own] if len(after) > own else right - end)
    if start - begin > most:
        begin = text.find(" ", start - most, start) + 1 or start
    if stop - end > most:
        stop = max(end, text.rfind(" ", end, end + most))
    return re.sub(r"\s+", " ", text[begin:stop]).strip()


# --------------------------------------------------------------------------------------- summing up

def summary(job: Job, question: str, text: str, skim: bool) -> Optional[Answer]:
    """Short notes on every part, then one text from the notes. None when nothing was worth a note."""
    whole = text
    heads = headings(text)
    if skim:
        text = beginnings(text)
    size = max(500, min(4000, int(0.8 * job.model.reads_well)))
    most = max(3, size // 800)
    cut = split.pieces(text, job.letters(size), chapter=0.8)
    tokens = job.tokens(text)
    offers = []
    if not skim and len(heads) >= 4:
        short = job.tokens(beginnings(whole))
        if short < 0.6 * tokens:
            offers = [Offer("Only headings and first sentences", job.guess(short + 900, 60 * (short // size + 1) + 300), {"goal": "skim", "allowed": True})]
    job.permit(f"Reading the whole text in {len(cut)} parts", tokens + len(cut) * 150, len(cut) * 35 * most + 300, offers)
    if len(cut) == 1:
        reply = job.ask([system(ROLE), user(f"<part>\n{safe(text)}\n</part>\n\n{question}")], what="final reply", limit=job.words(120, 500, 1500), listen=lambda kind, piece: job.say(kind, piece=piece))
        return job.answer(reply.text, Label("none", "Only the headings and the first sentences below them were read." if skim else "The text was read in one go. The summary was not checked."), "read",
                          cut=reply.finish != "stop")
    rules = (f"{ROLE}\n\nThis is the person's message about a long text:\n<message>\n{safe(question)}\n</message>\nYou get one part of the text at a time. Note at most {most} points of it that matter for the message, "
             "one short line each, with its names, numbers and dates. If nothing in it matters, write only NONE.")

    def one(index: int) -> List[str]:
        head = f"({cut[index].title})\n" if cut[index].title else ""
        said = job.ask([system(rules), user(f"<part>\n{safe(head + text[cut[index].start:cut[index].end].strip())}\n</part>\n\nWrite at most {most} short lines, or NONE.")],
                       what=f"part {index + 1}", limit=60 * most).text
        lines = [re.sub(r"^\s*(?:[-*\u2022\u2013]|\d+[.)])\s*", "", line).strip() for line in said.split("\n")]
        return [line[:400] for line in lines if line and not re.fullmatch(r"\W*none\W*", line, re.I)][:most]

    notes: List[str] = []
    read_ = failed = invented = 0
    for index, value in enumerate(job.together(one, range(len(cut)), title="Reading the text part by part")):
        if value is None:
            continue
        read_ += 1
        if isinstance(value, Exception):
            failed += 1
            continue
        title = f"({cut[index].title}) " if cut[index].title else ""
        for point in value:
            if strangers(point, title + text[cut[index].start:cut[index].end], least=9):    # a number that this part does not contain
                invented += 1
            else:
                notes.append(f"- {title}{point}")
    how = (f"All {len(cut)}" if read_ == len(cut) else f"{read_} of {len(cut)}") + " parts of the text were read" + (", but only headings and first sentences" if skim else "") + (f"; {failed} of them could not be used" if failed else "")
    details = [{"kind": "notes", "notes": list(notes)}]
    if not notes:
        if job.over:
            raise OutOfTime()
        return None
    if job.over:
        return job.answer("\n".join(notes), Label("open", f"Not finished, because {job.ended}. {how}. These are the notes so far."), "read", details)
    try:
        notes = shorten(job, question, notes)
        reply = job.ask([system(ROLE), user(
            f"{question}\n\n---\nThe whole text was read. These notes were taken, in the order of the text:\n<part>\n" + "\n".join(safe(n) for n in notes) +
            "\n</part>\nWrite the final reply to the message from these notes, in the form the message asks for.")],
            what="final reply", limit=job.words(120, 500, 1500), listen=lambda kind, piece: job.say(kind, piece=piece))
    except OutOfTime as stop:
        return job.answer(stop.text or "\n".join(notes), Label("open", f"{how}. The final text is not finished, because {job.ended}."), "read", details)
    if not reply.text.strip():
        return job.answer("\n".join(notes), Label("open", f"{how}. The model wrote no final text. These are its notes."), "read", details)
    words = f"{how}. Whether the summary is right was not checked."
    strange = strangers(reply.text, "\n".join(notes) + question, least=9)
    if strange:
        words += f" It contains {', '.join(strange[:3])}, which {'does' if len(strange) == 1 else 'do'} not stand in the notes."
    if invented:
        words += f" {invented} note{'s' if invented > 1 else ''} with numbers that do not stand in the text {'were' if invented > 1 else 'was'} left out."
    return job.answer(reply.text, Label("open" if failed or strange or reply.finish != "stop" else "none", words), "read", details, cut=reply.finish != "stop")


def beginnings(text: str) -> str:
    """Every heading with the first sentences below it."""
    out, places = [], [p for p, _ in headings(text)]
    for start, end in zip([0] + places, places + [len(text)]):
        part = text[start:end].strip()
        head, _, body = part.partition("\n")
        body = re.sub(r"\s+", " ", body).strip()
        stop = re.search(r"^.{120,400}?[.!?](?=\s)", body)
        if part:
            out.append(f"{head}\n{stop.group() if stop else body[:400]}".strip())
    return "\n\n".join(out)


def shorten(job: Job, question: str, notes: List[str]) -> List[str]:
    """Too many notes for one request: keep the most important ones of each group until they fit."""
    room = job.letters(int(job.model.reads_well * 0.7))
    while sum(map(len, notes)) > room and len(notes) > 6:
        groups: List[List[str]] = [[]]
        for note in notes:
            if groups[-1] and sum(map(len, groups[-1])) + len(note) > room // 2:
                groups.append([])
            groups[-1].append(note)

        def one(group: List[str]) -> List[str]:
            most = max(2, len(group) // 2)
            keep = job.form([system(ROLE), user(f"{question}\n\n---\nWhich of these notes matter most for the message? Give the numbers of at most {most} of them.\n" +
                                                "\n".join(f"{i + 1}. {safe(n[2:])}" for i, n in enumerate(group)))],
                            shape({"numbers": {"type": "array", "minItems": 1, "maxItems": most, "items": {"type": "integer"}}}), what="choose notes", limit=200)["numbers"]
            return [n for i, n in enumerate(group) if i + 1 in keep]

        kept = [n if isinstance(n, list) else group[:max(2, len(group) // 2)] for n, group in zip(job.together(one, groups, title="Putting the notes together"), groups)]
        fewer = [n for part in kept for n in part]
        if not fewer or len(fewer) >= len(notes):
            return notes[:max(6, int(len(notes) * room / sum(map(len, notes))))]
        notes = fewer
    return notes


