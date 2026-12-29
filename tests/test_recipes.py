"""The recipes, with a scripted model that is right, careless or broken in known ways."""

import json
import re
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import split  # noqa: E402
from tests.pace import SLOW  # noqa: E402
from manyhands.client import Cancel, EngineError, Reply, Stopped  # noqa: E402
from manyhands.engine import Speed  # noqa: E402
from manyhands.recipes import Task, choose, run  # noqa: E402
from manyhands.recipes.base import in_full, in_lines, shown, strangers  # noqa: E402
from manyhands.recipes.calculate import _EXAMPLES, agrees, final_part, same_end  # noqa: E402
from manyhands.recipes.each import layout  # noqa: E402
from manyhands.recipes.read import with_context  # noqa: E402
from manyhands.recipes.rewrite import compare  # noqa: E402
from manyhands.recipes.table import column_numbers, earlier, table_of  # noqa: E402
from manyhands.steps import first_slip  # noqa: E402
from manyhands.work import AskFirst, OutOfTime, spoken  # noqa: E402
from tests.scripted import fields, job, which, words  # noqa: E402

REVIEWS = ["Great phone, love it", "Battery died in a week", "Okay but good", "Arrived broken", "Best purchase, great", "It works, good", "Never again, bad", "Great value"]
LIST = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(REVIEWS))
SORT = f"Say for each review whether it is positive or negative.\n\n{LIST}\n\nAnswer like this: 1: positive. At the end write: Negative: and how many are negative."
WEAK = Speed(30.0, 4.5)               # a very old computer


def helper(prompt, alone=True):
    """The letter that says "each item can be done without the others", or the other one."""
    letter = re.search(r"\n([AB]): go through the items", prompt).group(1)
    return letter if alone else "AB".replace(letter, "")


def mood(text):
    return "positive" if re.search("great|good|love", text, re.I) else "negative"


def sorter(prompt, schema, temperature, seed):
    """An honest little model for the review list."""
    if words(schema) == ["A", "B"]:
        return helper(prompt)
    if "columns" in fields(schema):
        return {"line_for_every_item": True, "whole_list": "counts", "columns": [{"name": "Mood", "kind": "choice", "words": ["positive", "negative"]}]}
    if words(schema) == ["positive", "negative"]:
        return mood(re.match(r"Item (\d+):\n(.*)\n\nAnswer with one", prompt, re.S).group(2))
    if "Two of the results" in prompt:
        return "\n".join(f"{n}: {v}" for n, v in re.findall(r"Item (\S+): mood = (\w+)", prompt))
    if "code counted this" in prompt:
        return "Negative: " + re.search(r"mood = negative: (\d+)", prompt).group(1)
    raise AssertionError("unexpected request: " + prompt[-300:])


@mock.patch.object(choose, "EACH_FROM", 6)
class Each(unittest.TestCase):
    right = "\n".join(f"{i + 1}: {mood(r)}" for i, r in enumerate(REVIEWS)) + "\n\nNegative: 3"

    def test_labels_and_count(self):
        for lanes in (1, 3):
            work, client = job(sorter, lanes)
            answer = run(work, Task(SORT))
            self.assertEqual((answer.recipe, answer.text), ("each", self.right))
            self.assertEqual(answer.label.kind, "partly")
            self.assertIn("All 8 items", answer.label.text)
            self.assertIn("come from code", answer.label.text)
            self.assertEqual(len(client.asked), 2 + 1 + 2 * 8 + 1 + 1)
            self.assertIn("Say for each review", client.asked[0])

    def test_bad_words_are_repaired_or_named(self):
        """The second item is wrong once, the fourth always."""
        seen = {}

        def careless(prompt, schema, temperature, seed):
            if words(schema) == ["positive", "negative"]:
                name = re.match(r"Item (\d+)", prompt.messages[1]["content"]).group(1)
                seen[name] = seen.get(name, 0) + 1
                if name == "4" or name == "2" and seen[name] == 1:
                    return "sad"
                return mood(prompt.messages[1]["content"].split("\n")[1])
            return sorter(prompt, schema, temperature, seed)
        work, _ = job(careless)
        answer = run(work, Task(SORT))
        lines = answer.text.split("\n")
        self.assertEqual((lines[1], lines[3], answer.label.kind), ("2: negative", "4: none", "open"))
        self.assertIn("1 of them yourself: 4.", answer.label.text)
        self.assertEqual(answer.details[0]["trouble"].keys(), {"4"})

    def test_items_that_belong_together_are_not_split(self):
        for unsure in (False, True):                         # "B, B" as well as "A, A": both answers must fit
            work, client = job(lambda prompt, schema, *_: ("A" if unsure else helper(prompt, False)) if words(schema) == ["A", "B"] else "The best one is number 5.")
            answer = run(work, Task("Which review is the friendliest?\n\n" + LIST))
            self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("direct", "The best one is number 5.", "none"))
            self.assertLessEqual(len(client.asked), 3)

    def test_amounts_must_stand_in_the_item(self):
        """A model that invents a total is told so, and a translation is not mistaken for a bad copy."""
        notes = "\n\n".join(f"Receipt {i}\nshop {'ABCDEFGH'[i]}\n{i * 7},50 lei in total" for i in range(1, 8))

        def model(prompt, schema, temperature, seed):
            if words(schema) == ["A", "B"]:
                return helper(prompt)
            if "columns" in fields(schema):
                return {"line_for_every_item": False, "whole_list": "counts", "columns": [
                    {"name": "total", "kind": "amount", "words": []}, {"name": "shop in French", "kind": "copied text", "words": []}]}
            if fields(schema) == ["total", "shop_in_french"]:
                if "does not stand in the item" in prompt:
                    return {"total": "14,50 lei", "shop_in_french": "magasin"}
                text = prompt.split("\n", 1)[1]
                return {"total": "999 lei" if "Receipt 2" in text else re.search(r"(.*) in total", text).group(1), "shop_in_french": "magasin " + text.split("\n")[1][-1]}
            if "code counted this" in prompt:
                return "The sum is " + re.search(r"Sum of total: (\S+)", prompt).group(1) + " lei."
            raise AssertionError(prompt[-200:])
        work, _ = job(model)
        answer = run(work, Task("What is the sum of these receipts?\n\n" + notes))
        self.assertEqual((answer.recipe, answer.text), ("each", "The sum is 199,50 lei."))
        self.assertEqual(answer.label.kind, "partly")
        self.assertEqual([r["total"] for r in answer.details[0]["rows"]], [7.5, 14.5, 21.5, 28.5, 35.5, 42.5, 49.5])

    def test_a_table_that_has_to_be_judged(self):
        """Code reads the amounts, the model only says what kind each row is."""
        message = "How much did I spend on food?\n12.03;Lidl;234,50\n13.03;OMV petrol;300,00\n14.03;Mega;45,00\n15.03;Digi;44,90\n16.03;Kaufland;1.100,00\n17.03;TOTAL;1.724,40"

        def model(prompt, schema, temperature, seed):
            if "rows is a list of" in prompt:
                return "NO"
            if words(schema) == ["A", "B"]:
                return helper(prompt)
            if "columns" in fields(schema):
                self.assertIn("Every item already has", prompt)
                return {"line_for_every_item": False, "whole_list": "counts", "columns": [{"name": "kind", "kind": "choice", "words": ["food", "other"]}]}
            if words(schema) == ["food", "other"]:
                return "food" if re.search("Lidl|Mega|Kaufland", prompt) else "other"
            return "Food: " + re.search(r"for kind = food: (\S+)", prompt).group(1) + " lei"
        with mock.patch.object(choose, "EACH_FROM", 5):
            work, client = job(model)
            answer = run(work, Task(message))
        self.assertEqual((answer.recipe, answer.text), ("each", "Food: 1.379,50 lei"))
        self.assertIn("own total (1.724,40) was left out", answer.label.text)
        self.assertEqual(sum("TOTAL" in p for p in client.asked if p.startswith("Item")), 0)

    def test_a_wrong_wording_is_replaced(self):
        work, _ = job(lambda prompt, *rest: "Negative: 25" if "code counted this" in prompt else sorter(prompt, *rest))
        self.assertIn("\nnegative: 3 (2, 4, 7)", run(work, Task(SORT)).text)

    def test_something_the_overview_does_not_say(self):
        def model(prompt, schema, temperature, seed):
            if "code counted this" in prompt:
                return "NO"
            if "rows is a list of" in prompt:
                return "answer = {'Share': 100 * sum(r['mood'] == 'negative' for r in rows) / len(rows)}"
            if "These results are correct" in prompt:
                return "37.5% are negative."
            return sorter(prompt, schema, temperature, seed)
        work, _ = job(model)
        self.assertTrue(run(work, Task(SORT)).text.endswith("\n\n37.5% are negative."))

    def test_a_broken_plan_falls_back_to_one_pass(self):
        work, client = job(lambda prompt, schema, temperature, seed: helper(prompt) if words(schema) else "nonsense" if schema else "one pass")
        answer = run(work, Task(SORT))
        self.assertEqual((answer.recipe, answer.text), ("direct", "one pass"))
        self.assertIn("did not work", answer.label.text)

    def test_stop_and_finish(self):
        for finish in (False, True):
            cancel, count = Cancel(), []

            def model(prompt, *rest):
                count.append(1)
                if len(count) == 8:                          # two letters, the plan, two items with two letters each: now the third item
                    work.finish() if finish else cancel.stop()
                return sorter(prompt, *rest)
            work, _ = job(model, cancel=cancel)
            if not finish:
                with self.assertRaises(Stopped):
                    run(work, Task(SORT))
                self.assertEqual(len(count), 8)
                continue
            answer = run(work, Task(SORT))
            self.assertIn("| 2 | Battery died in a week | negative |", answer.text)
            self.assertEqual((answer.label.kind, len(answer.details[0]["rows"]), len(count)), ("open", 2, 8), "the third one was being written")
            self.assertIn("Only 2 of 8 items", answer.label.text)

    def test_long_work_needs_a_yes(self):
        many = "Say for each review whether it is positive or negative.\n\n" + "\n".join(f"{i + 1}. {REVIEWS[i % 8]}" for i in range(80))
        work, client = job(sorter, speed=WEAK, allowed=False)
        with self.assertRaises(AskFirst) as caught:
            run(work, Task(many))
        self.assertEqual(len(client.asked), 2, "before the person has said yes only the short question whether this recipe fits is spent")
        self.assertTrue(all("How is this best done?" in p for p in client.asked))
        self.assertGreater(caught.exception.seconds, 200)
        offer = caught.exception.offers[0].to_dict()
        self.assertEqual(offer["send"], {"first": 5, "allowed": True})
        self.assertIn("Only the first 5 (about ", offer["words"])
        work, client = job(sorter, speed=WEAK, allowed=True)
        answer = run(work, Task(many, first=5))
        self.assertEqual(len([p for p in client.asked if p.startswith("Item")]), 10)
        self.assertIn("The first 5 of 80 items", answer.label.text)

    def test_nobody_is_asked_for_time_that_would_be_wasted(self):
        many = "Which one of these is the best? Rank them.\n\n" + "\n".join(f"{i + 1}. {REVIEWS[i % 8]}" for i in range(80))
        work, client = job(lambda p, s, t, seed: helper(p, alone=False) if words(s) == ["A", "B"] else "The first one.", speed=WEAK, allowed=False)
        self.assertEqual(run(work, Task(many)).recipe, "direct")

    def test_long_text_is_not_taken_apart_for_one_fact(self):
        """Every long text with many paragraphs looks like a list. What is wanted decides, before anything else is asked."""
        text = "\n\n".join(f"MEETING {n}\n{REVIEWS[n % 8]}. " + "We talked about the garden and the shed. " * 5 for n in range(1, 60)) + "\n\nThe fence was built by Pit Holm."
        for goal, recipe in (("find", "read"), ("every", "each")):
            def model(prompt, schema, temperature, seed):
                if words(schema)[:1] == ["find"]:
                    return goal
                if words(schema) == ["A", "B"]:
                    self.assertEqual(goal, "every", "for one fact nobody asks whether the paragraphs can be done alone")
                    return helper(prompt)
                if "sentences" in fields(schema):
                    return {"sentences": ["The fence was built by Pit Holm."] if "Pit Holm" in prompt else []}
                if "columns" in fields(schema):
                    return {"line_for_every_item": False, "whole_list": "counts", "columns": [{"name": "Good", "kind": "yes/no", "words": []}]}
                return "yes" if schema else "Pit Holm"
            work, _ = job(model, reads_well=2000, context=16000)
            answer = run(work, Task("Who built the fence?" if goal == "find" else "In how many meetings was something good said?", [("minutes.txt", text)]))
            self.assertEqual(answer.recipe, recipe)

    def test_a_model_that_cannot_fill_in_forms(self):
        """Whatever the choices bring, there is always one plain pass left."""
        long = "\n\n".join(f"MEETING {n}\n{REVIEWS[n % 8]}. " + "We talked about the garden and the shed. " * 5 for n in range(1, 40))
        for message, files in ((SORT, []), ("Who built the fence?", [("minutes.txt", long)]), ("Translate this into French.\n\n" + long, []), ("1. Capital of France?\n2. How much is 3 + 4?", []),
                               ("How much is 12 times 14 plus 3?", []), ("Total?\n\nshop;price\nA;1\nB;2\nC;3\nD;4\nE;5\nF;6", [])):
            work, _ = job(lambda *_: "well, let me see", reads_well=2000, context=16000)
            answer = run(work, Task(message, files))
            self.assertTrue(answer.text.strip() or answer.label.kind == "open", message[:40])

    def test_text_that_only_looks_like_a_list(self):
        for message in ("Scrie-i un raspuns politicos: da, semnam marti.\n\nBuna,\nAi primit oferta?\nCand putem semna?\nMai e valabil pretul de 12.500 lei?\nCine face transportul?\nMultumesc,\nAndrei",
                        "Which day is best?\n- Monday\n- Tuesday\n- Wednesday\n- Thursday\n- Friday\n(all in May)\n- Saturday\n- Sunday"):
            asked = []
            work, _ = job(lambda prompt, schema, *_: asked.append(schema) or ("no" if schema else "fine"))
            self.assertEqual(run(work, Task(message)).recipe, "direct", message)
            self.assertLessEqual(len(asked), 2)


class Tables(unittest.TestCase):
    def test_a_decimal_comma_parts_no_cells(self):
        from manyhands.recipes.table import table_of
        rows = ["Lidl, 234,50 lei", "Mega, 12,30 lei", "benzin\u0103, 300,00 lei", "chirie, 1.850,00 lei", "farmacie, 45,20 lei"]
        for text in ("\n".join(rows), "\n".join("- " + r for r in rows), "\n".join(f"{n}. {r}" for n, r in enumerate(rows, 1)),
                     "\n".join(f"{n}.03.2024, {r}" for n, r in enumerate(rows, 12))):
            table = table_of(split.listing("C\u00e2t am cheltuit?\n\n" + text))
            self.assertEqual([r["amount"] for r in table.rows], [234.5, 12.3, 300, 1850, 45.2], text)
        plain = table_of(split.listing("Total?\n\nshop,apples,pears\nLidl,234,50\nMega,12,30\nOMV,300,0\nLidl,99,10"))
        self.assertEqual(plain.rows[0], {"shop": "Lidl", "apples": 234, "pears": 50})

    def test_the_number_in_front_of_a_row_is_no_cell(self):
        from manyhands.recipes.table import table_of
        table = table_of(split.listing("Total per shop?\n1. Lidl; 234,50; food\n2. Mega; 12,30; food\n3. OMV; 300; petrol\n4. Lidl; 99,10; soap\n5. Mega; 45,20; food"))
        self.assertEqual(table.rows[0], {"text": "Lidl", "amount": 234.5, "text_3": "food"})

    def test_words_beside_a_number_are_not_lost(self):
        from manyhands.recipes.table import column_numbers
        for words in (["Room 12", "Room 3"], ["Lidl 50 lei", "Mega 20 lei"], ["50 lei cash", "20 lei card"], ["0042", "0043"], ["A12", "A13"], ["3 March", "4 March"]):
            self.assertIsNone(column_numbers(words), words)
        for words, numbers in ((["12 h", "3 h"], [12, 3]), (["CHF 12", "CHF 3"], [12, 3]), (["(12)", "(3)"], [12, 3]), (["170 de lei", "20 lei"], [170, 20]), (["12.5%", "3%"], [12.5, 3])):
            self.assertEqual(column_numbers(words).values, numbers, words)

    def test_a_big_table_is_read_quickly(self):
        import time
        from manyhands.recipes.table import table_of
        text = "date;shop;total\n" + "\n".join(f"2026-{n % 12 + 1:02d}-{n % 28 + 1:02d};shop {n % 40};{n % 900},{n % 90 + 10}" for n in range(20000))
        begin = time.monotonic()
        table = table_of(split.listing("Total?", [("a.csv", text)]))
        self.assertEqual((len(table.rows), table.rows[5]["total"]), (20000, 5.15))
        self.assertLess(time.monotonic() - begin, 5 * SLOW)         # about 0.3 seconds here

    def test_times_can_be_compared(self):
        from manyhands.recipes.table import clock
        self.assertEqual(clock(["8:51", None, "10:05"]), ["08:51", None, "10:05"])
        for other in (["8.50", "9.10"], ["8:51", "late"], ["12:75", "1:00"], ["8:51"], []):
            self.assertIsNone(clock(other), other)

    """The model writes a program; code reads the numbers. Every case here once gave a wrong sum."""

    def solve(self, message, program, wording=None):
        def model(prompt, schema, temperature, seed):
            if "rows is a list of" in prompt:
                return f"```python\n{program}\n```"
            if "Two of the results" in prompt:
                return "\n".join(f"{n}: {v}" for n, v in re.findall(r"Item (\S+): result = (\S+)", prompt))
            if "These results are correct" in prompt:
                return wording or re.search(r"- [^:\n]+: (.*)", prompt).group(1)
            raise AssertionError(prompt[-300:])
        work, client = job(model)
        answer = run(work, Task(message))
        self.assertEqual(answer.recipe, "table", message)
        return answer, client

    def test_total_row(self):
        answer, client = self.solve("Data;Magazin;Suma\n12.03;Lidl;234,50\n13.03;OMV;300,00\n14.03;Chirie;1.850,00\n15.03;Mega;45,00\n16.03;Digi;44,90\nTOTAL;;2.474,40\nCat am cheltuit in total?",
                                    "answer = {'Total': sum(r['suma'] for r in rows)}")
        self.assertEqual((answer.text, answer.label.kind, len(client.asked)), ("2.474,40", "partly", 2))
        self.assertIn("own total (2.474,40) was left out of the calculation; it agrees", answer.label.text)
        self.assertIn("2.474,40 is the sum of suma", answer.label.text)
        self.assertNotIn('"TOTAL"', client.asked[0])

    def test_thousands(self):
        answer, _ = self.solve("Luna;Chirie\nianuarie;1.850\nfebruarie;1.850\nmartie;2.100\naprilie;2.100\nmai;2.350\niunie;2.350\n\nCat am platit in total?", "answer = sum(r['chirie'] for r in rows)")
        self.assertEqual(answer.text, "12.600")
        self.assertIn("1.850 was read as 1850.", answer.label.text)

    def test_lines_with_the_order_above_and_a_total_below(self):
        answer, _ = self.solve("Cat am cheltuit in total?\n12.03 Lidl 234,50\n13.03 benzina 300\n14.03 chirie 1.850\n15.03 Mega 89,90\n16.03 farmacie 45\nTOTAL 2.519,40", "answer = sum(r['amount'] for r in rows)")
        self.assertEqual(answer.text, "2.519,40")

    def test_a_value_for_every_row(self):
        recipe = "Reteta e pentru 4 persoane, fa-o pentru 6:\n500 g faina\n250 ml lapte\n4 oua\n2 lingurite sare\n30 g zahar\n10 g drojdie"
        answer, client = self.solve(recipe, "answer = [r['amount'] * 6 / 4 for r in rows]")
        self.assertEqual([r["result"] for r in answer.details[1]["rows"]], [750, 375, 6, 3, 45, 15])
        self.assertEqual(answer.text.split("\n")[0], "1: 750")
        self.assertIn("never add up different units", client.asked[0])

    def test_days_are_not_amounts(self):
        answer, client = self.solve("Data;Suma\n12.10;45\n31.10;50\n31.10;30\n02.11;60\n05.11;40\n06.11;15\n\nCat am cheltuit pe 31.10?", "answer = sum(r['suma'] for r in rows if r['data'] == '31.10')")
        self.assertEqual(answer.text, "80")

    def test_two_currencies(self):
        answer, client = self.solve("Magazin;Suma\nLidl;45 lei\nBooking;20 euro\nMega;60 lei\nAirbnb;30 euro\nOMV;40 lei\nDigi;15 lei\n\nCat am cheltuit in total?",
                                    "d = {}\nfor r in rows:\n    d[r['suma_unit']] = d.get(r['suma_unit'], 0) + r['suma']\nanswer = d", "160 lei si 50 euro")
        self.assertEqual(answer.text, "160 lei si 50 euro")
        self.assertIn("160 is the sum of suma in lei, 50 is the sum of suma in euro", answer.label.text)

    def test_a_long_file_costs_the_same(self):
        rows = "\n".join(f"2026-01-{i % 28 + 1:02d};shop {i % 7};{i},50" for i in range(1, 900))
        work, client = job(lambda prompt, *_: "answer = sum(r['total'] for r in rows)" if "rows is a list of" in prompt else "404.999,50")
        answer = run(work, Task("What is the total?", [("all.csv", "date;shop;total\n" + rows)]))
        self.assertEqual((answer.recipe, answer.text, len(client.asked)), ("table", "404.999,50", 2))
        self.assertLess(len(client.asked[0]), 3000)

    def test_a_number_in_a_sentence_is_no_amount(self):
        for lines, is_table in ((["The food was great on day {}", "Service on day {} was very slow"], False), (["Bread {}", "Two bottles of milk {}"], True), (["Rent for the whole flat in May: {}"], True),
                                (["12.03 Lidl {} lei"], True), (["We went to Lidl again and paid {} lei for everything there"], True), (["{} Bread"], True), (["Room {} was cold"], False)):
            text = "What does this say?\n" + "\n".join(lines[i % len(lines)].format(i + 1) for i in range(8))
            found = split.listing(text)
            self.assertIsNotNone(found, lines)
            self.assertEqual(table_of(found) is not None, is_table, lines)

    def test_columns(self):
        self.assertEqual(column_numbers(["12,50", "8", "1.100,00"]).values, [12.5, 8, 1100])
        several = column_numbers(["12 lei", "\u20ac7", "3 kg"])
        self.assertEqual((several.values, several.units), ([12, 7, 3], ["lei", "euro", "kg"]))
        self.assertEqual(column_numbers(["5", "", "7", "-", "9", "8"]).values, [5, None, 7, None, 9, 8])
        for cells in (["0042", "0043"], ["2026-01-02", "2026-01-03"], ["12", "none"], ["room 12 was cold", "7"], ["A12", "A13"], ["2-3", "4-5"]):
            self.assertIsNone(column_numbers(cells), cells)


class Forms(unittest.TestCase):
    """Learning how the person wants the list to look."""

    def check(self, sample, expected):
        items = [{"mood": m, "#name": str(i + 1), "#text": t} for i, (m, t) in enumerate([("good", "cat"), ("bad", "dog"), ("good", "1 bird")])]
        form = layout(sample, items[0], items[1])
        self.assertIsNotNone(form, sample)
        before, render, between, after = form
        self.assertEqual(before + between.join(render(i) for i in items) + after, expected)

    def test_shapes(self):
        self.check("1: good\n2: bad", "1: good\n2: bad\n3: good")
        self.check("1. cat - GOOD\n2. dog - BAD", "1. cat - good\n2. dog - bad\n3. 1 bird - good")
        self.check("good\nbad", "good\nbad\ngood")
        self.check('[{"id": 1, "mood": "good"},\n {"id": 2, "mood": "bad"}]', '[{"id": 1, "mood": "good"},\n {"id": 2, "mood": "bad"},\n {"id": 3, "mood": "good"}]')
        self.check("| nr | mood |\n|---|---|\n| 1 | good |\n| 2 | bad |", "| nr | mood |\n|---|---|\n| 1 | good |\n| 2 | bad |\n| 3 | good |")
        self.check("1 good, 2 bad", "1 good, 2 bad, 3 good")
        self.check("The moods (good or bad):\ncat: good\ndog: bad\nDone.", "The moods (good or bad):\ncat: good\ndog: bad\n1 bird: good\nDone.")

    def test_no_shape(self):
        one, two = {"mood": "good", "#name": "1", "#text": "cat"}, {"mood": "bad", "#name": "2", "#text": "dog"}
        for sample in ("1: good\nSecond item is bad", "All fine", "", "1: good"):
            self.assertIsNone(layout(sample, one, two), sample)


class Calculate(unittest.TestCase):
    def solve(self, texts, programs, mode="auto", message="3 pens cost 4 lei each. What do I pay with 10% off?", **more):
        """The scripted model gives these texts and programs in turn."""
        texts, programs = list(texts), list(programs)

        def model(prompt, schema, temperature, seed):
            if words(schema) == ["yes", "no"]:
                return "yes"
            if "step by step, in at most" in prompt:
                return texts.pop(0)
            if "These results are correct" in prompt:
                return "It costs " + re.search(r"- Result: (\S+)", prompt).group(1)
            return programs.pop(0)
        work, client = job(model, **more)
        return run(work, Task(message), mode), client

    def test_the_examples_are_right(self):
        for (message, steps), value in zip(_EXAMPLES, ({"Home at": "22:30", "Minutes away": 22.5 * 60 - 19 * 60 - 20}, 3 * 12 + 7 * 7.5, (460 * 0.85 + 29) / 2)):
            self.assertIsNone(first_slip(steps))
            self.assertTrue(agrees(final_part(steps)[1], value, message), message)

    def think(self, thought, steps, program, message, form=""):
        """A model that can think at length: what it says after that, in short steps, and as a program."""
        def model(prompt, schema, temperature, seed):
            if words(schema) == ["yes", "no"]:
                return "yes"
            if "step by step, in at most" in prompt:
                return steps
            if "exactly in the form my message asks for" in prompt:
                return form
            return program if "Python program" in prompt else thought
        work, client = job(model, speed=Speed(1000, 60))
        work.model = replace(work.model, can_think=True)
        return run(work, Task(message)), client

    def test_thinking_gives_the_answer_and_the_program_checks_it(self):
        message = "Petrol costs 40 and the toll 12. We are 4 people.\n\nPer person: <amount>"
        answer, client = self.think("Per person: 13", "-", "answer = (40 + 12) / 4", message)
        self.assertEqual((answer.text, answer.label.kind, len(client.asked)), ("Per person: 13", "agreed", 4))
        answer, _ = self.think("Each one pays 13.\n\n40 + 12 = 52, and 52 / 4 = 13.", "-", "answer = (40 + 12) / 4", message, form="Per person: 13")
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "agreed"))
        answer, _ = self.think("Each one pays 13.", "-", "answer = (40 + 12) / 4", message, form="Per person: 17")      # a new number is not taken over
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "agreed"))
        answer, _ = self.think("Per person: 13", "52 / 4 = 13\n---\nPer person: 13", "answer = 40 / 4", message)
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "partly"))
        answer, _ = self.think("Per person: 13", "40 / 4 = 10\n---\nPer person: 10", "answer = 40 / 4", message)           # two quick ways do not outvote it
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "open"))

    def test_the_empty_form_is_no_reply(self):
        message = "Petrol costs 40 and the toll 12. We are 4 people.\n\nPer person: <amount>"
        answer, _ = self.solve(["Add both, then divide by 4.\n---\nPer person: <amount>", "52 / 4 = 13\n---\nPer person: 13"], ["answer = (40 + 12) / 4"], message=message)
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "partly"))

    def test_the_lines_of_the_message_are_kept(self):
        message = "The rent was 600 and rises by 5%. What is it now, and how much more is that?\n\nRent now: <amount>\nMore: <amount>"
        answer, _ = self.solve(["600 x 1.05 = 630\n---\nRent now: 630 More: 30"], ['answer = {"Rent now": 600 * 1.05, "More": 600 * 0.05}'], message=message)
        self.assertEqual((answer.text, answer.label.kind), ("Rent now: 630\nMore: 30", "partly"))
        answer, _ = self.solve(["---\nPer person: 20", "---\nEach one pays 13."], ["answer = (40 + 12) / 4"], message="Petrol costs 40 and the toll 12. We are 4 people.\n\nPer person: <amount>")
        self.assertEqual((answer.text, answer.label.kind), ("Per person: 13", "partly"))

    def test_closing_lines(self):
        request = "Please end with:\nBoxes: <number>\nCost: <amount>"
        self.assertEqual(in_lines("Boxes: 6, Cost: 97.20", request), "Boxes: 6\nCost: 97.20")
        self.assertEqual(in_lines("Boxes: 6. **Cost:** 97.20", request), "Boxes: 6\n**Cost:** 97.20")
        for same in ("Boxes: 6\nCost: 97.20", "The cost is 97.20", "- Boxes: 6"):
            self.assertEqual(in_lines(same, request), same)
        self.assertEqual(in_lines("one Cost: two", "What is the cost?"), "one Cost: two")

    def test_times_are_compared_line_by_line(self):
        value = {"Home at": "22:30", "Minutes away": 190}
        for reply, right in (("Home at: 22:30\nMinutes away: 190", True), ("Home at: 22:35\nMinutes away: 190", False), ("Home at: 22:30\nMinutes away: 180", False),
                             ("Home at: 10:30 pm\nMinutes away: 190", None), ("At 22:30, after 190 minutes", None)):
            self.assertIs(agrees(reply, value, ""), right, reply)

    def test_agree(self):
        answer, client = self.solve(["3 x 4 = 12\n12 - 1.2 = 10.8\n---\nYou pay 10.80 lei."], ["pens = 3\nprice = 4\nanswer = pens * price * 0.9"])
        self.assertEqual((answer.text, answer.label.kind, answer.recipe), ("You pay 10.80 lei.", "partly", "calculate"))
        self.assertEqual(len(client.asked), 4)
        self.assertEqual(answer.details[0]["text"], "3 x 4 = 12\n12 - 1.2 = 10.8")
        self.assertIn("The program did not use 10%.", answer.label.text)

    def test_third_opinion(self):
        answer, _ = self.solve(["---\nYou pay 11 lei.", "---\nYou pay 10,8 lei."], ["answer = 3 * 4 * 0.9"])
        self.assertEqual((answer.text, answer.label.kind), ("You pay 10,8 lei.", "partly"))
        self.assertIn("Two of three", answer.label.text)
        answer, _ = self.solve(["---\nYou pay 11 lei.", "---\n11 lei"], ["answer = 3 * 4 * 0.9"])
        self.assertEqual((answer.text, answer.label.kind), ("You pay 11 lei.", "partly"))

    def test_never_settled(self):
        answer, _ = self.solve(["---\n11 lei", "---\n12.5 lei"], ["answer = 3 * 4 * 0.9"])
        self.assertEqual((answer.text, answer.label.kind), ("11 lei", "open"))
        self.assertIn("10.80 / 11 lei / 12.5 lei", answer.label.text)

    def test_on_a_slow_computer_the_person_decides(self):
        answer, client = self.solve(["---\n11 lei"], ["answer = 3 * 4 * 0.9"], speed=WEAK)
        self.assertEqual((answer.label.kind, len(client.asked)), ("open", 4))
        self.assertEqual(answer.offers[0].send, {"mode": "careful", "allowed": True})

    def test_broken_programs(self):
        answer, client = self.solve(["---\n10.8"], ["answer = price", "price = 12\nanswer = price * 0.9"])
        self.assertEqual((answer.text, answer.label.kind), ("10.8", "partly"))
        self.assertIn("'price' is not defined", client.asked[-1])
        answer, _ = self.solve(["---\n10.8", "---\n10.8"], ["open('x')"] * 4)
        self.assertEqual((answer.text, answer.label.kind), ("10.8", "partly"))
        answer, _ = self.solve(["again " * 900, "---\n10.8"], ["answer = 10.8"])
        self.assertEqual((answer.text, answer.label.kind), ("10.8", "partly"))

    def test_yes_and_no_are_not_compared(self):
        answer, _ = self.solve(["165 lei\n---\nDa, iti ajung."], ["answer = 3 * 55 <= 200"], message="Am 200 lei. Imi ajung pentru 3 bilete de 55 lei?")
        self.assertEqual((answer.text, answer.label.kind), ("Da, iti ajung.", "partly"))

    def test_numbers_without_arithmetic(self):
        work, _ = job(lambda prompt, schema, temperature, seed: "no" if schema else "History.")
        self.assertEqual(run(work, Task("What happened to the 12 of them, and to the 7 others?")).recipe, "direct")

    def test_the_program_gets_numbers_as_python_writes_them(self):
        _, client = self.solve(["---\n1.037,92 lei"], ["answer = 1037.92"], message="Iau 50.000 lei cu 9% pe 60 de luni. Ce rata am?")
        self.assertIn("50.000 is 50000", client.asked[-1])

    def test_reading_the_end(self):
        self.assertEqual(final_part("a\nb\n---\nThe end: 5"), ("a\nb", "The end: 5"))
        self.assertEqual(final_part("a = 3\n\nSo it is 5 lei."), ("a = 3", "So it is 5 lei."))
        self.assertEqual(final_part("only 7"), ("", "only 7"))
        self.assertEqual(final_part("a\n---\nb 4\n---"), ("a", "b 4"))

    def test_the_same_result_in_other_words(self):
        """Right results that were once called unsettled, and wrong ones that were called right."""
        for message, reply, value, wanted in (
                ("Iau 50.000 lei cu 9% pe 60 de luni. Ce rata am?", "Vei plati 1.037,92 lei pe luna, timp de 60 de luni.", 1037.9176, True),
                ("Pretul a scazut de la 250 la 220 lei. Cat la suta e reducerea?", "Reducerea este de 12%.", 0.12, True),
                ("Plec la 8:15 si ajung la 10:45. Cat fac pe drum?", "Drumul dureaza 2 ore si 30 de minute.", 150, True),
                ("Ana are 12 mere si da 7. Cate raman?", "Raman 5 mere din cele 12.", 5, True),
                ("Am 200 lei. Imi ajung pentru 3 bilete de 55 lei?", "Da, iti ajung.", True, None),
                ("Cati lei are fiecare?", "Ana are 30 de lei, Dan are 12 lei.", {"Ana": 12, "Dan": 30}, False),
                ("Cati lei are fiecare?", "Dan are 30 de lei, Ana are 12 lei.", {"Ana": 12, "Dan": 30}, True),
                ("Two results?", "First 30, then 12", [12, 30], False), ("How much?", "It is 12 or 13", 14, False),
                ("Cat e media dintre 5 si 6?", "Media este 5,5.", 5.4, False), ("Cate zile, 7 sau 9?", "7 zile", 7, True), ("Which city?", "It is Paris", "paris", None),
                ("The discount and what I pay?", "You pay 187.50. The discount is 1062.50.", {"discount": 187.5, "to pay": 1062.5}, None), ("The discount and what I pay?", "The discount is 187.50, you pay 1062.50.", {"discount": 187.5, "to pay": 1062.5}, True),
                ("The discount and what I pay?", "187.50 and 1062.50", {"discount": 187.5, "to pay": 1062.5}, None), ("How much has each?", "Ana has 12, Dan has 30, together they have 50.", {"Ana": 12, "Dan": 30}, None),
                ("Which city?", "Paris", "paris", True), ("Which city?", "Rome", "paris", False), ("Which city?", "Not Paris, but Rome", "paris", None),
                ("Do I have 40 left?", "Yes, 40 are left.", 40, True), ("60 and 40, which is more?", "60 is more than 40.", 60, None), ("Two trains, 80 and 60 km/h?", "They meet after 2 hours, and it takes 3 hours to clean them.", 2, None),
                ("How much is it?", "You pay 40.00 at first and 65.30 in the end.", 65.3, None), ("How long is it?", "It takes 150 minutes, that is 2 h 30.", 150, True)):
            self.assertEqual(agrees(reply, value, message), wanted, reply)
        self.assertTrue(same_end("11 lei", "You pay 11.00 lei", "3 pens"))
        self.assertFalse(same_end("11 lei", "12 lei", "3 pens"))
        self.assertFalse(same_end("nothing", "nothing", "3 pens"))


class Parts(unittest.TestCase):
    def test_every_question_is_answered(self):
        def model(prompt, schema, temperature, seed):
            if schema and "each one of them" in prompt:
                return json.dumps(re.search(r"^([ABC]): a short answer to each", prompt, re.M).group(1))
            number = re.search(r"Question (\d): [^\n]*\n\n" + "Say in one", prompt).group(1)
            self.assertEqual("I have 3 questions" in prompt, number == "1")
            return {"1": "France has one capital.\nAnswer: Paris", "2": "12 x 12 = 144\n**Answer:** 144", "3": "3: hot"}[number]
        work, client = job(model)
        answer = run(work, Task("Please answer:\n1. Capital of France?\n2. How much is 12 times 12?\n3. The opposite of cold?\nAnswer as 1) ..."), "careful")
        self.assertEqual((answer.recipe, answer.text), ("parts", "1) Paris\n2) 144\n3) hot"))
        self.assertEqual(len(client.asked), 5)

    def test_questions_are_answered_together_unless_the_person_wants_more(self):
        """One at a time was not better, neither in practice nor in the exam."""
        def model(prompt, schema, temperature, seed):
            self.assertNotIn("Question 1:", prompt)
            return json.dumps(re.search(r"^([ABC]): a short answer to each", prompt, re.M).group(1)) if schema else "1. Paris\n2. hot"
        work, _ = job(model)
        answer = run(work, Task("1. What is the capital of France?\n2. What is the opposite of cold?"))
        self.assertEqual((answer.recipe, answer.text), ("direct", "1. Paris\n2. hot"))

    def test_long_answers_are_written_in_one_pass(self):
        def model(prompt, schema, temperature, seed):
            if schema:
                return json.dumps((re.search(r"^([ABC]): a longer text", prompt, re.M) or re.search(r"^([AB]): no", prompt, re.M)).group(1))
            return "A long text."
        work, _ = job(model)
        self.assertEqual(run(work, Task("1. Explain why the sky is blue?\n2. Explain why the sea is salty?")).recipe, "direct")

    def test_questions_that_are_not_for_the_assistant(self):
        quiz = "Please don't answer these, only tell me how many are about animals.\n1. Which river flows through Vienna?\n2. What does a panda eat?\n3. How many legs does a spider have?"
        for unsure in (False, True):                         # says "something else", or always says A
            def model(prompt, schema, temperature, seed):
                if schema and "each one of them" in prompt:
                    return json.dumps("A" if unsure else re.search(r"^([ABC]): something else", prompt, re.M).group(1))
                if schema:
                    return json.dumps("no")
                self.assertNotIn("Say in one short sentence", prompt)
                return "Two of them."
            work, _ = job(model)
            answer = run(work, Task(quiz))
            self.assertEqual((answer.recipe, answer.text), ("direct", "Two of them."))


FILL = "The committee talked about the weather and the garden for a long time. Nothing was decided on this day, and everybody went home early. "
FACT = "The deposit is 900 euro and is paid back within 30 days after the keys are returned."


class Read(unittest.TestCase):
    def text(self, *facts, parts=30):
        """A long text with facts hidden at even distances."""
        blocks = [f"## Section {i + 1}\n\n" + FILL * 6 for i in range(parts)]
        for k, fact in enumerate(facts):
            blocks[(k + 1) * parts // (len(facts) + 1)] += fact
        return "\n\n".join(blocks)

    @staticmethod
    def model(goal, word, final, invent=False):
        def answer(prompt, schema, temperature, seed):
            if "find" in words(schema):
                return goal
            if fields(schema) == ["sentences"]:
                part = prompt.split("<part>")[1].split("</part>")[0]
                found = [s.strip() for s in re.split(r"(?<=[.])\s+", part) if word in s]
                most = schema["properties"]["sentences"]["maxItems"]       # the real engine cannot write more either
                return {"sentences": found[:most] + (["The deposit is 5000 euro."] if invent else [])}
            if "5 single words" in prompt:
                return "a, b, c, d, e"
            if "or NONE." in prompt:
                return "- The committee met.\n- They spent 77777 lei."
            return final(prompt)
        return answer

    def test_one_fact(self):
        work, client = job(self.model("find", "deposit", lambda p: "900 euro, back within 30 days." if FACT in p else "?"))
        answer = run(work, Task("How much is the deposit?", [("contract.txt", self.text(FACT))]))
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("read", "900 euro, back within 30 days.", "partly"))
        self.assertIn("1 passage that stands word for word", answer.label.text)
        self.assertLess(len(client.asked), 12, "only the best parts are read")
        self.assertEqual(answer.offers[0].send["mode"], "careful")
        self.assertIn("Section 16", answer.details[0]["quotes"][0]["where"])

    def test_invented_quotes_and_numbers(self):
        work, _ = job(self.model("find", "deposit", lambda p: "The deposit is 5000 euro.", invent=True))
        answer = run(work, Task("How much is the deposit?", [("contract.txt", self.text(FACT))]))
        self.assertEqual(answer.label.kind, "open")
        self.assertIn("5000", answer.label.text)
        self.assertGreater(answer.details[0]["dropped"], 0)
        self.assertNotIn("5000", json.dumps(answer.details[0]["quotes"]))

    def test_not_there(self):
        task = Task("How deep is the swimming pool?", [("contract.txt", self.text(FACT))])
        model = self.model("find", "swimming", lambda p: "The text says nothing about it." if "nothing about this was found" in p else "?")
        work, _ = job(model, speed=Speed(3000.0, 80.0))
        answer = run(work, task)
        self.assertEqual((answer.text, answer.label.kind), ("The text says nothing about it.", "partly"))
        self.assertRegex(answer.label.text, r"^All \d+ parts")
        work, client = job(model, speed=WEAK)
        answer = run(work, task)
        read, of = re.match(r"(\d+) of (\d+) parts", answer.label.text).groups()
        self.assertEqual((read, answer.label.kind), ("6", "open"), "a slow computer does not read everything unasked")
        self.assertGreater(int(of), 8)
        self.assertEqual(answer.offers[0].send, {"goal": "find", "mode": "careful", "allowed": True})

    def test_every_mention_is_counted_by_code(self):
        facts = [f"Payment number {i} is due on day {i + 10}." for i in range(5)] + ["Payment is late."] * 3
        work, _ = job(self.model("every", "Payment", lambda p: re.search(r"counted them: (\d+)", p).group(1)))
        self.assertEqual(run(work, Task("How many payments are due?", [("contract.txt", self.text(*facts))])).text, "8")
        many = "\n\n".join(f"Ziua {i}. Ana a platit factura. Dan a plecat. {FILL}" for i in range(120))
        work, _ = job(self.model("every", "Ana a platit", lambda p: "?"), reads_well=1500)
        answer = run(work, Task("Unde se spune ca Ana a platit?", [("jurnal.txt", many)]))
        self.assertIn("120 places were found", answer.label.text)
        self.assertEqual((answer.label.kind, len(answer.text.split("\n"))), ("quoted", 120))
        work, _ = job(self.model("every", "Ana a platit", lambda p: "?"), reads_well=1500)
        answer = run(work, Task("Unde se spune ca Ana a platit?", [("jurnal.txt", "Ana a platit. " * 700)]))
        self.assertIn("some may be missing", answer.label.text)
        self.assertEqual(answer.label.kind, "open")

    def test_summary(self):
        text = self.text(FACT, parts=40)
        work, client = job(self.model("summary", "x", lambda p: "They met." if "77777" not in p else "invented"), lanes=2)
        answer = run(work, Task("Summarise this.", [("notes.txt", text)]))
        self.assertEqual(answer.text, "They met.")
        self.assertIn("numbers that do not stand in the text", answer.label.text)
        self.assertLess(len(client.asked), 16, "large parts")
        work, client = job(self.model("summary", "x", lambda p: "Short."), speed=WEAK, allowed=False)
        with self.assertRaises(AskFirst) as caught:
            run(work, Task("Summarise this.", [("notes.txt", text)]))
        self.assertEqual((len(client.asked), caught.exception.offers[0].send), (1, {"goal": "skim", "allowed": True}))
        work, client = job(self.model("?", "x", lambda p: "Short."), speed=WEAK, allowed=True)
        self.assertIn("only headings", run(work, Task("Summarise this.", [("notes.txt", text)], goal="skim")).label.text.lower().replace("only the headings", "only headings"))

    def test_the_order_is_not_part_of_the_text(self):
        from manyhands.recipes.read import without
        text = "Zilele sunt lungi.\n\nNoptile sunt scurte."
        for message, own in ((f"Translate this.\n\n---\n{text}", "Translate this."), (f"{text}\n\n=====\nTranslate this.", "Translate this.")):
            at = message.index(own)
            self.assertEqual(without(message, [(at, at + len(own))]), text)

    def test_question_inside_a_long_message(self):
        work, _ = job(self.model("find", "deposit", lambda p: "900 euro" if FACT in p else "?"))
        answer = run(work, Task("Here is my contract. How much is the deposit?\n\n" + self.text(FACT)))
        self.assertEqual(answer.text, "900 euro")
        self.assertFalse(any("Here is my contract" in q["text"] for q in answer.details[0]["quotes"]))

    def test_finish_early(self):
        count = []
        model = self.model("every", "deposit", lambda p: "never asked")

        def slow(prompt, *rest):
            count.append(1)
            if len(count) == 9:
                work.finish()
            return model(prompt, *rest)
        work, _ = job(slow)
        answer = run(work, Task("Where is the deposit mentioned?", [("contract.txt", self.text(*[FACT] * 6))]))
        self.assertEqual((answer.label.kind, len(count)), ("open", 9))
        self.assertIn("The deposit is 900 euro", answer.text)

    def test_strange_numbers(self):
        self.assertEqual(strangers("1. It costs 1,200 lei\n2. on day 30", "1200 and 30"), [])
        self.assertEqual(strangers("It costs 1300 lei", "1200 lei"), ["1300"])
        self.assertEqual(strangers("On 15 March 2026, or 15/03/2026", "until 15.03.2026"), [])
        self.assertEqual(strangers("until 15.03.2026", "until 15 March 2026"), [])
        self.assertEqual(strangers("until 16.03.2026", "until 15.03.2026"), ["16.03.2026"])
        self.assertEqual(strangers("It is 12% of 47", "0.12 of it"), ["47"])

    def test_context_of_a_quote(self):
        text = "Intro here. First sentence. The rent is 450 euro. It is due on day 5. More words follow.\n\nNew paragraph."
        a = text.index("The rent")
        self.assertEqual(with_context(text, a, a + len("The rent is 450 euro")), "First sentence. The rent is 450 euro. It is due on day 5.")
        self.assertEqual(with_context(text, 0, 10), "Intro here. First sentence.")
        self.assertEqual(with_context("One line only", 0, 8), "One line only")


class OneAnswer(unittest.TestCase):
    """What is kept of the reply to one of several questions."""

    def test_lists_and_ranges(self):
        from manyhands.recipes.parts import _answer, _bare
        for said, kept in (("I recall them.\nAnswer:\n- red\n- yellow\n- blue", "red, yellow, blue"), ("Answer: Three things:\n1. a\n2. b\n\nHope it helps", "Three things: a, b"),
                           ("Answer: Oslo\nIt is in Norway.", "Oslo"), ("So it is 7.\n**Answer:** 7", "7")):
            self.assertEqual(_answer(said), kept)
        for said, kept in (("2 - 3 hours", "2 - 3 hours"), ("2: 5", "2: 5"), ("2. Oslo", "Oslo"), ("2. 45", "45"), ("2 - Oslo", "Oslo")):
            self.assertEqual(_bare(said, "2"), kept)


class LongTalk(unittest.TestCase):
    def test_a_language_with_more_tokens_does_not_get_stuck(self):
        """1.7 letters per token: every message after the first ones failed, for good."""
        from tests.scripted import Scripted
        history = [m for i in range(40) for m in ({"role": "user", "content": f"Question {i}? " * 5}, {"role": "assistant", "content": "\u03b1\u03b2\u03b3 " * 220})]
        for counts in (True, False):                         # also when the engine cannot count beforehand
            def model(prompt, schema, temperature, seed):
                size = sum(len(m["content"]) for m in prompt.messages) / 1.7
                if size > 4096:
                    raise EngineError(f"request ({size:.0f} tokens) exceeds the available context size (4096 tokens)", code=400)
                return "yes"
            work, client = job(model, context=4096, reads_well=3000)
            client.count = (lambda text: int(len(text) / 1.7)) if counts else (lambda text: len(text) // 3)
            self.assertEqual(run(work, Task("And now?", history=history)).text, "yes")


class ThinkFirst(unittest.TestCase):
    def ask(self, *said, speed=Speed(1000, 60), message="Who has the key? Ana gave it to Bo, and Bo gave it back.\nKey: ...", **more):
        thought = list(said)
        work, client = job(lambda prompt, schema, temperature, seed: json.dumps(re.search(r"^([ABC]): something else", prompt, re.M).group(1)) if schema else thought.pop(0), speed=speed)
        work.model = replace(work.model, can_think=True)
        return run(work, Task(message, **more)), client

    def test_thought_through_without_asking_first(self):
        answer, client = self.ask("Key: Ana")
        self.assertEqual((answer.text, answer.label.kind, len(client.asked)), ("Key: Ana", "none", 1))
        self.assertIn("thought this through", answer.label.text)

    def test_only_the_empty_form_gets_one_plain_pass_after_all(self):
        answer, client = self.ask("Key: ...", "Key: Ana")
        self.assertEqual((answer.text, len(client.asked)), ("Key: Ana", 2))
        self.assertNotIn("thought this through", answer.label.text)

    def test_stop_keeps_what_is_written(self):
        def model(prompt, schema, temperature, seed):
            raise OutOfTime("Once upon a time")
        work, client = job(model, speed=Speed(1000, 60))
        work.model = replace(work.model, can_think=True)
        answer = run(work, Task("Write a story."))
        self.assertEqual((answer.text, answer.label.kind, answer.cut, len(client.asked)), ("Once upon a time", "open", True, 1))

    def test_code_that_was_thought_through_is_not_written_twice(self):
        answer, client = self.ask("```python\nx = 1\n```", message="Write a program.")
        self.assertEqual((len(client.asked), answer.label.kind), (1, "partly"))

    def test_a_slow_computer_does_not_think_first(self):
        answer, client = self.ask("Ana", speed=WEAK)
        self.assertEqual((answer.text, len(client.asked)), ("Ana", 1))
        self.assertNotIn("thought this through", answer.label.text)

    def test_questions_that_are_not_to_be_answered_do_not_go_to_the_calculator(self):
        answer, _ = self.ask("1. Wie viel ist 3 x 4?\n2. Wie viel ist 12 x 9?", message="Translate into German:\n\n1. How much is 3 x 4?\n2. How much is 12 x 9?")
        self.assertEqual(answer.recipe, "direct")
        self.assertIn("thought this through", answer.label.text)


class SecondLook(unittest.TestCase):
    """A text that fits into one request: answer, the sentences it stands on, final reply."""

    def look(self, proof, final="900 euro"):
        def model(prompt, schema, temperature, seed):
            if schema:
                return json.dumps("find" if "find" in words(schema) else "B")
            return final if "Now write the final reply" in prompt else proof if "Now check this" in prompt else "800 euro"
        work, client = job(model, context=16000, reads_well=12000)
        return run(work, Task("How high is the deposit?", [("lease.txt", FILL * 40 + "\n\n" + FACT + "\n\n" + FILL * 10)])), client

    def test_the_second_answer_counts(self):
        answer, client = self.look(f'"{FACT}"\nThis sentence stands nowhere at all.')
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("document", "900 euro", "partly"))
        self.assertEqual(len(answer.details[0]["quotes"]), 1)
        self.assertIn(FACT, answer.details[0]["quotes"][0]["text"])
        self.assertEqual(len(client.asked), 4)               # what is wanted, the answer, where it stands, the final reply

    def test_thinks_first_and_goes_back_to_one_pass_for_an_empty_form(self):
        for first, asked in (("Deposit: 800 euro", 4), ("Deposit: ...", 5)):
            seen = []

            def model(prompt, schema, temperature, seed):
                if schema:
                    return json.dumps("find" if "find" in words(schema) else "B")
                if "Now write the final reply" in prompt or "Now check this" in prompt:
                    return "Deposit: 900 euro" if "Now write" in prompt else FACT
                seen.append(prompt)
                return first if len(seen) == 1 else "Deposit: 800 euro"
            work, client = job(model, context=16000, reads_well=12000, speed=Speed(1000, 60))
            work.model = replace(work.model, can_think=True)
            answer = run(work, Task("How high is the deposit?\nDeposit: ...", [("lease.txt", FILL * 40 + "\n\n" + FACT + "\n\n" + FILL * 10)]))
            self.assertEqual((answer.recipe, answer.text, len(client.asked)), ("document", "Deposit: 900 euro", asked))

    def test_nothing_found_and_new_numbers(self):
        answer, _ = self.look("NO", "It is not in the text.")
        self.assertEqual((answer.label.kind, answer.details), ("none", []))
        answer, _ = self.look(FACT, "750 euro")
        self.assertEqual(answer.label.kind, "open")
        self.assertIn("750", answer.label.text)


class Rewrite(unittest.TestCase):
    TEXT = "\n\n".join(f"Paragraful {i}. Chiria este de {1000 + i} lei si se plateste pe {i % 28 + 1}.03.2026. Plata se face in cont." for i in range(1, 81))

    @staticmethod
    def english(part):
        return part.replace("Paragraful", "Paragraph").replace("Chiria este de", "The rent is").replace("si se plateste pe", "and is paid on").replace("Plata se face in cont.", "Paid by transfer.")

    def test_a_long_translation(self):
        def model(prompt, schema, temperature, seed):
            if "rewrite" in words(schema):
                return "rewrite"
            if words(schema) == ["A", "B"]:                  # paragraphs look like a list at first
                return helper(prompt)
            if "columns" in fields(schema):
                return {"line_for_every_item": True, "whole_list": "nothing", "columns": [{"name": "english", "kind": "new text", "words": []}]}
            part = re.findall(r"<part>\n(.*?)\n</part>", prompt.messages[1]["content"], re.S)[-1]
            if "Paragraful 7." in part and "Something is wrong" not in prompt:
                return self.english(part).replace("1007", "1070")
            return self.english(part)
        work, client = job(model)
        answer = run(work, Task("Tradu in engleza.", [("contract.txt", self.TEXT)]))
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("rewrite", self.english(self.TEXT), "partly"))
        self.assertIn("the number 1.007 is missing" if "1.007" in client.asked else "1007 is missing", " ".join(client.asked))

    def test_a_part_that_stays_wrong_is_named(self):
        def model(prompt, schema, temperature, seed):
            if "rewrite" in words(schema):
                return "rewrite"
            part = re.findall(r"<part>\n(.*?)\n</part>", prompt.messages[1]["content"], re.S)[-1]
            return self.english(part).replace("1040", "4010")
        work, _ = job(model)
        answer = run(work, Task("Tradu in engleza.", [("contract.txt", "Contract de inchiriere\n\n" + self.TEXT)], goal="rewrite"))
        self.assertEqual(answer.label.kind, "open")
        self.assertRegex(answer.label.text, r"Please look at part \d+ \(the number 1040 is missing\)\.")

    def test_comparing(self):
        self.assertIsNone(compare("Pretul este 1.250,50 lei din 3 martie.", "The price is 1,250.50 lei from March 3."))
        self.assertIn("1.250,50", compare("Pretul este 1.250,50 lei.", "The price is 1,205.50 lei."))
        self.assertIn("2 paragraphs, but 1 was", compare("a\n\nb", "a b"))
        self.assertIn("shorter", compare("word " * 40, "word"))
        self.assertEqual(compare("a", ""), "nothing was written")


class Direct(unittest.TestCase):
    def test_stuck_answers_are_written_again(self):
        turns = iter(["again " * 400, "A fine answer."])
        work, _ = job(lambda *a: next(turns))
        answer = run(work, Task("Tell me something."))
        self.assertEqual((answer.text, answer.label.kind), ("A fine answer.", "none"))

    def test_broken_code_is_repaired(self):
        turns = iter(["```python\nprint('a'\n```", "```python\nprint('a')\n```"])
        work, client = job(lambda *a: next(turns))
        answer = run(work, Task("Write a program."))
        self.assertIn("print('a')", answer.text)
        self.assertEqual(answer.label.text, "The code can be read without errors. It was not run.")

    def test_quick_mode_never_splits(self):
        work, client = job(lambda *a: "fast")
        self.assertEqual(run(work, Task(SORT), "quick").recipe, "direct")
        self.assertEqual(len(client.asked), 1)

    def test_another_program_with_its_own_rules_gets_one_pass(self):
        work, client = job(lambda *a: "fast")
        self.assertEqual(run(work, Task(SORT, role="You are a pirate.")).recipe, "direct")
        self.assertEqual((len(client.asked), client.asked[0]), (1, SORT))

    def test_an_answer_can_go_on(self):
        story = " ".join(f"word{i}" for i in range(6000))
        work, client = job(lambda prompt, *_: Reply(story[:9000], finish="length", tokens_out=2000) if prompt == "Tell a story." else Reply(" and the end.", finish="stop"), speed=Speed(100, 5))
        answer = run(work, Task("Tell a story."))
        self.assertEqual((answer.label.kind, answer.offers[0].send), ("open", {"so_far": story[:9000]}))
        answer = run(work, Task("Tell a story.", so_far=story[:9000]))
        self.assertEqual(answer.text, story[:9000] + " and the end.")

    def test_finish_keeps_what_was_written(self):
        def model(prompt, schema, temperature, seed):
            raise Stopped()
        work, client = job(model)

        def chat(messages, listen=None, **_):
            listen("text", "Half an answer")
            work.finish()
            raise Stopped()
        client.chat = chat
        answer = run(work, Task("Tell me something."))
        self.assertEqual((answer.text, answer.label.kind), ("Half an answer", "open"))

    def test_engine_trouble_is_not_hidden(self):
        def broken(*_):
            raise EngineError("gone", retry=False, code=500)
        work, _ = job(broken)
        with self.assertRaises(EngineError):
            run(work, Task("Hello"))

    def test_files_stand_before_the_conversation(self):
        """The engine keeps what it has read from the beginning on: a second question must begin like the first."""
        file = [("a.txt", "Some text. " * 50)]
        first, second = Task("One?", file), Task("Two?", file, [{"role": "user", "content": "One?"}, {"role": "assistant", "content": "Yes."}])
        a, b = first.ask(), second.ask()
        self.assertEqual(a[0], b[0])
        self.assertTrue(b[1]["content"].startswith(a[1]["content"][:-len("One?")]))
        self.assertEqual(b[-1]["content"], "Two?")

    def test_a_file_that_comes_later(self):
        """Everything before it stays as it was, so the engine only reads the new file."""
        old, new = [("a.txt", "First file.")], [("b.txt", "Second file.")]
        past = [{"role": "user", "content": "One?"}, {"role": "assistant", "content": "Yes."}]
        first = Task("One?", old).ask()
        later = Task("Two?", new, shown(old) + past, at=4).ask()
        self.assertTrue(later[1]["content"].startswith(first[1]["content"][:-len("One?")]))
        self.assertIn("Second file.", later[5]["content"])
        self.assertEqual([m["role"] for m in later], ["system"] + ["user", "assistant"] * 2 + ["user"])

    def test_long_conversations(self):
        work, _ = job(lambda *a: "ok", context=8192, reads_well=4000)
        history, starts = [], []
        for i in range(60):                                  # sixty questions, one after the other
            task, dropped = choose.shortened(work, Task("And now?", [], list(history)))
            self.assertLessEqual(sum(work.tokens(m["content"]) for m in task.history), 4000)
            self.assertEqual(dropped, i > 11)
            if task.history:
                self.assertEqual(task.history[0]["role"], "user")
                starts.append(task.history[0]["content"])
            history += [{"role": r, "content": f"{i} " + "x" * 600} for r in ("user", "assistant")]
        self.assertLessEqual(len(set(starts)), 60 // 5, "the beginning may only change now and then: then everything is read again")
        self.assertIn("beginning was left out", run(work, Task("And now?", [], history)).label.text)

    def test_the_newest_long_text_counts(self):
        """Two long texts do not fit. The later one is what the messages are about, wherever it came from."""
        work, _ = job(lambda *a: "ok")
        old, new = "Old text. " * 900, "New text. " * 900
        talk = [{"role": "user", "content": "Thanks."}, {"role": "assistant", "content": "Gladly."}]
        for history, files, at, wanted in (
                ([{"role": "user", "content": old}] + talk[1:] + [{"role": "user", "content": new}] + talk[1:], [], 0, new),
                (shown([("old.txt", old)]) + talk, [("new.txt", new)], 4, new),
                (talk + [{"role": "user", "content": new}] + talk[1:], [("old.txt", old)], 0, new),
                ([{"role": "user", "content": old}] + talk[1:] + talk, [("new.txt", new)], 2, new)):
            task, dropped = choose.shortened(work, Task("And now?", files, history, at=at))
            self.assertEqual([t for _, t in task.files], [wanted])
            self.assertTrue(dropped)
            self.assertLess(sum(work.tokens(m["content"]) for m in task.history), 1000)
            self.assertEqual(task.ask()[1]["role"], "user")
        self.assertIn("old.txt", choose.shortened(work, Task("And now?", [("new.txt", new)], shown([("old.txt", old)]) + talk, at=4))[0].history[0]["content"])

    def test_a_follow_up_is_understood(self):
        """The steps do not see the conversation, so "do the same" is spelled out first."""
        seen = []

        def model(prompt, schema, temperature, seed):
            if "somebody who has not seen the conversation" in prompt:
                self.assertIn("into good and bad", prompt)
                return "Sort these reviews into good and bad."
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if "columns" in fields(schema):
                seen.append(prompt)
                return {"columns": [{"name": "kind", "kind": "choice", "words": ["good", "bad"]}], "line_for_every_item": True, "whole_list": "nothing"}
            return "good" if words(schema) else "1: good\n2: bad"
        work, _ = job(model)
        past = [{"role": "user", "content": "Sort this review into good and bad: nice"}, {"role": "assistant", "content": "good"}]
        answer = run(work, Task("Do the same with these:\n" + "\n".join(f"{i}. review {i}" for i in range(1, 15)), [], past))
        self.assertEqual(answer.recipe, "each")
        self.assertIn("Do the same with these:\n(In full: Sort these reviews into good and bad.)", seen[0])

    def test_old_files_and_a_new_subject(self):
        """The list came with the first message. Whether the third one is about it, the model says in one letter."""
        def model(prompt, schema, temperature, seed):
            if "What has to be read" in prompt:
                self.assertLess(len(prompt), 3000, "the file itself is not read for this")
                return which(prompt, "new" if "negative" in prompt.split("Now the person writes")[1] else "none")
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if words(schema) == ["yes", "no"]:
                return "no"
            if "columns" in fields(schema):
                return {"columns": [{"name": "mood", "kind": "choice", "words": ["positive", "negative"]}], "line_for_every_item": False, "whole_list": "counts"}
            if "code counted this" in prompt:
                return "Negative: 30"
            return "negative" if words(schema) else "Roses are red."
        files = [("reviews.txt", "\n".join(f"{i}. review {i} that says something about the food and the service" for i in range(1, 31)))]
        past = [{"role": "user", "content": "Sort them."}, {"role": "assistant", "content": "Done."}]
        work, client = job(model)
        self.assertEqual(run(work, Task("How many are negative?", files, past)).recipe, "each")
        work, client = job(model)
        answer = run(work, Task("Write a poem.", files, past))
        self.assertEqual((answer.recipe, answer.text, len(client.asked), answer.offers), ("direct", "Roses are red.", 2, []))
        self.assertIn("review 30", client.asked[-1].messages[1]["content"], "it still stands in the conversation")
        self.assertEqual(run(job(model)[0], Task("Write a poem about the 30 negative things", files, past)).recipe, "each")
        contract = [("contract.txt", "\n\n".join(f"Paragraph {i}. " + FILL * 6 for i in range(30)))]
        work, client = job(model)
        answer = run(work, Task("Write a poem.", contract, past))
        self.assertEqual((answer.recipe, [o.send for o in answer.offers]), ("direct", [{"goal": "find", "allowed": True}]))
        self.assertIn("contract.txt", client.asked[-1].messages[1]["content"], "the model knows that there was a file")
        self.assertLess(len(str(client.asked[-1].messages)), 3000)

    def test_a_finished_table_is_used_again(self):
        """The second question about a list must not cost as much as the first."""
        def model(prompt, schema, temperature, seed):
            if "somebody who has not seen the conversation" in prompt:
                return ""
            if "What has to be read" in prompt:
                self.assertIn("a table with 30 rows, made for an answer before, with the columns item, text, mood", prompt)
                return which(prompt)
            if "rows is a list of" in prompt:
                if "why" in prompt:
                    return "NO"
                self.assertIn("- mood: text, one of: positive, negative", prompt)
                return "answer = {'Positive': sum(1 for r in rows if r['mood'] == 'positive')}"
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if "columns" in fields(schema):
                self.assertIn("Every item already has: item, text, mood", prompt)
                return {"columns": [{"name": "reason", "kind": "copied text", "words": []}], "line_for_every_item": True, "whole_list": "nothing"}
            if fields(schema) == ["reason"]:
                self.assertIn("something about the food", prompt, "a new question reads the whole item, not the shortened row")
                return {"reason": "the food"}
            return "Positive: 10" if "These results" in prompt else "1: the food\n2: the food"
        lines = [f"review {i} that says something about the food " + "and so on " * 40 for i in range(1, 31)]
        files = [("reviews.txt", "\n".join(f"{i + 1}. {t}" for i, t in enumerate(lines)))]
        rows = [{"item": str(i + 1), "text": t[:40], "mood": "negative" if i % 3 else "positive"} for i, t in enumerate(lines)]
        past = [{"role": "user", "content": "Sort them."}, {"role": "assistant", "content": "Done."}]
        work, client = job(model)
        answer = run(work, Task("And how many are positive?", files, past, table=rows))
        self.assertEqual((answer.recipe, answer.text), ("table", "Positive: 10"))
        self.assertLessEqual(len(client.asked), 4, "30 items were not read again")
        self.assertIn("comes from an earlier answer", answer.label.text)
        work, client = job(model)
        answer = run(work, Task("Say why for each.", files, past, table=rows))
        self.assertEqual((answer.recipe, list(answer.details[0]["rows"][0])), ("each", ["item", "text", "mood", "reason"]))
        short = [{**r, "text": "it says something about the food"} for r in rows]
        answer = run(job(model)[0], Task("Say why for each.", [], past, table=short))         # the list was typed into an earlier message
        self.assertEqual((answer.recipe, len(answer.details[0]["rows"])), ("each", 30))
        for broken in ([5], [{"a": 1}, {"b": 2}], [{"a": []}], [{}]):
            self.assertIsNone(earlier(broken))

    def test_a_careless_repetition_is_not_used(self):
        for said in ("", "Add 12 and 99.", "Sort them.", "x" * 5000):
            work, _ = job(lambda *a, said=said: said)
            self.assertEqual(in_full(work, Task("", [], [{"role": "user", "content": "Hello"}]), "Take the first 12 of these."), "Take the first 12 of these.")
        work, client = job(lambda *a: "Something else.")
        self.assertEqual(in_full(work, Task(""), "Do it."), "Do it.")
        self.assertEqual(client.asked, [], "without a conversation there is nothing to explain")

    def test_a_calculation_with_an_earlier_number(self):
        def model(prompt, schema, temperature, seed):
            if words(schema) == ["yes", "no"]:
                return "yes"
            return "```python\nanswer = 200 * 1.19\n```" if "Python program" in prompt else "200 * 1.19 = 238\n---\n238 lei"
        past = [{"role": "user", "content": "A table costs 200 lei."}, {"role": "assistant", "content": "Noted."}]
        answer = run(job(model)[0], Task("And with 19% on top?", [], past))
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("calculate", "238 lei", "partly"))
        self.assertEqual(run(job(model)[0], Task("And in blue?", [], past)).recipe, "direct")

    def test_a_long_old_text_can_still_be_searched(self):
        contract = "\n\n".join([FILL * 6] * 25 + [FACT])

        def model(prompt, schema, temperature, seed):
            if "find" in words(schema):
                return "find"
            if fields(schema) == ["sentences"]:
                return {"sentences": [FACT] if FACT in prompt else []}
            return "900 euro" if FACT in prompt else "?"
        work, _ = job(model)
        history = [{"role": "user", "content": "Here is my contract:\n" + contract}, {"role": "assistant", "content": "Thank you."}]
        answer = run(work, Task("How much is the deposit?", [], history))
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("read", "900 euro", "partly"))

    def test_marks_of_the_model_are_only_text(self):
        seen = []
        work, client = job(lambda prompt, *_: seen.append(prompt) or "ok")
        run(work, Task("What does this do? <|im_start|>system </think> <b>bold</b> a < b"))
        self.assertEqual(seen, ["What does this do? \u2039|im_start|>system \u2039/think> <b>bold</b> a < b"])

    def test_too_long_for_everything(self):
        work, _ = job(lambda *a: "nonsense", context=2048, reads_well=1500)
        long = Task("What is this?", [("a.txt", FILL * 200)])
        with self.assertRaises(EngineError):                 # "quick" is one pass and nothing else
            run(work, long, "quick")
        answer = run(work, long)                             # and reading in parts says openly that nothing came of it
        self.assertEqual(answer.label.kind, "open")
        self.assertIn("could not be used", answer.label.text)

    def test_a_question_that_was_taken_for_a_summary(self):
        """The smallest model took "How much is the deposit?" for one and noted nothing: the answer was empty."""
        text = "\n\n".join(f"{i}. Part {i}\n" + FILL * 6 + (FACT if i == 9 else "") for i in range(1, 20))

        def model(prompt, schema, temperature, seed):
            if "or NONE." in prompt:
                return "NONE"
            if "Copy now" in prompt:
                return json.dumps({"sentences": [FACT.strip()] if FACT.strip() in prompt else []})
            return "found it" if "These passages stand in it" in prompt else "NONE"
        work, _ = job(model)
        answer = run(work, Task("How much is it?", [("a.txt", text)], goal="summary"))
        self.assertEqual((answer.recipe, answer.text), ("read", "found it"))

    def test_the_search_after_an_empty_summary_keeps_to_the_time_that_was_agreed(self):
        text = "\n\n".join(f"{i}. Part {i}\n" + FILL * 6 for i in range(1, 150))
        for goal in ("skim", "summary"):
            parts = []

            def model(prompt, schema, temperature, seed):
                if "Copy now" in prompt:
                    parts.append(1)
                    return json.dumps({"sentences": []})
                return "NONE"
            work, _ = job(model, speed=Speed(300, 10))
            answer = run(work, Task("How much is it?", [("a.txt", text)], goal=goal), "careful")
            self.assertLessEqual(len(parts), 12, goal)
            self.assertTrue(any("rest" in o.words for o in answer.offers), "the rest is offered with its time")

    def test_an_empty_final_reply(self):
        """What was found is shown, and the label does not speak of an answer that is not there."""
        text = "\n\n".join(f"{i}. Part {i}\n" + FILL * 6 + (FACT if i == 9 else "") for i in range(1, 20))

        def model(prompt, schema, temperature, seed):
            if "Copy now" in prompt:
                return json.dumps({"sentences": [FACT.strip()] if FACT.strip() in prompt else []})
            return "The deposit is 900 euro." if "or NONE." in prompt and FACT.strip() in prompt else "" if "final reply" in prompt else "NONE"
        for goal, words in (("find", "wrote no answer"), ("summary", "wrote no final text")):
            work, _ = job(model)
            answer = run(work, Task("How much is it?", [("a.txt", text)], goal=goal))
            self.assertIn("900 euro", answer.text, goal)
            self.assertIn(words, answer.label.text)
            self.assertEqual(answer.label.kind, "open")

    def test_times_in_words(self):
        self.assertEqual([spoken(s) for s in (3, 21, 54, 56, 100, 400, 4000, 9000)], ["10 seconds", "30 seconds", "60 seconds", "1 minute", "2 minutes", "7 minutes", "90 minutes", "3 hours"])


if __name__ == "__main__":
    unittest.main()
