"""Reading a list entry by entry and thinking it through: what counts when they agree, and when not."""

import json
import re
import unittest
from dataclasses import replace

from manyhands.recipes import run
from manyhands.recipes.base import Task
from manyhands.recipes.second import alike, compared, differ, lost
from manyhands.work import Answer, AskFirst, Label, Speed
from tests.scripted import job

TABLE = "How many are unpaid, and how much is that together?\nUnpaid: <number>\nSum: <number>\n\nname;state;amount\n" + "\n".join(f"C{i};{'paid' if i % 2 else 'open'};{i * 10}" for i in range(1, 9))
PROGRAM = """```python
rows_open = [r for r in rows if r["state"] == "open"]
answer = {"Unpaid": len(rows_open), "Sum": sum(r["amount"] for r in rows_open)}
```"""


class Compared(unittest.TestCase):
    def ask(self, thought, speed=Speed(1000, 60)):
        seen = []

        def model(prompt, schema, temperature, seed):
            if schema:
                return json.dumps("A")
            if "rows is a list of" in prompt:
                return PROGRAM
            if "These results are correct" in prompt:
                return "Unpaid: 4\nSum: 200"
            seen.append(prompt)
            return thought
        work, _ = job(model, speed=speed)
        work.model = replace(work.model, can_think=True)
        return run(work, Task(TABLE)), seen

    def test_the_same_result_twice_is_checked(self):
        answer, _ = self.ask("I count them.\n\nUnpaid: 4\nSum: 200")
        self.assertEqual((answer.recipe, answer.label.kind), ("table", "agreed"))
        self.assertRegex(answer.text, r"Unpaid: 4\nSum: 200")

    def test_different_results_are_open_and_both_are_named(self):
        answer, _ = self.ask("Unpaid: 5\nSum: 200")
        self.assertEqual((answer.text, answer.label.kind), ("Unpaid: 5\nSum: 200", "open"))
        self.assertIn("Unpaid: 4 / 5", answer.label.text)
        self.assertNotIn("Sum:", answer.label.text)
        self.assertTrue(answer.details)                      # the table is still there to look it up

    def test_where_nothing_can_be_compared_the_thought_answer_is_shown(self):
        """In the exam the other answer was shown then, and it was wrong every time."""
        global TABLE
        old, TABLE = TABLE, TABLE.replace("Unpaid: <number>\nSum: <number>", "Tell me in words.")
        try:
            answer, seen = self.ask("The even ones are unpaid.")
        finally:
            TABLE = old
        self.assertEqual(len(seen), 1)
        self.assertEqual((answer.text, answer.label.kind), ("The even ones are unpaid.", "none"))
        self.assertIn("cannot tell", answer.label.text)
        self.assertTrue(answer.details)

    def test_a_doubt_about_the_list_stays(self):
        """Two currencies, nothing converted: both ways add them up in the same wrong way."""
        global TABLE
        old, TABLE = TABLE, re.sub(r"(\d+)$", lambda m: m.group() + (" EUR" if int(m.group()) % 40 else " USD"), TABLE, flags=re.M)
        try:
            answer, _ = self.ask("Unpaid: 4\nSum: 200")
        finally:
            TABLE = old
        self.assertEqual(answer.label.kind, "partly")
        self.assertIn("nothing was converted", answer.label.text)

    def test_no_second_opinion(self):
        answer, seen = self.ask("Unpaid: 5\nSum: 200", speed=Speed(100, 4))
        self.assertRegex(answer.text, "Unpaid: 4")           # a slow computer stays with the first way
        self.assertNotEqual(answer.label.kind, "agreed")
        answer, _ = self.ask("Unpaid: <number>\nSum: <number>")
        self.assertRegex(answer.text, "Unpaid: 4")           # the thinking led to nothing
        self.assertNotEqual(answer.label.kind, "agreed")


class Entries(unittest.TestCase):
    """An answer with a line for every entry: code has them all, and a long reply of the model may have lost some."""

    def one(self, n=20, warnings=(), trouble=(), text=""):
        rows = [{"item": str(i), "mood": "good"} for i in range(1, n + 1)]
        return Answer(text or "\n".join(f"{r['item']}: good" for r in rows), Label("open" if trouble or warnings else "partly", "Counts and sums come from code, not from the model."), "each",
                      details=[{"kind": "table", "rows": rows, "trouble": {t: "unsure" for t in trouble}, "whole": True}], warnings=list(warnings))

    def ask(self, one, reply, **more):
        seen = []

        def model(*_):
            seen.append(1)
            return reply
        work, _ = job(model, speed=Speed(1000, 60))
        work.model = replace(work.model, can_think=True)
        return compared(work, Task("Good or bad? One line for each.", **more), one, 4000), seen

    def test_lost_entries(self):
        one = self.one()
        full = "\n".join(f"{i}: bad" for i in range(1, 21))
        self.assertFalse(lost(one, full))
        self.assertTrue(lost(one, full.replace("\n7: bad", "")))
        self.assertTrue(lost(one, "All 20 are bad."))
        self.assertFalse(lost(self.one(text="3 and 5 are good."), "5 is good."), "a selection has no line for every entry")

    def test_the_complete_answer_stays_when_the_thinking_lost_some(self):
        one = self.one()
        answer, _ = self.ask(one, "\n".join(f"{i}: bad" for i in range(1, 16)))
        self.assertEqual((answer.text, answer.label), (one.text, one.label))

    def test_the_label_is_about_the_answer_that_is_shown(self):
        answer, _ = self.ask(self.one(warnings=["Nothing was converted."], trouble=["4"]), "\n".join(f"{i}: bad" for i in range(1, 21)))
        self.assertRegex(answer.text, "1: bad")
        self.assertEqual(answer.label.kind, "open")
        self.assertNotIn("Counts and sums come from code", answer.label.text)
        for words in ("Nothing was converted.", "look at 1 of them yourself: 4.", "table below comes from the second way"):
            self.assertIn(words, answer.label.text)
        self.assertFalse(answer.details[0]["whole"], "the next question must not rest on another table than this answer")

    def test_rows_of_an_earlier_answer_are_settled(self):
        one = self.one()
        answer, seen = self.ask(one, "x", table=[{"item": "1", "mood": "good"}])
        self.assertIs(answer, one)
        self.assertEqual(seen, [])

    def test_the_thinking_counts_when_the_person_is_asked_for_time(self):
        reviews = "Good or bad? One line for each.\n" + "\n".join(f"{i}. The soup was cold, said guest {i}" for i in range(1, 81))
        for can, asks in ((False, False), (True, True)):
            work, _ = job(lambda prompt, schema, *_: "B" if schema else "note: mood = good / bad\nshow: every item", speed=Speed(4000, 45))
            work.model, work.allowed = replace(work.model, can_think=can), False
            try:
                run(work, Task(reviews))
                asked = False
            except AskFirst:
                asked = True
            except Exception:                                # the scripted model does not finish the work
                asked = False
            self.assertEqual(asked, asks)


class Words(unittest.TestCase):
    def test_alike(self):
        for one, two, same in (("808.32 EUR", "808.32", True), ("1.850", "1,850", True), ("7", "8", False), ("Ana", "Ana, Bo", False), ("8:25", "8.25", False),
                               ("guitar", "Guitar.", True), ("INV222", "INV222 (689)", False), ("3 (Ana)", "3 (Bo)", False), ("-40", "40", False), ("-\u20ac50", "50", False), ("10-20", "10-20", True), ("1.12.2026", "11.2.2026", False),
                               ("03.04.2026", "30.4.2026", False), ("3 May 2026", "3 May", True), ("$50", "\u20ac50", False), ("50 EUR", "\u20ac50", True), ("3 paid", "3 not paid", False), ("1.234,50 lei", "1,234.50", True)):
            self.assertEqual(alike(one, two), same, (one, two))

    def test_differ(self):
        self.assertEqual(differ("Water: 3\nNoise: 4", "So:\n**Water: 3**\n**Noise: 4**", ["Water", "Noise"]), [])
        self.assertEqual(differ("Water: 3", "Water: 3\nNoise: 4", ["Water", "Noise"]), ["Noise: - / 4"])
        self.assertEqual(differ("There are 7 complaints.", "7", []), [])
        self.assertEqual(differ("There are 7 complaints.", "8", []), [""])
        self.assertIsNone(differ("a, b", "b, a", []))
        self.assertIsNone(differ("paid 160, open 200", "paid 200, open 160", []))
        self.assertIsNone(differ("The dearest is Lidl with 12.", "The dearest is Aldi with 12.", []))
        self.assertIsNone(differ("First: Ana, Bo, Cy", "First: Cy, Bo, Ana", ["First"]))
        people = "Late: Anna Berg, Bruno Costa, Carla Diaz, David Evans, Elena Fischer, Frank Gold"
        self.assertEqual(len(differ(people + ", Greta Hahn", people, ["Late"])), 1)


if __name__ == "__main__":
    unittest.main()
