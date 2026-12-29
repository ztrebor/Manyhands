"""Long lists, item by item: what the plan notes, what code reads by itself, what it counts, and what it lets the model say about it."""

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import split  # noqa: E402
from manyhands.recipes import Task, choose, run  # noqa: E402
from manyhands.recipes.base import blanks_left, names_beside, strangers, told, write_up  # noqa: E402
from manyhands.recipes.overview import Fact, day_columns, overview, which  # noqa: E402
from manyhands.recipes.table import table_of  # noqa: E402
from manyhands.split import Item, Listing, Source  # noqa: E402
from tests.scripted import Scripted, fields, job, words  # noqa: E402

each_ = sys.modules["manyhands.recipes.each"]                # the package has a function of the same name

JOBS = ["Flat 72: the pipe leaks", "Flat 42: the lift stopped", "Flat 26: no light in the hall", "Flat 25: water on the floor", "Flat 68: the lift is stuck", "Flat 73: the lift door does not close"]
FORM = "Water: <number>\nPower: <number>\nLift: <number>"
KIND = {"name": "kind", "kind": "choice", "words": ["water", "power", "lift"]}


def kind_of(text):
    return "lift" if "lift" in text else "power" if "light" in text else "water"


def model(columns, said, final="", every=False, seen=None):
    """A model with this plan: `said` gives the word or the form for an item, `final` the closing words (one text, or one for each attempt)."""
    final = [final] if isinstance(final, str) else list(final)

    def answer(prompt, schema, temperature, seed):
        if "How is this best done?" in prompt:
            return "A" if "A: go through" in prompt else "B"
        if fields(schema)[:1] == ["columns"]:
            return {"columns": columns, "line_for_every_item": every, "whole_list": "counts"}
        if "code counted this" in prompt:
            if seen is not None:
                seen.append(prompt)
            return final.pop(0) if len(final) > 1 else final[0]
        if "Two of the results" in prompt or not prompt.startswith("Item "):
            return "?"
        value = said(prompt.split("\n", 1)[1].split("\n\n")[0], prompt, schema)
        return value if isinstance(value, (str, dict)) else json.dumps(value)
    return answer


def answer_to(message, *args, **more):
    work, client = job(model(*args, **more))
    with mock.patch.object(choose, "EACH_FROM", 5):
        return run(work, Task(message)), client


class Closing(unittest.TestCase):
    """The empty lines at the end of a message."""

    def test_counts_are_filled_in_by_code(self):
        answer, client = answer_to("How many are there of each?\n\n" + "\n".join(JOBS) + "\n\n" + FORM, [KIND], lambda text, *_: kind_of(text))
        self.assertEqual((answer.recipe, answer.text), ("each", "Water: 2\nPower: 1\nLift: 3"))
        self.assertFalse([p for p in client.asked if "code counted this" in p], "nothing was left for the model to word")

    def test_what_else_is_asked_goes_to_the_model(self):
        seen = []
        answer, _ = answer_to("How many are there of each?\n\n" + "\n".join(JOBS) + f"\n\n{FORM}\nFlats with lift trouble: <numbers>", [KIND], lambda text, *_: kind_of(text),
                              final="Water: 5\nFlats with lift trouble: 42, 68, 73", seen=seen)
        self.assertIn("Lift: 3\nFlats with lift trouble: <numbers>", seen[0])
        self.assertIn("kind = lift: 3 (Flat 42, Flat 68, Flat 73)", seen[0])
        self.assertEqual(answer.text, "Power: 1\nLift: 3\nWater: 2\nFlats with lift trouble: 42, 68, 73", "the line of the model is replaced, the missing ones are added")

    def test_a_line_that_wants_the_items_themselves(self):
        """"Lift: <names>" is no place for a count, and a dotted line can mean both: the model says which."""
        order, done, left = each_.closing("Water: <n>\nLift: <names>\nPower: <n>", [KIND], [Fact("kind = water", 2)], "", lambda line: "names" not in line)
        self.assertEqual((order, left), ("Water: 2\nLift: <names>\nPower: 0", ["Lift"]))

    def test_which_lines_are_understood(self):
        columns = [KIND, {"name": "still_open", "kind": "yes/no", "words": []}]
        facts = [Fact("kind = water", 2), Fact("kind = lift", 1300), Fact("still_open = yes", 4), Fact("still_open = no", 7)]
        order, done, left = each_.closing("- Water : <how many>\nPower: ?\nLifts: ...\nStill open: x\nBest: <name>\nPrice: ... lei", columns, facts, "1.234,50")
        self.assertEqual(order, "- Water : 2\nPower: 0\nLifts: 1.300\nStill open: 4\nBest: <name>\nPrice: ... lei")
        self.assertEqual((len(done), left), (4, ["Best", "Price"]))
        # "only the errors, for each device": the counts depend on something that no line is named after
        self.assertEqual(each_.closing("Water: <n>\nLift: <n>", columns, facts, ""), ("Water: <n>\nLift: <n>", {}, []))

    def test_when_nothing_is_filled_in(self):
        """A note about something else may be a condition ("only since 9 May"), and one name can stand for two lines."""
        form, day, block = "Water: <n>\nLift: <n>", {"name": "day", "kind": "date", "words": []}, {"name": "block", "kind": "copied text", "words": []}
        facts, asked = [Fact("kind = water", 4), Fact("kind = lift", 2)], []
        for order, columns in ((form, [KIND, day]), (form, [KIND, block]), (f"{form}\nLast: <date>", [KIND, day]), ("How many\nWater: <n>\nWhich\nWater: <names>", [KIND]), ("Water: <%>\nLift: <%>", [KIND])):
            self.assertEqual(each_.closing(order, columns, facts, "", lambda line: asked.append(line) or True), (order, {}, []), order)
        self.assertEqual(each_.closing(f"{form}\nWho: <names>", [KIND, block], facts, "")[1], {"water": "Water: 4", "lift": "Lift: 2"}, "the names are for the last line")
        answer, client = answer_to("What share has each?\n\n" + "\n".join(JOBS) + "\n\nWater: <percent>\nPower: <percent>\nLift: <percent>", [KIND], lambda text, *_: kind_of(text), final="NO")
        self.assertTrue([p for p in client.asked if "code counted this" in p])
        self.assertNotIn("Water: 2", answer.text)

    def test_blanks_of_other_shapes(self):
        for blank in ("x", "___", "[number]", "{n}", "(number)", "#", "N", "\u2014"):
            form = f"Water or lift: {blank}\nNeither: {blank}"
            self.assertTrue(blanks_left(form, f"Count them.\n{form}"), blank)
            self.assertFalse(blanks_left("Water or lift: 3\nNeither: 4", f"Count them.\n{form}"), blank)
        self.assertFalse(blanks_left("Rent: 900\nHeat: 900", "Rent: 900\nHeat: 900\nWhat is the sum?"))

    def test_a_reply_with_blanks_is_refused(self):
        request = "Sort them.\nWater: <number>\nLena: ... hours\nGlass: ?"
        for reply, left in (("Water: <number>", True), ("Lena: ... hours", True), ("Glass: ?", True), ("Water: 3\nLena: 4 hours", False), ("Water: 3 ... and more", False),
                            ("The work on this message is done. Water: 3", True)):
            self.assertEqual(blanks_left(reply, request), left, reply)
        work, _ = job(lambda prompt, *_: prompt)
        self.assertEqual(write_up(work, "How much?\nSum: <number>", {"Sum": 12}), ("Sum: 12", False))
        seen = []
        answer, _ = answer_to("Which?\n" + "\n".join(JOBS) + "\n\nLift: <numbers of the flats>\nLift or water: <how many>", [KIND], lambda text, *_: kind_of(text),
                              final=["Lift: <numbers of the flats>", "NO"], seen=seen)
        self.assertIn("was not filled in", seen[1])
        self.assertNotIn("<", answer.text)


class Plans(unittest.TestCase):
    message = "How many of each?\n" + FORM

    def columns(self, said, message=message):
        return [(c["name"], c["kind"], c["words"]) for c in each_._columns(said, message, {"item", "text", "group"})]

    def test_what_a_plan_may_say(self):
        self.assertEqual(self.columns("note: count = how many\nnote: refused = yes / no"), [("count", "count", []), ("refused", "yes/no", [])])
        self.assertEqual(self.columns("note: count = water / lift\nnote: day = date"), [("day", "date", [])], "a column of words that is called count is no note about an item")
        self.assertEqual(self.columns("note: language = German / not German"), [("german", "yes/no", [])])
        self.assertEqual(self.columns("note: name = copied text\nnote: language = German / yes"), [])

    def test_a_wordy_column(self):
        wordy = "note: client = name only if needed for / highest"
        self.assertEqual(self.columns(f"note: hours = number\n{wordy}", "Hours for each client?"), [("hours", "amount", []), ("client", "copied text", [])])
        self.assertEqual(self.columns(f"note: hours = number\n{wordy}", "How many hours?"), [("hours", "amount", [])])
        self.assertEqual(self.columns(f"note: kind = water / lift\n{wordy}", "Hours for each client?"), [])

    def test_the_closing_lines_must_be_covered(self):
        ends = each_._endings(self.message + "\nTotal: <number>")
        self.assertEqual(ends, ["Water", "Power", "Lift"])
        for columns, covered in (([KIND], True), ([{"name": "ill", "words": []}], False), ([{"name": "water", "words": []}, {"name": "power_cut", "words": []}], True), ([], False)):
            self.assertEqual(each_._covered(ends, columns, []), covered, columns)
        self.assertTrue(each_._covered([], [], []))
        plans, hints = ["note: count = number\nshow: only totals", "note: kind = water / power / lift\nshow: only totals"], []

        def answer(prompt, *_):
            hints.append(prompt[-300:])
            return plans[len(hints) - 1]
        found = split.listing("How many of each?\n\n" + "\n".join(JOBS) + "\n\n" + FORM)
        columns, _, _ = each_.plan(job(answer)[0], found)
        self.assertEqual(columns[0]["words"], ["water", "power", "lift"])
        self.assertIn("kind = Water / Power / Lift.", hints[1])
        plans[1] = plans[0]
        hints.clear()
        plans.append("nothing")
        self.assertEqual(each_.plan(job(answer)[0], found)[0][0]["name"], "count", "a plan that is not good is better than none")

    def test_the_word_for_the_rest_stays(self):
        self.assertEqual(each_._as_written("other", "Only the errors, and the others not"), "other")
        self.assertEqual(each_._as_written("positive", "ob es positiv ist"), "positiv")
        for word, message in (("water", "what came in after 8 May"), ("light", "under the right heading"), ("house", "the hours"), ("plane", "each plant"), ("prince", "the prices"), ("those", "these")):
            self.assertEqual(each_._as_written(word, message), word)

    def test_the_form_says_that_it_goes_one_by_one(self):
        def nobody(*_):
            raise AssertionError("nothing has to be asked")
        items = [Item(str(i), t) for i, t in enumerate(JOBS)]
        self.assertTrue(each_.alone(job(nobody)[0], Listing("lines", items, "Count them.\n" + FORM)))
        self.assertTrue(each_.alone(job(nobody)[0], Listing("lines", items, "Give me one line per flat.")))
        with self.assertRaises(AssertionError):
            each_.alone(job(nobody)[0], Listing("lines", items, "Which is the worst? Make a table."))


class Reading(unittest.TestCase):
    """What stands in the items."""

    def test_how_many_are_meant(self):
        people = {"Kim: my sister and I will come": 2, "Bo: no, sorry": 0, "Ana: five of us": 5, "Lou: just me": 1, "Pia: the two of us and a baby": 3}
        asked = []

        def said(text, prompt, schema):
            asked.append((fields(schema), "Two adults and a baby" in prompt.rules, "how many does this item mean" in prompt))
            return {"people": people[text]}
        seen = []
        answer, _ = answer_to("How many people come?\n" + "\n".join(people), [{"name": "people", "kind": "count", "words": []}], said, final="11 people come.", seen=seen)
        self.assertEqual((answer.text, set(map(str, asked))), ("11 people come.", {"(['people'], True, True)"}))
        self.assertIn("Sum of people: 11", seen[0])
        self.assertIn("Numbers of people were understood by the model, not copied.", answer.label.text)

    def test_amounts(self):
        columns = [{"name": "sum", "kind": "amount"}]
        for given, text, fine in (("three", "three boxes", True), ("3", "three boxes", True), ("Hi", "Hi, 3 boxes", False), ("12.09.2024", "Paid 12.09.2024: 5", False),
                                  ("12 September", "Paid 12 September: 5", False), ("19:00-22:30", "Lena 19:00-22:30", False), ("4", "three boxes", False), ("", "none", True)):
            self.assertEqual(each_.missing(columns, {"sum": given}, Source(text)) is None, fine, given)

    def test_units(self):
        rows = [{"km": v} for v in ("36.90", "5.10 euro", "12.30", "")]
        self.assertEqual(each_._numbers(rows, "km", ""), ("Amounts without a unit were taken as euro.", []))
        self.assertEqual(rows, [{"km": 36.9}, {"km": 5.1}, {"km": 12.3}, {"km": None}])
        rows = [{"sum": "5 lei"}, {"sum": "7 EUR"}, {"sum": "three"}]
        each_._numbers(rows, "sum", "")
        self.assertEqual([(r["sum"], r["sum_unit"]) for r in rows], [(5, "lei"), (7, "euro"), (3, "")], "two real units stay apart")
        rows = [{"time": "2-3 weeks"}, {"time": "4 weeks"}, {"time": "5 weeks"}]
        note, unread = each_._numbers(rows, "time", "")
        self.assertEqual((unread, rows[0], rows[1]["time"]), ([0], {"time": None, "time_note": "2-3 weeks"}, 4))

    def test_numbers_that_have_to_be_worked_out(self):
        """"19:00-22:30" holds no number of hours: this recipe gives up early, and another one takes over."""
        lines = [f"{d} March, Lena 1{d}:00-1{d + 1}:30" for d in range(1, 8)]
        answer, client = answer_to("How many hours?\n" + "\n".join(lines), [{"name": "hours", "kind": "amount", "words": []}], lambda *_: {"hours": "1.5"})
        self.assertNotEqual(answer.recipe, "each")
        self.assertLessEqual(sum(p.startswith("Item ") for p in client.asked), 3)

    def test_a_copy_of_the_whole_item(self):
        texts = [f"Hello, {n} is ill today and stays at home" for n in "Ana Ben Cid Dan Eva Fay".split()]
        told = []

        def said(text, prompt, schema):
            if not prompt.startswith("Item "):
                return {}
            return {"name": text if text != texts[4] else "Eva"}
        work, client = job(lambda prompt, schema, *_: told.append(prompt) or {"name": "Cid"} if "is the whole item" in prompt else said(prompt.split("\n", 1)[1], prompt, schema))
        found = Listing("lines", [Item(str(i + 1), t) for i, t in enumerate(texts)], "Who is ill?")
        columns = [{"name": "name", "kind": "copied text", "words": []}]
        rows, trouble, _, _ = each_.fill_in(work, found, columns, "")
        self.assertIn("Copy only the name.", told[0])
        self.assertEqual((columns[0]["kind"], rows[4], rows[2]), ("copied text", {"name": "Eva"}, {"name": "Cid"}))
        work, client = job(lambda prompt, schema, *_: {"name": re.search(r"Hello, .*", str(prompt.messages[1]["content"])).group()})
        rows, trouble, _, _ = each_.fill_in(work, found, columns, "")
        self.assertEqual((trouble, rows[0]), ({}, {"name": texts[0]}), "it stays like that, and it is no mistake")
        self.assertEqual(len(client.asked), 3 + 2 * 6, "each item is told so once")

    def test_names_that_stand_in_the_items(self):
        lines = ["Tom paid 5", "7 for bread (Nina)", "Nina: 3", "Tom 4", "milk, Tom 2", "Nina 1"]
        columns = [{"name": "who", "kind": "choice", "words": ["Tom", "Nina"]}, {"name": "price", "kind": "amount", "words": []}]
        answer, client = answer_to("How much did each pay?\n" + "\n".join(lines) + "\n\nTom: <sum>\nNina: <sum>", columns, lambda text, *_: {"price": re.search(r"\d", text).group()},
                                   final="Tom: 11\nNina: 11")
        self.assertEqual(answer.text, "Tom: 11\nNina: 11")
        self.assertFalse([p for p in client.asked if "Answer only with the letter" in p and p.startswith("Item ")])
        self.assertIn("Which of Tom, Nina an item belongs to was found by the name in it.", answer.label.text)

    def test_the_date_and_the_number_of_every_item(self):
        found = Listing("lines", [Item(str(d), f"{d} June: {'rain' if d % 2 else 'dry'}, {d + 20} degrees") for d in range(1, 9)], "How many days?")
        rows = [{"item": i.name} for i in found.items]
        each_.given(found, rows, [{"name": "rain", "kind": "yes/no", "words": []}], "")
        self.assertEqual(rows[2], {"item": "3", "date": "3 June", "degrees": 23})
        rows = [{"item": i.name} for i in found.items]
        each_.given(found, rows, [{"name": "warmth", "kind": "amount", "words": []}, {"name": "day", "kind": "date", "words": []}], "")
        self.assertEqual(rows[2], {"item": "3"}, "what the plan has noted is not read twice")
        found = split.listing("How many of each?\n" + "\n".join(JOBS))
        rows = [{"item": i.name} for i in found.items]
        each_.given(found, rows, [KIND], "")
        self.assertEqual(rows[0], {"item": "1"}, "the number of a flat is nothing to add up")

    def test_fields_that_code_has_read(self):
        """Receipts: with every total read by code, no item is read by the model, and a plan that makes no sense does no harm."""
        notes = "\n\n".join(f"SHOP {'ABCDEFG'[i]}\nbread and milk\nCARD" for i in range(7))
        read = [{"receipt": 4000 + 7 * i, "total": i + 1.5} for i in range(7)]
        for plan in ("show: both", "note: total = sum of all the totals / count\nshow: both"):
            asked = []

            def answer(prompt, schema, *_):
                asked.append(prompt)
                if fields(schema)[:1] == ["columns"]:
                    self.assertIn("Every item already has: receipt, total.", prompt)
                    return plan
                return "Sum: 31.50\nHighest: 4042" if "code counted this" in prompt else "A" if "A: go through" in prompt else "B" if schema else "?"
            with mock.patch.object(each_, "block_fields", lambda found, like: ([dict(r) for r in read], ["Read by code."])), mock.patch.object(choose, "EACH_FROM", 5):
                answer_ = run(job(answer)[0], Task("One line per receipt, then the sum and the number of the highest one.\n\n" + notes))
            self.assertEqual(answer_.text.split("\n")[0], "1: 4000, 1.50")
            self.assertTrue(answer_.text.endswith("Sum: 31.50\nHighest: 4042"), answer_.text)
            self.assertIn("All 7 items were read by code.", answer_.label.text)
            self.assertIn("Read by code.", answer_.label.text)
            self.assertFalse([p for p in asked if p.startswith("Item ")])


class Together(unittest.TestCase):
    """What the readers and the programs of the table recipe give to the lists that go item by item."""
    ROWS = [{"item": str(n + 1), "text": t} for n, t in enumerate(JOBS)]

    def after(self, *programs, final="Lift: 3", known=None, later="program", columns=(KIND,)):
        said = iter(programs)
        work, client = job(lambda prompt, *_: next(said) if "rows is a list of" in prompt or "The program did not work" in prompt else final)
        found = split.listing("How many of each?\n" + "\n".join(JOBS))
        rows = [{**r, "kind": kind_of(r["text"])} for r in self.ROWS]
        return each_.after(work, found, rows, list(columns), known, later, False, ""), client

    def test_rows_and_results_of_a_program(self):
        """A program may pick rows and count them: both are shown."""
        (text, single, program, said, doubt), client = self.after('some = [r for r in rows if r["kind"] == "lift"]\nanswer = {"rows": some, "Lift": len(some)}')
        self.assertEqual((text.count("| lift |"), text.split("\n\n")[-1], single, doubt), (3, "Lift: 3", None, False), text)
        self.assertIn("added later", client.asked[-1])
        self.assertIn("These results are correct", client.asked[-1])

    def test_a_result_in_doubt(self):
        """What still looks odd after a second attempt is named, and the model is not told that it is correct."""
        odd = 'answer = {"Lift": len([r for r in rows if r["kind"] == "lift"]), "Who": None}'
        (text, _, _, said, doubt), client = self.after(odd, odd)
        self.assertTrue(doubt)
        self.assertIn("Who: the result is None", said)
        self.assertNotIn("are correct", client.asked[-1])

    def test_the_day_of_a_log_is_no_name(self):
        lines = [f"2024-02-03 08:{n:02}:10 {('pump', 'gate')[n % 2]} {('ERROR', 'INFO', 'WARN')[n % 3]} message {n} came in" for n in range(20)]
        found = split.listing("Which lines are about a fault?\n\n" + "\n".join(lines))
        known = table_of(found)
        self.assertIsNotNone(known)
        rows = [{**r, "fault": "yes" if n % 2 else "no"} for n, r in enumerate(known.rows)]
        work, client = job(lambda *_: "NO")
        each_.after(work, found, rows, [{"name": "fault", "kind": "yes/no", "words": []}], known, "counts", False, "")
        facts = next(p for p in client.asked if "code counted this" in p)
        self.assertIn("fault = yes: 10", facts)
        self.assertNotIn("2024-02-03, 2024-02-03", facts)


class Judging(unittest.TestCase):
    def judge(self, column, leads, second="Answer: yes"):
        """`leads`: how likely each letter is, for both orders."""
        client, leads, told = Scripted(lambda *_: second), list(leads), []

        def chat(messages, **more):
            reply = Scripted.chat(client, messages, **more)
            if more.get("schema"):
                reply.text, reply.first = json.dumps("B"), leads.pop(0)
            return reply
        work, _ = job(None)
        work.client = mock.Mock(chat=chat)
        work._say = told.append
        return each_.judge(work, "", "Item 1:\nFlat 3: the tap drips", column, "item 1"), client.asked, told

    def test_yes_or_no_is_a_whole_question(self):
        water = {"name": "about_water", "kind": "yes/no", "words": []}
        (word, doubt), asked, told = self.judge(water, [{"A": -0.1, "B": -9.0}, {"A": -9.0, "B": -0.1}])
        self.assertEqual((word, doubt, told[0]["type"], told[0]["ahead"]), ("yes", "", "lead", 17.8))
        self.assertIn("Is this true for the item: about water?\nA: yes, about water\nB: no, not about water\n", asked[0])
        (word, doubt), asked, _ = self.judge(water, [{"A": -2.0, "B": -0.1}] * 2)
        self.assertEqual((word, doubt), ("yes", "about water: the model was not sure"), "the same letter twice says nothing")
        self.assertIn("First copy the words of the item that decide it", asked[2])
        (word, doubt), asked, _ = self.judge(KIND, [{"A": -2.0, "B": -0.1, "C": -8.0}] * 2, "Answer: power")
        self.assertIn("kind: which fits this item best?", asked[0])


class Facts(unittest.TestCase):
    rows = [{"#": n, "name": w, "km": k} for n, w, k in ((1, "Wren", 9.0), (2, "Stefan", 13.4), (3, "Wren", 8.0), (4, "Stefan", 1.0))]
    runs = overview(rows, ["name"], ["km"], "#", "", {"name": ["Wren", "Stefan", "Judit"]})

    def line(self, start, facts=None):
        return next(f.line() for f in (facts or self.runs) if f.line().startswith(start))

    def test_what_is_told_about_the_best_one(self):
        self.assertEqual(self.line("Highest km"), "Highest km: 13.40 (2, name = Stefan)")
        self.assertEqual(self.line("Highest sum"), "Highest sum of km: 17 (name = Wren)")
        self.assertEqual(self.line("name = Judit"), "name = Judit: 0")
        self.assertEqual(which(17, self.runs).name, "Sum of km for name = Wren")
        self.assertIn("(9150)", overview([{"nr": 9150.0, "sum": 3.5}, {"nr": 9151.0, "sum": 2.5}], [], ["sum"], "nr")[3].line())

    def test_the_best_one_and_its_own_words(self):
        for reply, wrong in (("Longest run: Wren, 13.40", True), ("Longest run: Stefan, 13.40", False), ("Stefan: 14.40, Wren: 17", False), ("Stefan: 17", True)):
            self.assertEqual(each_._beside_words(reply, self.runs, "")[0], wrong, reply)

    def test_two_conditions_together(self):
        rows = [{"#": n, "licence": a, "german": b, "date": d} for n, a, b, d in (("Ana", "yes", "yes", "9 May"), ("Bo", "yes", "no", "2 May"), ("Cid", "yes", "yes", "4 May"), ("Dan", "no", "yes", "1 May"))]
        self.assertEqual(day_columns(rows, ["#", "date"]), ["date"])
        facts = overview(rows, ["licence", "german"], [], "#", "", {"licence": ["yes", "no"], "german": ["yes", "no"]}, ["date"])
        self.assertEqual(self.line("licence = yes and german = yes", facts), "licence = yes and german = yes: 2 (Ana, Cid)")
        self.assertEqual(self.line("Earliest date for licence = yes and german = yes", facts), "Earliest date for licence = yes and german = yes: 4 May (Cid)")
        self.assertEqual(self.line("Earliest date:", facts), "Earliest date: 1 May (Dan, licence = no, german = yes)")
        self.assertFalse(each_._beside_words("Licence and German: 2\nFirst: Cid, who has a licence, on 4 May", facts, "")[0])
        self.assertEqual(day_columns([{"d": "30 December"}, {"d": "2 January"}], ["d"]), [], "over the turn of a year nobody knows which one is first")

    def test_the_count_of_no_beside_the_name(self):
        facts = [Fact("rain = yes", 11, "(1)"), Fact("rain = no", 19, "(2)"), Fact("Number of items", 30)]
        for reply, wrong, loose in (("Rain: 19", True, []), ("Rain: 11", False, []), ("Days without rain: 19", False, [19]), ("Days with rain: 12", True, [])):
            self.assertEqual((each_._beside_words(reply, facts, "")[0], [v for m, _ in each_._beside_words(reply, facts, "")[1] for v in m]), (wrong, loose), reply)

    def test_a_name_with_not(self):
        facts = [Fact("vegetarian = yes", 4, "(1)"), Fact("vegetarian = no", 7, "(2)"), Fact("Number of items", 11)]
        for reply, wrong, loose in (("Not vegetarian: 4", False, [4]), ("Not vegetarian: 7", False, [7]), ("Vegetarian: 4", False, []), ("Seven are vegetarian.", False, [7]), ("Vegetarian: seven", True, [])):
            said = each_._beside_words(reply, facts, "")
            self.assertEqual((said[0], [v for m, _ in said[1] for v in m]), (wrong, loose), reply)

    def test_the_count_of_two_conditions(self):
        rows = [{"#": str(n), "licence": a, "german": b} for n, (a, b) in enumerate((("yes", "yes"), ("yes", "yes"), ("yes", "no"), ("yes", "no"), ("no", "yes"), ("no", "no")))]
        facts = overview(rows, ["licence", "german"], [], "#", "", {"licence": ["yes", "no"], "german": ["yes", "no"]})
        for reply, wrong in (("Licence: 2", True), ("Licence: 2, German: 2, both: 4", True), ("Licence: 4, German: 3, both: 2", False), ("Licence and German: 2", False), ("With a licence, no German: 2", False)):
            self.assertEqual(each_._beside_words(reply, facts, "")[0], wrong, reply)

    def test_numbers_in_words(self):
        facts = [Fact("kind = water", 3, "(1, 3, 4)"), Fact("kind = lift", 2, "(2, 5)")]
        for reply, wrong in (("Water: ten", True), ("There are five water messages", True), ("Water: three", False), ("Water: drei, Lift: zwei", False), ("One is about water", False)):
            self.assertEqual(each_._beside_words(reply, facts, "")[0], wrong, reply)

    def test_some_of_the_items(self):
        facts = [Fact("kind = water", 3, "(1, 3, 4)"), Fact("kind = lift", 2, "(Flat 2, Flat 5)"), Fact("kind = power", 1, "(6)")]
        for reply, some in (("Water: 1, 3", True), ("Water: 1 and 3", True), ("Water: 1, 3, 4", False), ("Water: 3", False), ("Water: 3 of 6", False), ("Water: 3 (1, 3, 4)", False), ("Water: 3 (1, 3)", True)):
            self.assertEqual(each_._some_items(reply, facts), some, reply)
        for reply in ("Water: #1, #3, #4", "Water: 1\u30013\u30014"):
            self.assertNotRegex(each_._without_items(reply, facts), r"\d")

    def test_what_a_row_is_called(self):
        def called(kind, texts, names=None, lines=False):
            found = Listing(kind, [Item(str(i + 1), t) for i, t in enumerate(texts)])
            rows = [{"item": i.name, **({"name": n} if names else {})} for i, n in zip(found.items, names or texts)]
            return each_.called(found, rows, [{"name": "name", "kind": "copied text", "words": []}] if names else [], lines)
        kids = ["Ella has a fever", "Mia is ill", "Max stays home", "Leo: a cold", "Ida too"]
        self.assertEqual(called("lines", JOBS)[:2], ["Flat 72", "Flat 42"])
        self.assertEqual(called("lines", [t.replace(":", ", today:") for t in JOBS])[:2], ["Flat 72", "Flat 42"])
        self.assertEqual(called("numbered", kids, ["Ella", "Mia", "Max", "Leo", None]), ["1 Ella", "2 Mia", "3 Max", "4 Leo", "5"])
        self.assertEqual(called("lines", kids, ["Ella", "Mia", "Max", "Leo", ""]), ["Ella", "Mia", "Max", "Leo", "5"])
        self.assertEqual(called("lines", kids, ["Ella", "Ella", "Ella", "Leo", "Leo"]), ["1", "2", "3", "4", "5"], "a name that several have tells nothing")

    def test_rows_of_names_are_no_counts(self):
        facts = [Fact("lift = yes", 2, "(Flat 21, Flat 29)"), Fact("ill = yes", 2, "(3 Ella, 5 Mia)")]
        for reply, left in (("Lift: Flat 21, Flat 29", False), ("Lift: 21, 29", False), ("Lift: Flat 21, Flat 35", True), ("Ill: 3 Ella and 5 Mia", False), ("Ill: 3 Ella", True)):
            self.assertEqual(bool(re.search(r"\d", each_._without_items(reply, facts))), left, reply)


class Wording(unittest.TestCase):
    def test_times(self):
        for reply, known, strange in (("00:00:00", "ERROR 08:52:33, 12 lines", ["00:00:00"]), ("8:52", "at 08:52:33", []), ("08:52:34", "at 08:52:33", ["08:52:34"]), ("17:00", "at 5 pm", []),
                                      ("17:30", "at 5 pm", ["17:30"]), ("3:30 hours", "3 h 30", []), ("9:15", "from 9.15 on", [])):
            self.assertEqual(strangers(reply, known), strange, reply)
        self.assertEqual((strangers("Late: 0", "ill: 7"), strangers("Late: 0", "ill: 7", least=-1), strangers("Late: 0", "late: 0", least=-1)), ([], ["0"], []))

    def after(self, columns, values, reply, order="How many of each?"):
        """(text, what is told about it, is something open?) when the model always gives this reply."""
        rows = [{"item": str(n + 1), "text": f"message {'abcdefgh'[n]}", **dict(zip([c["name"] for c in columns], v))} for n, v in enumerate(values)]
        found = Listing("lines", [Item(r["item"], r["text"]) for r in rows], order)
        done = each_.after(job(lambda *_: reply)[0], found, rows, columns, None, "counts", False, "")
        return done[0], done[3], done[4]

    def test_no_line_gets_lost(self):
        """A wrong line that is none of the closing lines cannot be marked: then everything that was counted is shown."""
        kinds, plainly = [(w,) for w in "water lift water water lift power".split()], "water: 3 (1, 3, 4)\nlift: 2 (2, 5)\npower: 1 (6)"
        for reply in ("Water:\n- 1\n- 3\n- 4", "Water messages:\n1\n3\n4", "Water 3\nLift 4\nPower 1", "| kind | count |\n| water | 3 |\n| lift | 4 |\n| power | 1 |", "12:30 was the busiest time\nWater: 3",
                      "Hello, here is the list: 3 water, 5 lift\nPower: 1"):
            self.assertEqual(self.after([KIND], kinds, reply), (plainly, "", False), reply)
        form = "Which ones?\nWater: <numbers of the items>\nLift: <numbers of the items>\nPower: <numbers of the items>"
        self.assertEqual(self.after([KIND], kinds, "Water: 1, 3, 4\nLift: 2, 5\nPower: 6", form), ("Water: 1, 3, 4\nLift: 2, 5\nPower: 1 (6)", "", False), "what code knows is not called not found")

    def test_two_parts_with_the_same_names(self):
        kinds = [(w,) for w in "water lift water water lift power".split()]
        reply = "How many\nWater: 3\nLift: 2\nWhich\nWater: 1, 3, 4\nLift: 2, 5"
        self.assertEqual(self.after([KIND], kinds, reply, "How many\nWater: <number>\nLift: <number>\nWhich\nWater: <names>\nLift: <names>")[0], reply)

    def test_who_has_the_most(self):
        columns = [{"name": "name", "kind": "copied text", "words": []}, {"name": "km", "kind": "amount", "words": []}]
        runs = [("Ana", 3), ("Bo", 9), ("Cid", 5), ("Dan", 9), ("Eva", 4)]
        for reply in ("Cid ran the most: 9 km", "Cid"):
            self.assertIn("9 is the highest km (Bo, Dan)", self.after(columns, runs, reply, "Who ran most?")[1], reply)

    def test_the_first_and_the_last_day(self):
        columns = [{"name": "name", "kind": "copied text", "words": []}, {"name": "day", "kind": "date", "words": []}]
        days = [("Ana", "2026-05-02"), ("Bo", "2026-05-09"), ("Cid", "2026-05-11"), ("Dan", "2026-05-20"), ("Eva", "2026-05-12")]
        for reply in ("First: 20 May 2026\nLast: 2 May 2026", "First: Bo, 2 May\nLast: 20 May"):
            self.assertIn("2026-05-02 is the earliest day (Ana), 2026-05-20 is the latest day (Dan)", self.after(columns, days, reply, "Who is first?")[1], reply)

    def test_three_digits_beside_a_price(self):
        columns = [{"name": "calories", "kind": "amount", "words": []}, {"name": "price", "kind": "amount", "words": []}]
        foods = [(310, 1.2), (155, 2.5), (130, 0.8), (120, 1.1), (420, 3.4)]
        self.assertEqual(self.after(columns, foods, "Calories: 1135\nPrice: 9 euro")[0], "Calories: 1135\nPrice: 9 euro")

    def test_names_beside_their_results(self):
        results = {"Oldest": "Ana", "Youngest": "Bo"}
        for reply, said in (("Oldest: Ana, youngest: Bo", "right"), ("Oldest: Bo, youngest: Ana", "wrong"), ("Bo is the oldest, Ana the youngest", "unclear"), ("The oldest is Ana, the youngest is Bo", "right")):
            self.assertEqual(names_beside(reply, results), said, reply)
        self.assertEqual(write_up(job(lambda *_: "Oldest: Bo, youngest: Ana")[0], "Who?", results), ("Oldest: Ana\nYoungest: Bo", False))
        self.assertIn("The program itself said Oldest: Ana; Youngest: Bo.", told(results, "Bo is the oldest, Ana the youngest", []))
        self.assertIn("The program itself said Owes: none.", told({"Owes": None}, "Owes: Ana", []))

    def test_the_right_lines_of_a_wrong_reply_stay(self):
        days = [f"{d} June: {'rain' if d % 3 else 'dry'}" for d in range(1, 10)]
        seen = []
        answer, _ = answer_to("How many wet days, and which one was the warmest?\n" + "\n".join(days) + "\n\nWith rain: <number>\nWarmest: <degrees>", [{"name": "rain", "kind": "yes/no", "words": []}],
                              lambda text, *_: "yes" if "rain" in text else "no", final="With rain: 6\nWarmest: 34", seen=seen)
        self.assertEqual((answer.text, answer.label.kind), ("With rain: 6\nWarmest: not found", "open"))
        self.assertIn('the line "Warmest: 34" did not follow', seen[1])
        self.assertIn("could not be confirmed", answer.label.text)


if __name__ == "__main__":
    unittest.main()
