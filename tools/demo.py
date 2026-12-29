"""Show the page with a scripted stand-in instead of a model: nothing is downloaded, nothing is computed.

    python3 tools/demo.py [port]

For working on the page. The answers are fixed samples, one per kind of answer: a sorted list, a
calculation, a text with quotes, and a plain answer. A download is only acted out.
"""

import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import server  # noqa: E402
from manyhands.client import EngineError  # noqa: E402
from manyhands.engine import Settings, Speed  # noqa: E402
from manyhands.ready import Ready  # noqa: E402
from tests.scripted import Scripted, fields, words  # noqa: E402

PLAIN = """## A plain answer

Here is some **bold** and *slanted* text, `code`, and a list:

- first point
- second point with <b>no real tags</b>

1. one
2. two

| Fruit | Colour |
|---|---|
| Plum | **blue** |
| Pear | green |

```python
print("hello")
```
"""


def model(prompt, schema, temperature, seed):
    time.sleep(0.35)
    names, choices = fields(schema), words(schema)
    if "BREAK" in prompt:
        raise EngineError("the engine stopped answering", True)
    if "What has to be read to answer it" in prompt:
        about = re.search("these|them|deposit|notice|positive|negative|total|sum", prompt.split("Now the person writes")[1].split("Do not answer")[0], re.I)
        return "A" if about else (re.search(r"^([ABC]): none of this", prompt, re.M) or [0, "A"])[1]
    if choices == ["A", "B"] and re.search(r"^[AB]: yes, (?:a calculation|it is written)", prompt, re.M):
        return re.search(r"^([AB]): yes, ", prompt, re.M).group(1)
    if choices == ["A", "B"]:
        return "A" if re.search(r"^A: (?:go through|an answer to each)", prompt, re.M) else "B"
    if "find" in choices:
        return "summary" if re.search("sum|short|rezum", prompt[:300], re.I) else "find"
    if choices:
        return choices[0] if re.search("great|good|love|bun", prompt, re.I) else choices[1]
    if "whole_list" in names:
        return {"columns": [{"name": "Mood", "kind": "choice", "words": ["positive", "negative"]}], "line_for_every_item": True, "whole_list": "counts"}
    if "sentences" in names:
        return {"sentences": [s for s in re.findall(r"[^.\n]+\.", prompt) if re.search("deposit|notice", s, re.I)][:4]}
    if "Two of the results" in prompt:
        return "\n".join(f"{n}: {v}" for n, v in re.findall(r"Item (\S+): mood = (\w+)", prompt))
    if "code counted this" in prompt:
        return "Negative: " + (re.search(r"mood = negative: (\d+)", prompt) or [0, "?"])[1]
    if "somebody who has not seen the conversation" in prompt:
        return "Sort these reviews into positive and negative and count the negative ones."
    if "Python program" in prompt:
        return "```python\nprice = 1250\ndiscount = 0.15\nanswer = price * (1 - discount)\n```"
    if "three dashes" in prompt:
        return "The discount is 1250 x 0.15 = 187.50.\nSo 1250 - 187.50 = 1062.50.\n---\nYou pay **1,062.50 lei**."
    if "These passages stand in it" in prompt:
        return "The deposit is 900 euro, and the notice period is two months."
    if "at most" in prompt and "NONE" in prompt:
        return "- a point of this part\n- another point"
    if "Write the final reply to the message from these notes" in prompt:
        return "In short: the text has many parts, and each has two points."
    if "LONG" in prompt:
        return "\n\n".join(f"Paragraph {i} of a long answer that keeps going for a while." for i in range(200))
    return PLAIN


class Acted(Ready):
    """Everything about this computer is real; the engine is not."""

    here = set()

    def installed(self, entry):
        return entry.key in self.here

    def program(self):
        return Path("/demo") if self.here else None

    def fetch(self, entry, progress=None, cancel=None):
        total = sum(size for _, size, _ in self.to_fetch(entry))
        for i in range(60):
            if cancel and cancel.wait(0.1):
                raise server.fetch.Cancelled("stopped")
            progress(total * i // 60, total)
        self.here.add(entry.key)

    def start(self, entry, tell=lambda _: None, cancel=None, again=False):
        tell(f"Starting {entry.name} for the first time and measuring its speed.")
        time.sleep(1.5)

        class Engine:
            alive, notes, client, settings = True, [], Slow(model), Settings(8192, 1)

            def stop(self):
                pass
        self.hints = ["This is a scripted stand-in for a model: its answers are fixed samples."]
        self.engine, self.entry, self.speed, self.lanes = Engine(), entry, Speed(150, 12, 12, 1), 1

    def remove(self, entry):
        self.here.discard(entry.key)
        return entry.download


class Slow(Scripted):
    """Writes at a speed a person can watch."""

    def chat(self, messages, *, listen=None, cancel=None, **more):
        def slowly(kind, piece):
            time.sleep(0.05)
            if cancel:
                cancel.check()
            listen(kind, piece)
        return super().chat(messages, listen=slowly if listen else None, cancel=cancel, **more)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        app = server.App(Acted(Path(folder)))
        web = server.serve(app, int(sys.argv[1]) if len(sys.argv) > 1 else 7790)
        print(f"The page with a scripted model: http://127.0.0.1:{web.server_address[1]}/", flush=True)
        try:
            web.serve_forever()
        except KeyboardInterrupt:
            pass
