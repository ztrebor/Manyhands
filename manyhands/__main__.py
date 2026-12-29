"""The command line.

    manyhands                    open the page in the browser
    manyhands look               what this computer is and which model fits it
    manyhands get [MODEL]        download a model (asks first)
    manyhands ask "QUESTION"     one answer in the terminal; --file adds files, --mode chooses the mode
    manyhands remove MODEL       delete a downloaded model
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import fetch, fit
from .client import EngineError, Stopped
from .engine import StartError
from .files import CannotRead, read_text
from .fit import Entry
from .gguf import NotAModel
from .ready import Ready, named, own_model
from .recipes import Task, run
from .server import App, Running, answer_dict, for_a_person, running, serve
from .work import AskFirst, Offer, OutOfTime, spoken

GB = 1e9


def say(text: str = "") -> None:
    print(text, file=sys.stderr, flush=True)


def look(ready: Ready) -> None:
    c, advice = ready.computer, fit.advise(ready.computer, measured=ready.measured(), missing=ready.missing())
    gpu = c.best_gpu
    print(f"This computer: {c.cpu}, {c.cores} cores, {c.memory / fit.GIB:.0f} GB of memory ({c.available / fit.GIB:.1f} GB free now)" +
          (f", graphics: {gpu.name}" if gpu else ", no graphics chip that can help"))
    for note in c.notes:
        print("  " + note)
    print()
    for f in advice.all:
        mark = "best  " if f is advice.best else "sooner" if f is advice.start else "      "
        here = "downloaded" if ready.installed(f.entry) else f"{f.entry.download / GB:.1f} GB to download"
        print(f"{mark} {f.entry.key:14} {here:22} {f.words()}")
    if not all(f.measured for f in advice.all if ready.installed(f.entry)) or not any(f.measured for f in advice.all):
        print("\nThe times are estimates. The first start of a model measures its real speed.")


def pick(ready: Ready, name: Optional[str]) -> Entry:
    """The model the person named, else the running choice: the best one that is downloaded, else the advice."""
    if name:
        if name in ready.entries:
            return ready.entries[name]
        path = named(Path(name).expanduser())
        if path.is_file():
            entry = own_model(path.resolve())
            ready.entries[entry.key] = entry
            return entry
        raise StartError(f"there is no model called {name}. Known: {', '.join(ready.entries)}, or the path of a .gguf file")
    advice = fit.advise(ready.computer, measured=ready.measured(), missing=ready.missing())
    here = [f for f in advice.all if ready.installed(f.entry) and f.room != "no"]
    if here:
        return next((f.entry for f in here if f is advice.best), max(here, key=lambda f: (f.wait <= fit.GOOD, f.entry.quality)).entry)
    return (advice.start or advice.best).entry


def agreed(question: str) -> bool:
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes", "d", "da")


def download(ready: Ready, entry: Entry) -> bool:
    """Show what would be fetched, ask, then fetch. False when the person says no."""
    files = ready.to_fetch(entry)
    if not files:
        return True
    say(f"{entry.name} needs these downloads (licence of the model: {entry.licence}, {entry.page}):")
    for file, size, url in files:
        say(f"  {file}  {size / GB:.2f} GB  {url}")
    if not sys.stdin.isatty():
        raise StartError("the model is not downloaded yet. Run this in a terminal and say yes, or use the page")
    if not agreed(f"Download {sum(s for _, s, _ in files) / GB:.2f} GB now?"):
        return False
    shown = [0.0]

    def progress(done: int, total: int) -> None:
        if time.monotonic() - shown[0] > 0.5 or done == total:
            shown[0] = time.monotonic()
            print(f"\r  {done / GB:.2f} of {total / GB:.2f} GB ({100 * done // max(total, 1)}%)   ", end="", file=sys.stderr, flush=True)
    ready.fetch(entry, progress)
    say("\nDownloaded and checked.")
    return True


def choice(long: AskFirst) -> Optional[Dict[str, Any]]:
    """Work that takes long: what does the person want? None for nothing at all."""
    ways = [Offer("Start", long.seconds, {"allowed": True})] + long.offers
    say(f"{long.what}: this will take about {spoken(long.seconds)} on this computer. Ctrl+C ends it earlier and keeps what is finished.")
    for number, way in enumerate(ways, 1):
        say(f"  {number}  {way.to_dict()['words']}")
    print("Number, or only Enter to leave it: ", end="", file=sys.stderr, flush=True)
    said = sys.stdin.readline().strip()
    return ways[int(said) - 1].send if said.isdigit() and 1 <= int(said) <= len(ways) else None


def ask(ready: Ready, entry: Entry, options: argparse.Namespace) -> int:
    question = options.question if options.question != "-" else read_text("message.txt", sys.stdin.buffer.read())
    files = [(p.name, read_text(p.name, p.read_bytes())) for p in map(named, map(Path, options.file or []))]
    # Somebody has to be there to be asked. A script gets its answer, however long that takes.
    task, mode, allowed = Task(question, files), options.mode, options.yes or options.question == "-" or not sys.stdin.isatty()
    first = running(ready.home)
    if first:
        say(f"{first}. If a model is loaded there, this one comes into memory in addition, and the computer may become slow.")
        if not allowed and not agreed("Load it anyway?"):
            return 1
        ready.log = "engine-ask.log"                         # the other one still needs its own
    ready.start(entry, say)
    for hint in ready.hints:
        say(hint)

    def tell(event: dict) -> None:
        if event["type"] == "recipe" and event["name"] != "direct":
            say(f"Splitting the work: {event['why']}")
        elif event["type"] == "progress":
            print(f"\r{event['title']}: {event['done']} of {event['of']}   ", end="" if event["done"] < event["of"] else "\n", file=sys.stderr, flush=True)
        elif event["type"] == "restart":
            say(event["why"])
    while True:
        job = ready.job(tell, allowed=allowed)

        def enough(*_: Any) -> None:                         # Ctrl+C once: end with what is there; twice: stop at once
            signal.signal(signal.SIGINT, signal.default_int_handler)
            say("\nEnding with what is finished.")
            threading.Thread(target=job.finish, daemon=True).start()
        before = signal.signal(signal.SIGINT, enough)
        try:
            answer = run(job, task, mode)
            break
        except AskFirst as long:
            signal.signal(signal.SIGINT, before)
            more = choice(long)
            if more is None:
                return 1
            allowed, mode = bool(more.get("allowed")), more.get("mode", mode)
            task = replace(task, **{k: v for k, v in more.items() if k in ("goal", "first", "so_far")})
        finally:
            signal.signal(signal.SIGINT, before)
    if options.json:
        print(json.dumps(answer_dict(answer), ensure_ascii=False, indent=1))
        return 0
    print(for_a_person(answer).text)
    say(f"\n[{answer.label.text}]\n[{answer.seconds:.1f} seconds, {answer.calls} requests to the model]")
    return 0


def open_page(ready: Ready, options: argparse.Namespace) -> int:
    app = App(ready)
    try:
        server = serve(app, options.port)
    except Running as first:                                 # the icon was clicked twice, or the page was closed
        say(f"{first}" + (". End it there first, then start it with the other model." if options.model else ""))
        if not options.no_browser and not options.model:
            webbrowser.open(first.address)
        return 1 if options.model else 0
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        entry = pick(ready, options.model)
        if ready.program() and ready.installed(entry):
            app.start(entry.key)
        say(f"Manyhands is running at {address}\nOther programs can use {address}v1 as an OpenAI-style address. Press Ctrl+C to end it.")
        if not options.no_browser:
            threading.Timer(0.5, webbrowser.open, [address]).start()
        server.serve_forever()
    except KeyboardInterrupt:
        say("\nEnding.")
    finally:
        server.server_close()
        app.close()
    return 0


def main(words: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="manyhands", description="Useful AI on the computer you already have.")
    todo = parser.add_subparsers(dest="todo")
    page = todo.add_parser("open", help="open the page in the browser (this also happens without any word)")
    for p in (parser, page):
        p.add_argument("--port", type=int, default=7717)
        p.add_argument("--no-browser", action="store_true", help="do not open a browser window")
        p.add_argument("--model", help="a model from the list, or the path of a .gguf file")
    todo.add_parser("look", help="what this computer is and which model fits it")
    get = todo.add_parser("get", help="download a model (asks first)")
    get.add_argument("model", nargs="?")
    question = todo.add_parser("ask", help="one answer in the terminal")
    question.add_argument("question", help='the question, or "-" to read it from standard input')
    question.add_argument("--file", action="append", help="a file that belongs to the question; can be given several times")
    question.add_argument("--mode", choices=("auto", "quick", "careful", "think"), default="auto")
    question.add_argument("--model")
    question.add_argument("--yes", action="store_true", help="do not ask before work that takes long")
    question.add_argument("--json", action="store_true", help="the answer with everything known about it")
    gone = todo.add_parser("remove", help="delete a downloaded model")
    gone.add_argument("model")
    options = parser.parse_args(words)
    for stream in (sys.stdout, sys.stderr):                  # Windows writes into files in an old alphabet that has no \u0219 and no \u20ac
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))    # end tidily: the engine must not stay behind
    try:
        with Ready() as ready:
            if options.todo == "look":
                look(ready)
            elif options.todo == "get":
                return 0 if download(ready, pick(ready, options.model)) else 1
            elif options.todo == "ask":
                entry = pick(ready, options.model)
                return ask(ready, entry, options) if download(ready, entry) else 1
            elif options.todo == "remove":
                if options.model not in ready.entries:
                    raise StartError(f"there is no model called {options.model}")
                say(f"{ready.remove(ready.entries[options.model]) / GB:.2f} GB freed.")
            else:
                return open_page(ready, options)
    except (StartError, EngineError, OutOfTime, CannotRead, fetch.FetchError, NotAModel, OSError) as problem:
        say(f"This did not work: {problem}")
        return 1
    except (KeyboardInterrupt, Stopped):
        say("\nStopped.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
