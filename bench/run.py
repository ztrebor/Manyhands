"""Does splitting really help? Ask the same questions in several ways and count what is right.

    python3 bench/run.py ask dev minicpm5-2b                      every way, all questions
    python3 bench/run.py ask dev minicpm5-2b --ways once,auto --most 10 --groups list,sums
    python3 bench/run.py report dev                                tables of everything asked so far
    python3 bench/run.py show dev minicpm5-2b auto list-003        one question with its reply and steps
    python3 bench/run.py routes dev minicpm5-2b                    which recipe each group of questions got (after --ways route)

Ways:
    once      the whole message in one pass, what every other chat program does
    auto      the program as people use it: a recipe when one fits
    careful   the same with more attempts
    think     one pass in which the model may reason as long as it wants
    vote      one pass repeated until it has cost as much as `auto` did on the same question, then a vote
    route     only which recipe `auto` would choose, without doing the work: quick, for tuning these choices
    each=4    any setting in front of a colon belongs to the recipes, for trying things: "EACH_FROM=4:auto"

Replies are kept in bench/results/<set>/<model>.jsonl; what is already there is not asked again
(--again asks anew). Several questions run side by side to save time, so the waiting time of one
question is calculated from its tokens and the speed measured with one request alone.
"""

import argparse
import hashlib
import importlib
import json
import math
import random
import re
import statistics
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from grade import grade, numbers, plain  # noqa: E402

from manyhands import fit  # noqa: E402
from manyhands.__main__ import pick  # noqa: E402
from manyhands.ready import Ready  # noqa: E402
from manyhands.recipes import Task, run  # noqa: E402
from manyhands.work import Label, OutOfTime  # noqa: E402

WAYS = ("once", "auto", "vote", "think")
MODULES = [importlib.import_module(f"manyhands.recipes.{name}") for name in ("choose", "each", "read", "calculate", "base", "table", "parts", "rewrite")]
MOST_TRIES = 24


def questions(name):
    path = Path(name) if name.endswith(".jsonl") else HERE / "sets" / f"{name}.jsonl"
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def results_file(set_name, model):
    return HERE / "results" / Path(set_name).stem / (re.sub(r"[^\w.-]", "_", Path(model).name) + ".jsonl")


def code_version():
    """A fingerprint of the program, to see which replies belong to which state of it."""
    digest = hashlib.sha256()
    for path in sorted((HERE.parent / "manyhands").rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def load(set_name, model=None):
    """The newest record of every question, way and model."""
    folder = HERE / "results" / Path(set_name).stem
    out = {}
    for path in [results_file(set_name, model)] if model else sorted(folder.glob("*.jsonl")):
        if path.is_file():
            for line in path.open(encoding="utf-8"):
                r = json.loads(line)
                out[(r["model"], r["way"], r["id"])] = r
    return out


# ------------------------------------------------------------------------------------- asking

def cost(record):
    """Seconds this question would take alone on this computer."""
    return record["tokens_read"] / record["speed"]["read"] + record["tokens_out"] / record["speed"]["write"]


def labelled(text):
    """{"1": "positive", "total": "12"} for a reply made of such lines, else None."""
    found = {}
    lines = [l for l in text.splitlines() if l.strip()]
    for line in lines:
        m = re.match(r"\s*(?:[-*\u2022]\s+)?\**([^:=|]{1,60}?)\**\s*[:=]\s*(.+?)\s*$", line) or re.match(r"\s*(\d{1,3})[.)]\s+(.+?)\s*$", line)
        if m:
            found[plain(m.group(1))] = (m.group(1).strip("* "), m.group(2).strip("* "))
    return found if len(found) >= 2 and len(found) >= 0.6 * len(lines) else None


def elect(replies):
    """The vote: line by line for lists, on the last number for sums, else the reply most like all the others."""
    replies = [r for r in replies if r.strip()] or [""]
    lists = [l for l in map(labelled, replies) if l]
    if len(lists) > len(replies) / 2:
        count = Counter(key for l in lists for key in l)
        keys = [k for l in lists for k in l]
        out = []
        for key in dict.fromkeys(keys):
            if count[key] > len(lists) / 2:
                values = [l[key] for l in lists if key in l]
                best = Counter(plain(v) for _, v in values).most_common(1)[0][0]
                out.append(next(f"{name}: {v}" for name, v in values if plain(v) == best))
        return "\n".join(out)
    ends = [max((numbers(plain(r)) or [set()])[-1], default=None) for r in replies]     # read as the grader reads them
    if sum(e is not None for e in ends) > len(replies) / 2 and all(len(r.split()) < 400 for r in replies):
        best, times = Counter(round(e, 4) for e in ends if e is not None).most_common(1)[0]
        if times > 1:
            return next(r for r, e in zip(replies, ends) if e is not None and round(e, 4) == best)
    bags = [Counter(plain(r).split()) for r in replies]

    def alike(a, b):
        same = sum((a & b).values())
        return 2 * same / max(1, sum(a.values()) + sum(b.values()))
    scores = [sum(alike(a, b) for j, b in enumerate(bags) if j != i) for i, a in enumerate(bags)]
    return replies[scores.index(max(scores))]


def vote(ready, task, budget):
    """Try again and again until as much was spent as the recipe spent; then vote."""
    job = ready.job()
    job.lanes = 1
    speed, replies = ready.speed, []
    while len(replies) < MOST_TRIES:
        first = not replies
        answer = job.ask(task.ask(), what="try", limit=4000, temperature=0.0 if first else 0.7, seed=100 + len(replies))
        replies.append(answer.text.strip())
        spent = job.tokens_read / speed.read + job.tokens_out / speed.write
        if spent >= budget and len(replies) != 2:            # a vote of two decides nothing
            break
    return job.answer(elect(replies), Label("none", f"{len(replies)} tries"), "vote", [{"kind": "tries", "tries": replies}])


def settings_of(way):
    """"EACH_FROM=4,STEPS=...:auto" -> ({"EACH_FROM": 4}, "auto")"""
    more, _, mode = way.rpartition(":")
    return {k: json.loads(v) for k, v in (p.split("=", 1) for p in more.split(",") if p)}, mode


class changed:
    """Change constants of the recipes for a while."""

    def __init__(self, values):
        self.values, self.before = values, []

    def __enter__(self):
        for key, value in self.values.items():
            homes = [m for m in MODULES if hasattr(m, key)]
            if not homes:
                raise SystemExit(f"no recipe has a setting called {key}")
            for m in homes:
                self.before.append((m, key, getattr(m, key)))
                setattr(m, key, value)

    def __exit__(self, *_):
        for m, key, value in self.before:
            setattr(m, key, value)


class choice_only:
    """Every recipe ends as soon as it is clear that it is the one."""

    def __enter__(self):
        choose, each, read, table = (importlib.import_module(f"manyhands.recipes.{name}") for name in ("choose", "each", "read", "table"))
        self.home, self.before = choose, {name: getattr(choose, name) for name in ("parts", "tables", "each", "read", "calculate", "rewrite", "direct")}

        def stop(name):
            return lambda job, *_, **__: job.answer("", Label("none", ""), name)

        def one_by_one(job, task, found, known=None):
            if not each.alone(job, found):
                raise each.NotAlone()
            return stop("each")(job)

        def over_table(job, task, found, known):
            table.over_rows(job, found.instruction, known, may_refuse=True)
            return stop("table")(job)

        def reading(job, task, careful=False):
            question, text, _ = read.material(job, task)
            return stop("read " + (task.goal or read.wanted(job, question, text)))(job)
        for name in self.before:
            setattr(choose, name, {"each": one_by_one, "tables": over_table, "read": reading}.get(name) or stop(name))

    def __exit__(self, *_):
        for name, old in self.before.items():
            setattr(self.home, name, old)


class Gone(Exception):
    """The engine has ended: nothing that comes after this says anything about the recipes."""


def ask_one(ready, q, way, budget=0.0, alone=False):
    task = Task(q["message"], [(f["name"], f["text"]) for f in q.get("files") or []])
    _, mode = settings_of(way)
    problem = ""
    job = ready.job(seconds=1800)
    if not alone:
        job.lanes = 1
    try:
        if mode == "vote":
            answer = vote(ready, task, budget)
        else:
            answer = run(job, task, {"once": "quick", "route": "auto"}.get(mode, mode))
    except (OutOfTime, Exception) as trouble:                # noqa: BLE001 - a failure counts as a wrong answer, and is shown
        problem = f"{type(trouble).__name__}: {trouble}"
        answer = job.answer("", Label("open", "failed"), "failed")
    if job.lost or not ready.client:
        raise Gone()
    speed = ready.speed
    points = grade(answer.text, q)
    return {"id": q["id"], "group": q["group"], "way": way, "model": ready.entry.key, "points": points, "right": all(points), "reply": answer.text,
            "label": answer.label.kind, "recipe": answer.recipe, "calls": answer.calls, "tokens_in": answer.tokens_in, "tokens_read": answer.tokens_read,
            "tokens_out": answer.tokens_out, "seconds": answer.seconds, "alone": alone, "speed": {"read": speed.read, "write": speed.write}, "problem": problem,
            "steps": [{k: (v if k != "reply" else v[:4000]) for k, v in s.items()} for s in job.log], "details": json.loads(json.dumps(answer.details, default=str))}


def choose_questions(items, groups, most):
    """The same ones every time: spread evenly over each group."""
    out = []
    for group in dict.fromkeys(q["group"] for q in items):
        mine = [q for q in items if q["group"] == group]
        if groups and group not in groups:
            continue
        if most and most < len(mine):
            mine = [mine[int(i * len(mine) / most)] for i in range(most)]
        out += mine
    return out


def ask(options):
    items = choose_questions(questions(options.set), options.groups.split(",") if options.groups else None, options.most)
    if options.ids:
        items = [q for q in questions(options.set) if q["id"] in options.ids.split(",")]
    with Ready() as ready:
        entry = pick(ready, options.model)
        if options.slots or options.context:                 # more room than a person needs, to finish the test sooner
            wish = fit.fit(ready.computer, entry).settings
            wish = replace(wish, slots=options.slots or wish.slots, context=options.context or wish.context)
            ready._known = lambda *_: None                   # neither use nor change what was measured for daily use
            ready._remember = lambda *_: None
            real = fit.first_settings
            fit.first_settings = lambda computer: wish if computer is ready.computer else real(computer)
        ready.start(entry, lambda t: print(t, file=sys.stderr))
        for hint in ready.hints:
            print(hint, file=sys.stderr)
        slots = ready.engine.settings.slots
        side = 1 if options.alone else slots
        done = {} if options.again else load(options.set, entry.key)
        version, path, lock = code_version(), results_file(options.set, entry.key), threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"{entry.name}: reads {ready.speed.read:.0f} and writes {ready.speed.write:.1f} tokens per second alone; {side} questions side by side", file=sys.stderr)
        for way in options.ways.split(","):
            todo = [q for q in items if (entry.key, way, q["id"]) not in done]
            fresh, start, gone = [], time.monotonic(), threading.Event()
            kept = load(options.set, entry.key)

            def go(q):
                basis = kept.get((entry.key, options.like, q["id"]))
                if settings_of(way)[1] == "vote" and not basis or gone.is_set():
                    return None
                try:
                    record = ask_one(ready, q, way, cost(basis) if basis else 0.0, options.alone)
                except Gone:
                    return gone.set()
                record["version"] = version
                with lock:
                    fresh.append(record)
                    with path.open("a", encoding="utf-8") as out:
                        out.write(json.dumps(record, ensure_ascii=False) + "\n")
                    if sys.stderr.isatty():
                        print(f"\r{way}: {len(fresh)} of {len(todo)}, right {sum(r['right'] for r in fresh)}   ", end="", file=sys.stderr, flush=True)
                return record
            with changed(settings_of(way)[0]), choice_only() if settings_of(way)[1] == "route" else nullcontext(), ThreadPoolExecutor(side) as pool:
                list(pool.map(go, todo))
            if todo:
                print(("\r" if sys.stderr.isatty() else "") + f"{way}: {len(fresh)} questions, {sum(r['right'] for r in fresh)} right, {time.monotonic() - start:.0f} seconds"
                      + (f", {sum(bool(r['problem']) for r in fresh)} failed" if any(r["problem"] for r in fresh) else "") + " " * 10, file=sys.stderr)
            if gone.is_set():
                raise SystemExit(f"{ready.ending() if not ready.client else 'The model stopped answering.'} The {len(fresh)} finished answers of this run are kept. The same command goes on with the others.")
    (routes if options.ways.endswith("route") else report)(options)


# ----------------------------------------------------------------------------------- reporting

def share(values):
    return 100 * sum(values) / len(values) if values else float("nan")


def interval(pairs, rounds=4000):
    """The difference of two ways in points of 100, with a 95% range: draw the questions again and again."""
    rng = random.Random(1)
    n = len(pairs)
    diffs = [b - a for a, b in pairs]
    draws = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(rounds))
    return 100 * sum(diffs) / n, 100 * draws[int(0.025 * rounds)], 100 * draws[int(0.975 * rounds) - 1]


def chance(pairs):
    """How often such a one-sided split would come up if both ways were equally good (exact McNemar test)."""
    only_a, only_b = sum(a > b for a, b in pairs), sum(b > a for a, b in pairs)
    n = only_a + only_b
    if not n:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(only_a, only_b) + 1)) / 2 ** n)


def points(r):
    return sum(r["points"]) / len(r["points"])


def report(options):
    records = load(options.set)
    wanted = {options.model} if getattr(options, "model", None) else None
    for model in sorted({m for m, _, _ in records if not wanted or m in wanted or any(m.endswith(str(w)) for w in wanted)}):
        mine = {(w, i): r for (m, w, i), r in records.items() if m == model}
        ways = sorted({w for w, _ in mine}, key=lambda w: (WAYS + (w,)).index(w))
        groups = list(dict.fromkeys(r["group"] for r in mine.values()))
        print(f"\n## {model} on {Path(options.set).stem}\n")
        print("| way | questions | " + " | ".join(groups) + " | all right | points | typical wait | slowest tenth | tokens read / written |")
        print("|---|" + "---|" * (len(groups) + 6))
        for way in ways:
            rs = [r for (w, _), r in mine.items() if w == way]
            waits = sorted(cost(r) for r in rs)
            cells = []
            for g in groups:
                part = [r["right"] for r in rs if r["group"] == g]
                cells.append(f"{sum(part)}/{len(part)}" if part else "")
            print(f"| {way} | {len(rs)} | " + " | ".join(cells) + f" | {share([r['right'] for r in rs]):.1f}% | {share([points(r) for r in rs]):.1f}% | {statistics.median(waits):.1f} s | "
                  f"{waits[int(0.9 * (len(waits) - 1))]:.0f} s | {statistics.mean(r['tokens_read'] for r in rs):.0f} / {statistics.mean(r['tokens_out'] for r in rs):.0f} |")
        for a, b in [(a, b) for a in ways for b in ways if a != b and a in ("once", "vote") and b not in ("once", "vote")] + ([("once", "vote")] if "vote" in ways else []):
            both = [i for (w, i) in mine if w == a and (b, i) in mine]
            if len(both) < 10:
                continue
            pairs = [(mine[a, i]["right"], mine[b, i]["right"]) for i in both]
            diff, low, high = interval(pairs)
            print(f"\n{b} against {a}, {len(both)} questions: {diff:+.1f} points (95% range {low:+.1f} to {high:+.1f}); "
                  f"{sum(y > x for x, y in pairs)} gained, {sum(y < x for x, y in pairs)} lost, p = {chance(pairs):.3f}", end="")
        print()
        for way in ways:
            kinds = {}
            for (w, _), r in mine.items():
                if w == way:
                    kinds.setdefault((r["recipe"], r["label"]), []).append(r["right"])
            if way not in ("once", "vote", "think"):
                print(f"\n{way}: " + "; ".join(f"{recipe}/{label} {sum(v)}/{len(v)} right" for (recipe, label), v in sorted(kinds.items())))
        versions = Counter(r.get("version") for r in mine.values())
        if len(versions) > 1:
            print(f"\n(made with {len(versions)} states of the program: {dict(versions)})")


USUAL = {"list": ("table", "each"), "document": ("read find", "read every", "each"), "sums": ("calculate",), "questions": ("parts",), "everyday": ("direct",), "traps": ("direct",)}


def routes(options):
    """Which recipe did each question get, and which ones got another than their group is made for?"""
    mine = {(w, i): r for (m, w, i), r in load(options.set).items() if m == options.model or options.model.endswith(m)}
    for way in sorted({w for w, _ in mine if settings_of(w)[1] == "route"}):
        rs = [r for (w, _), r in mine.items() if w == way]
        print(f"\n## {way}: {options.model} on {Path(options.set).stem}, {statistics.mean(cost(r) for r in rs):.1f} s for the choice on average\n")
        for group in dict.fromkeys(r["group"] for r in rs):
            some = [r for r in rs if r["group"] == group]
            odd = [f"{r['id']} {r['recipe']}" for r in some if r["recipe"] not in USUAL.get(group, ())]
            print(f"{group}: " + ", ".join(f"{name} {n}" for name, n in Counter(r["recipe"] for r in some).most_common()) + (f"\n    other than usual: {'; '.join(odd)}" if odd else ""))


def show_one(options):
    q = next(q for q in questions(options.set) if q["id"] == options.id)
    print("MESSAGE:\n" + q["message"])
    for f in q.get("files") or []:
        print(f"\nFILE {f['name']} ({len(f['text'])} characters)" + ("\n" + f["text"][:3000] if options.full else ""))
    r = load(options.set)[(options.model, options.way, options.id)]
    print("\nREPLY:\n" + r["reply"] + f"\n\nLABEL {r['label']}  RECIPE {r['recipe']}  CALLS {r['calls']}  TOKENS {r['tokens_read']}/{r['tokens_out']}  {r['problem']}")
    for check, ok in zip(q["expect"], r["points"]):
        print("  ok   " if ok else "  WRONG", json.dumps(check, ensure_ascii=False))
    print("NOTE:", q.get("note"))
    if options.full:
        for s in r["steps"]:
            print(f"\n--- {s['what']} (read {s['in'] - s['known']} of {s['in']}, wrote {s['out']}, {s['finish']})\n{s['reply']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    todo = parser.add_subparsers(dest="todo", required=True)
    a = todo.add_parser("ask")
    a.add_argument("set")
    a.add_argument("model")
    a.add_argument("--ways", default=",".join(WAYS))
    a.add_argument("--groups")
    a.add_argument("--ids")
    a.add_argument("--most", type=int, help="at most this many questions per group")
    a.add_argument("--slots", type=int, help="questions side by side")
    a.add_argument("--context", type=int, help="tokens of memory for all of them together")
    a.add_argument("--like", default="auto", help="the way whose cost `vote` may spend")
    a.add_argument("--alone", action="store_true", help="one question at a time, as a person would wait for it")
    a.add_argument("--again", action="store_true")
    r = todo.add_parser("report")
    r.add_argument("set")
    r.add_argument("model", nargs="?")
    w = todo.add_parser("routes")
    w.add_argument("set")
    w.add_argument("model")
    s = todo.add_parser("show")
    for name in ("set", "model", "way", "id"):
        s.add_argument(name)
    s.add_argument("--full", action="store_true")
    options = parser.parse_args()
    {"ask": ask, "report": report, "routes": routes, "show": show_one}[options.todo](options)


if __name__ == "__main__":
    main()
