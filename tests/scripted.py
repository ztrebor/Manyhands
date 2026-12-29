"""A stand-in for a model, for testing the recipes: a function decides what it says to each request.

It answers through the same interface as the real client and keeps everything that was asked, so a
test can also look at the wording and the number of requests.
"""

import json
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands.client import Reply  # noqa: E402
from manyhands.work import Job, Model  # noqa: E402


class Prompt(str):
    """The last message; `rules` is the first one and `messages` all of them."""
    rules = ""
    messages = ()
    column = ""                           # what a question for yes or no is about


PLAN = {"type": "object", "properties": {"columns": {}, "line_for_every_item": {}, "whole_list": {}}}


def plan_text(said):
    """The plan of a list in the lines in which a model writes it."""
    kinds = {"yes/no": "yes / no", "amount": "number", "count": "how many"}
    return "".join(f"note: {c['name']} = {' / '.join(c['words']) or kinds.get(c['kind'], c['kind'])}\n" for c in said["columns"]) + \
        "show: " + ("only totals" if not said["line_for_every_item"] else "every item" if said["whole_list"] == "nothing" else "both")


class Scripted:
    def __init__(self, answer):
        self.answer = answer              # answer(prompt, schema, temperature, seed) -> text, dict or Reply
        self.asked = []
        self.lock = threading.Lock()

    def count(self, text):
        return max(1, len(text) // 4)

    def chat(self, messages, *, limit=1024, temperature=0.0, schema=None, think=False, seed=None, listen=None, cancel=None, extra=None):
        prompt = Prompt(messages[-1]["content"])
        prompt.rules, prompt.messages = messages[0]["content"], messages
        with self.lock:
            self.asked.append(prompt)
        if cancel:
            cancel.check()
        letters = (schema or {}).get("enum") == ["A", "B"]
        plan = "note ::=" in (extra or {}).get("grammar", "")
        letter = re.search(r"^([AB]): yes, (a calculation is needed|it is written there)$", prompt, re.M) if letters else None
        if letter and "written" in letter.group(2):          # the passages of the tests hold the answer
            said = letter.group(1)
        elif letter:                                         # the tests answer this one with yes or no
            yes = self.answer(prompt, {"enum": ["yes", "no"]}, temperature, seed) == "yes"
            said = letter.group(1) if yes else "AB".replace(letter.group(1), "")
        elif letters and "What belongs in its line" in prompt:                   # "<names>" or "<percent>", or "<number>"
            said = re.search(rf"^([AB]): {'something else' if re.search('What belongs in its line .*(?:names|numbers of|percent)', prompt) else 'a number'}", prompt, re.M).group(1)
        elif letters and "Is this true for the item: " in prompt:                 # the same for yes and no; `column` says what was asked
            text, column = re.match(r"(.*)\n\nIs this true for the item: ([^\n]*)\?\n", prompt, re.S).groups()
            old = Prompt(f"{text}\n\nAnswer with one of these words: yes, no.")
            old.rules, old.messages, old.column = prompt.rules, prompt.messages, column
            word = self.answer(old, {"enum": ["yes", "no"]}, temperature, seed)
            said = (re.search(rf"^([AB]): {word}, ", prompt, re.M) or [0, word])[1]
        elif "which fits this item best?" in prompt:         # the tests answer with the word itself
            choices = dict(re.findall(r"^([A-P]): (.*)$", prompt.split("which fits this item best?")[1], re.M))
            names = sorted(choices.values(), key=lambda w: (w == "other", w not in ("positive", "good", "yes", "food", "calm"), w))
            old = Prompt(re.sub(r"\n\n[^\n]*: which fits this item best\?.*", "", prompt, flags=re.S) + "\n\nAnswer with one of these words: " + ", ".join(names) + ".")
            old.rules, old.messages = prompt.rules, prompt.messages
            word = self.answer(old, {"enum": names}, temperature, seed)
            said = next((k for k, w in choices.items() if w == word), word)
        else:
            said = self.answer(prompt, PLAN if plan else schema, temperature, seed)
        if plan and isinstance(said, dict):
            said = plan_text(said)
        if isinstance(said, Reply):
            return said
        text = said if isinstance(said, str) else json.dumps(said, ensure_ascii=False)
        if listen:
            for i in range(0, len(text), 50):
                listen("text", text[i:i + 50])
        if cancel:                        # the person pressed Stop while this was written
            cancel.check()
        words = max(1, len(text) // 4)
        return Reply(text[:limit * 4], "", "length" if words > limit else "stop", tokens_in=len(str(messages)) // 4, tokens_out=min(words, limit), seconds=0.01)


def job(answer, lanes=1, context=8192, reads_well=4000, speed=None, **more):
    client = Scripted(answer)
    return Job(client, Model("scripted", context, reads_well), speed, lanes, **more), client


def words(schema):
    """The words of a one-word question, else an empty list."""
    return list((schema or {}).get("enum", []))


def which(prompt, reads="new"):
    """The letter for "What has to be read to answer it?". `reads`: "new", "all" or "none"."""
    for letter, line in re.findall(r"^([ABC]): (.*)$", prompt.split("What has to be read")[1], re.M):
        if reads == ("none" if line.startswith("none of this") else "all" if line.endswith("as well, or instead") else "new"):
            return letter
    return "A"


def fields(schema):
    return list((schema or {}).get("properties", {}))
