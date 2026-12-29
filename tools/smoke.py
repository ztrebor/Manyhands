"""Does the whole program work on this computer, with the real engine and a real model?

    python3 tools/smoke.py                      the smallest model; asks before it downloads anything
    python3 tools/smoke.py --yes minicpm5-2b    for machines without a person: downloads without asking

One short question for every recipe, one answer that is stopped in the middle, and a look whether the
engine is really gone at the end. A small model may get a question wrong, that is only reported. The
script fails (exit code 1) when something of the program itself does not work.
"""

import argparse
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands.__main__ import download, look, say  # noqa: E402
from manyhands.ready import Ready  # noqa: E402
from manyhands.recipes import Task, run  # noqa: E402

REVIEWS = ["The food was wonderful.", "We waited an hour and the soup was cold.", "Friendly staff, lovely garden.", "Never again, the room was dirty.",
           "Great value, we will come back.", "The bill was wrong and nobody cared.", "Best pizza in town!", "Too loud, too expensive, bad service.",
           "A perfect evening.", "The fish smelled old.", "Charming place, excellent wine.", "They lost our booking and were rude.",
           "Quick, warm and delicious.", "Our waiter forgot half the order.", "I loved every bite.", "Broken chairs and a dirty toilet."]
FILL = "The two sides will keep each other informed and will answer letters within a reasonable time. Nothing in this section costs money. "
CONTRACT = "\n\n".join(f"{i}. General rules, part {i}\n" + FILL * 5 + ("The tenant pays a deposit of 940 euro before moving in. " if i == 17 else "") for i in range(1, 31))
QUESTIONS = [
    # recipe that should come up, message, files, a text the right answer contains
    ("direct", "What is the capital of France? Answer in one word.", [], ["paris"]),
    ("calculate", "A bike costs 1250 lei. With a discount of 15%, what do I pay?", [], ["1062.5", "1,062.5", "1.062,5", "1062,5"]),
    ("table", "What is the total?\nBread 7.50 lei\nMilk 12.30 lei\nCheese 34.90 lei\nApples 9.99 lei\nCoffee 41.25 lei\nRice 11.00 lei", [], ["116.94"]),
    ("each", "Is each review positive or negative? How many are negative?\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(REVIEWS, 1)), [], ["negative: 8", "8 negative"]),
    ("read", "How much is the deposit?", [("contract.txt", CONTRACT)], ["940"]),
]


def processes():
    """The engines that run on this computer now, by process number."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, errors="replace", timeout=30).stdout
            return {line.split('","')[1] for line in out.splitlines() if "llama-server" in line}
        out = subprocess.run(["ps", "-A", "-o", "pid=,args="], capture_output=True, text=True, errors="replace", timeout=30).stdout
        return {line.split()[0] for line in out.splitlines() if "llama-server" in line and "smoke.py" not in line}
    except (OSError, subprocess.SubprocessError, IndexError):
        return set()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model", nargs="?", default="minicpm5-1b")
    parser.add_argument("--yes", action="store_true", help="download what is missing without asking")
    options = parser.parse_args()
    before, broken, started = processes(), [], time.monotonic()
    with Ready() as ready:
        look(ready)
        entry = ready.entries[options.model]
        if options.yes:
            for file, size, url in ready.to_fetch(entry):
                say(f"downloading {file}, {size / 1e6:.0f} MB, {url}")
            ready.fetch(entry)
        elif not download(ready, entry):
            return 1
        begin = time.monotonic()
        ready.start(entry, say)
        s, now = ready.speed, ready.engine.settings
        print(f"\n{entry.name} started in {time.monotonic() - begin:.0f} s with {now}")
        print(f"reads {s.read:.0f}, writes {s.write:.1f}, writes {s.together:.1f} side by side in {s.lanes} (tokens per second)")
        for text in ready.hints + ready.engine.notes:
            print(f"note: {text}")
        print(f"\n{'recipe':12}{'came up':12}{'seconds':>8}{'calls':>7}  {'label':8} answer")
        for wanted, message, files, right in QUESTIONS:
            try:
                answer = run(ready.job(seconds=900), Task(message, files))
            except Exception as problem:                     # noqa: BLE001 - every trouble is a finding here
                broken.append(f"{wanted}: {type(problem).__name__}: {problem}")
                print(f"{wanted:12}FAILED: {problem}")
                continue
            good = any(r in answer.text.casefold() for r in right)
            print(f"{wanted:12}{answer.recipe:12}{answer.seconds:8.1f}{answer.calls:7}  {answer.label.kind:8} {'right' if good else 'WRONG'}: {' / '.join(answer.text.split(chr(10)))[-90:]}")
            if not answer.text.strip():
                broken.append(f"{wanted}: an empty answer")
        job, pieces = None, []

        def tell(event):
            if event["type"] == "text" and not pieces:
                pieces.append(1)
                threading.Timer(1.0, lambda: job.finish()).start()
        job = ready.job(tell)
        begin = time.monotonic()
        answer = run(job, Task("Write a very long story about a lighthouse keeper, at least five thousand words."), "quick")
        print(f"\nstopped after {time.monotonic() - begin:.1f} s with {len(answer.text.split())} words kept, label: {answer.label.text}")
        if time.monotonic() - begin > 60 or not answer.text.strip():
            broken.append("Stop did not work")
    for _ in range(40):
        left = processes() - before
        if not left:
            break
        time.sleep(0.5)
    else:
        broken.append(f"the engine still runs after the end: {left}")
    print(f"\n{'; '.join(broken) if broken else 'Everything of the program works on this computer.'} ({time.monotonic() - started:.0f} s)")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
