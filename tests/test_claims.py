"""What a label says must be true. Every case here once gave a wrong answer under a good label, or a right one under a bad label."""

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import split  # noqa: E402
from manyhands.recipes import Task, choose, run  # noqa: E402
from manyhands.recipes.base import beside, shown, stands, strangers, told  # noqa: E402
from manyhands.recipes.each import _beside_words, _nearly, _unlike, _without_items, date_in, layout, missing  # noqa: E402
from manyhands.recipes.overview import Fact  # noqa: E402
from manyhands.recipes.rewrite import compare  # noqa: E402
from manyhands.recipes.table import _only_sorted  # noqa: E402
from manyhands.split import Source  # noqa: E402
from manyhands.work import AskFirst  # noqa: E402
from tests.scripted import fields, job, which, words  # noqa: E402

SHOPS = "Date;Shop;Amount\n1 May;Tesco;45\n2 May;Shell;60\n3 May;Boots;12\n4 May;Ikea;150\n6 May;Rent;900"
JUNE = "Date;Shop;Amount\n1 June;Tesco;50\n2 June;Shell;70\n3 June;Boots;20\n4 June;Ikea;10\n6 June;Rent;900"


def program(code, wording=None, reads="new"):
    """A model that answers a question about a table with this program."""
    def model(prompt, schema, temperature, seed):
        if "What has to be read" in prompt:
            return which(prompt, reads)
        if "somebody who has not seen the conversation" in prompt:
            return ""
        if "rows is a list of" in prompt:
            return code
        if "These results are correct" in prompt:
            facts = "\n".join(re.findall(r"^- (.*)$", prompt.split("These results are correct:")[1], re.M))
            return wording if wording is not None else facts
        if "Two of the results" in prompt:
            return "\n".join(f"{n}: {v}" for n, v in re.findall(r"^Item (\S+): (?:\w+ = )?(.*)$", prompt, re.M))
        if words(schema) == ["A", "B"]:
            return "A" if "A: go through" in prompt else "B"
        return "yes" if schema else "one pass"
    return model


def ask(model, message, files=(), history=(), **more):
    work, client = job(model)
    return run(work, Task(message, list(files), list(history), **more)), client


def talk(*turns):
    """A conversation: a text, or a (name, text) of a file."""
    out = []
    for turn in turns:
        out += shown([turn]) if isinstance(turn, tuple) else [{"role": "assistant" if len(out) % 2 else "user", "content": turn}]
    return out


class Numbers(unittest.TestCase):
    """A number in an answer that stands nowhere in the text."""

    def test_strange_numbers(self):
        lease = "The rent is 450 euro a month, from 01.09.2025. A deposit of 900 euro. Notice: two (2) months. Interest 3% a year. In 2 years 5 rooms were painted. Phone 0733 911 111."
        for reply, strange in (("450 euro a month", []), ("You pay 450.00 euro", []), ("The notice is 2 months.", []), ("The notice is two months.", []), ("The notice is 3 months.", ["3 months"]),
                               ("The interest is 5%.", ["5%"]), ("The interest is 3 percent.", []), ("From 1 September 2025.", []), ("From 1 October 2025.", ["1 October 2025"]),
                               ("From 01/09/2025", []), ("The deposit is 950 euro", ["950"]), ("Call 0733911111", []), ("Call 0733 911 112", ["112"]), ("1. 450\n2. 900", []),
                               ("One of them is 900 euro.", [])):
            self.assertEqual(strangers(reply, lease, nouns=True), strange, reply)
        self.assertEqual(strangers("There are 7 of them.", "a, b and c", least=0), ["7"])
        self.assertEqual(strangers("There are 7 of them.", "The seven dwarfs"), [], "a number written as a word")

    def test_words_that_only_look_alike(self):
        self.assertTrue(stands("no", "No, it is not"))
        self.assertFalse(stands("no", "That is enough"))
        self.assertTrue(stands("\u20ac5", "costs \u20ac5."))

    def test_copies(self):
        """Phone numbers, account numbers and codes: one wrong digit is another number."""
        text = "Call Maria Ionescu at 0722 123 456, IBAN RO49 AAAA 1B31 0075 9384 0000, flat B12, paid 1.850 lei on 12.03.2024."
        for given, fine in (("0722 123 456", True), ("0722123456", True), ("0722 123 457", False), ("RO49AAAA1B31007593840000", True), ("RO49 AAAA 1B31 0075 9384 0001", False),
                            ("Maria Ionescu", True), ("Ionescu, Maria", True), ("Marian Popescu", False), ("flat B12", True), ("flat B13", False)):
            self.assertEqual(Source(text).find(given) is not None or _nearly(split.plain(given), split.plain(text)), fine, given)
        columns = [{"name": "sum", "kind": "amount"}, {"name": "day", "kind": "date"}, {"name": "phone", "kind": "copied text"}]
        right = {"sum": "1850 lei", "day": "2024-03-12", "phone": "0722 123 456"}
        self.assertIsNone(missing(columns, right, Source(text)))
        self.assertIsNone(missing(columns, {"sum": "", "day": None, "phone": ""}, Source(text)))
        for name, wrong in (("sum", "1.950 lei"), ("day", "2024-04-12"), ("day", "2024-12-03"), ("phone", "0722 123 465")):
            self.assertIn(name, missing(columns, {**right, name: wrong}, Source(text)) or "", wrong)

    def test_dates_of_an_item(self):
        for date, text, there in (("2024-03-12", "12.03.2024 Lidl", True), ("2024-12-03", "12.03.2024 Lidl", False), ("2024-04-03", "03/04/2024", True), ("2024-03-04", "03/04/2024", True),
                                  ("2025-10-04", "April 10, 2025", False), ("2025-04-10", "April 10, 2025", True), ("2024-03-12", "on the 12th", True), ("2024-03-12", "on the 13th", False),
                                  ("2024-03-12", "12.03 Lidl 234,50", True), ("2025-03-12", "12 martie 2024", False), ("not a date", "12.03.2024", False)):
            self.assertEqual(date_in(date, text), there, (date, text))

    def test_a_rewritten_text(self):
        lease = "The rent is 450 euro, from 01.09.2025. You can cancel within 10 days. After 3 months it is 480 euro.\n\nInterest is 3%, for 14 items at 12.03."
        for wrong, hint in ((lease, None), (lease.replace("450", "540"), "450"), (lease.replace("01.09.2025", "1 September 2025"), None), (lease.replace("01.09.2025", "1 October 2025"), "01.09.2025"),
                            (lease.replace("10 days", "ten days"), None), (lease.replace("14 items", "41 items"), "14"), (lease.replace("12.03.", "12 March"), None),
                            (lease.replace("\n\n", " "), "paragraph"), (lease[:90], "missing"), ("", "nothing was written")):
            said = compare(lease, wrong)
            self.assertTrue(said is None if hint is None else hint in (said or ""), (wrong, said))
        self.assertIsNotNone(compare("You can cancel within 10 days, and pay 450 euro.", "You can cancel within 2 days, and pay 450 euro."))

    def test_the_label_of_a_rewritten_text_names_what_was_not_compared(self):
        text = "\n\n".join(f"Paragraph {i} is about the rent of {400 + i} euro, and it goes on for a while so that the text is long enough. " * 4 for i in range(30))

        def model(prompt, schema, temperature, seed):
            if words(schema) == ["A", "B"]:
                return "A"
            if schema:
                return next((w for w in words(schema) if w == "rewrite"), words(schema)[0] if words(schema) else "no")
            return prompt.split("This is the part to do now:\n<part>\n")[1].split("\n</part>")[0] if "This is the part to do now" in prompt else "one pass"
        work, _ = job(model)
        answer = run(work, Task("Write this in simple words.", [("lease.txt", text)], goal="rewrite"))
        self.assertEqual((answer.recipe, answer.label.kind), ("rewrite", "partly"))
        self.assertIn("the numbers above 12", answer.label.text)
        self.assertIn("Smaller numbers, units and the wording were not checked.", answer.label.text)


class Counts(unittest.TestCase):
    """What code has counted must arrive in the answer."""
    facts = [Fact("mood = urgent", 4, "3, 7, 9, 12"), Fact("mood = calm", 9, "1, 2, 4, 5, 6, 8, 10, 11, 13"), Fact("Number of items", 13, "")]

    def test_a_count_of_something_else(self):
        for reply, wrong in (("Urgent: 4", False), ("Urgent: 13", True), ("There are 4 urgent and 9 calm ones.", False), ("There are 9 urgent and 4 calm ones.", True), ("Urgent: 9, calm: 4", True),
                             ("4 of 13 are urgent", False), ("Urgent: 3, 7, 9, 12", False), ("Urgent (9) and calm (4)", True), ("Urgent (4) and calm (9)", False), ("Urgent 4 / calm 9", False)):
            self.assertEqual(_beside_words(_without_items(reply, self.facts), self.facts, "")[0], wrong, reply)

    def test_a_count_without_its_word(self):
        """"How many are urgent?" - "9". That number was counted, but it is the other one: the label says which."""
        for reply, loose in (("9", [9]), ("4 of the 13 are urgent", []), ("Of the 13 messages, 4 are urgent.", []), ("There are 9 such messages.", [9]), ("13", [13])):
            self.assertEqual([v for values, _ in _beside_words(reply, self.facts, "")[1] for v in values], loose, reply)

        def model(prompt, schema, temperature, seed):
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if schema and "whole_list" in fields(schema):
                return {"columns": [{"name": "mood", "kind": "choice", "words": ["calm", "urgent"]}], "line_for_every_item": False, "whole_list": "counts"}
            if words(schema):
                return "urgent" if "now" in prompt.split("Answer with")[0] else "calm"
            return "8"
        work, _ = job(model)
        answer = run(work, Task("How many of these are urgent?\n\n" + "\n".join(f"- message number {i}, {'please come now' if i % 3 == 0 else 'it can wait'}" for i in range(13))))
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("each", "8", "partly"))
        self.assertIn("In your list, 8 is the number of items with mood = calm.", answer.label.text)

    def test_numbers_beside_their_names(self):
        asked = "A phone costs 1250 lei and there is a discount of 15%. How much is the discount and what do I pay?"
        for results, reply, wanted in (
                ({"discount": 187.5, "to pay": 1062.5}, "The discount is 187.50 lei and you pay 1062.50 lei.", "right"),
                ({"discount": 187.5, "to pay": 1062.5}, "You pay 1062.50 lei. The discount is 187.50 lei.", "right"),
                ({"discount": 187.5, "to pay": 1062.5}, "The discount of 15% is 187.50 lei, you pay 1062.50 lei.", "right"),
                ({"discount": 187.5, "to pay": 1062.5}, "Discount: 1250 x 0.15 = 187.50. To pay: 1250 - 187.50 = 1062.50.", "right"),
                ({"discount": 187.5, "to pay": 1062.5}, "The discount is 1062.50 lei and you pay 187.50 lei.", "wrong"),
                ({"discount": 187.5, "to pay": 1062.5}, "You pay 187.50 lei. The discount is 1062.50 lei.", "unclear"),
                ({"reducere": 187.5, "de plata": 1062.5}, "Pl\u0103te\u0219ti 1.062,50 lei, iar reducerea este de 187,50 lei.", "right"),
                ({"Lidl": 300, "OMV": 200, "Mega": 100}, "300 Lidl, 200 OMV, 100 Mega", "right"), ({"Lidl": 300, "OMV": 200, "Mega": 100}, "200 Lidl, 300 OMV, 100 Mega", "wrong"),
                ({"Lidl": 300, "OMV": 200, "Mega": 100}, "Lidl 300, OMV 200, and 100 for the rest", "right"), ({"urgent": 4, "not urgent": 9}, "Not urgent: 9, urgent: 4", "right"),
                ({"urgent": 4, "not urgent": 9}, "Not urgent: 4, urgent: 9", "wrong"), ({"x": 1, "y": 2}, "1 and 2", "absent"), ({"Total": 5}, "5", "absent"), ({"Most": "OMV", "Sum": 5}, "OMV 5", "absent")):
            self.assertEqual(beside(reply, results, asked), wanted, reply)
        self.assertIn("discount: 187.50; to pay: 1062.50", told({"discount": 187.5, "to pay": 1062.5}, "187.50 and 1062.50", [], "", asked))
        self.assertEqual(told({"discount": 187.5, "to pay": 1062.5}, "Discount 187.50, to pay 1062.50", [], "", asked), "")

    def test_item_numbers_are_no_counts(self):
        self.assertNotIn("7", _without_items("Urgent: 3, 7, 9 and 12", self.facts))
        self.assertIn("8", _without_items("Urgent: 3, 7, 8 and 12", self.facts), "another row of numbers stays to be checked")

    def test_the_number_of_the_item_and_its_value(self):
        """"5: 3" instead of "3: 5" for a whole list, because the first item was 3 with 3 points."""
        said = [{"points": str(p), "#name": str(n), "#text": f"text {n}"} for n, p in ((1, 1), (2, 2), (3, 5), (4, 7))]
        self.assertEqual(_unlike(said), (2, 3))
        self.assertIsNone(layout("1: 1\n2: 2", said[0], said[1]))
        before, render, between, after = layout("3: 5\n4: 7", said[2], said[3])
        self.assertEqual([render(s) for s in said], ["1: 1", "2: 2", "3: 5", "4: 7"])
        self.assertIsNone(layout("3: 5\nThat was a good one.\n4: 7", said[2], said[3]), "words that belong to one item only are not repeated for all")

    def test_yes_and_no_of_a_program(self):
        rows = [{"shop": "Lidl", "sum": 5}, {"shop": "OMV", "sum": 9}]
        self.assertIn("The program itself said Enough: no.", told({"Enough": False}, "Yes, it is enough.", rows))
        self.assertIn("Most: OMV", told({"Most": "OMV"}, "Lidl had more than OMV.", rows), "the wording also names another shop")
        self.assertEqual(told({"Most": "OMV"}, "It is OMV.", rows), "")
        self.assertEqual(told({"Total": 14}, "14", rows), "")


class Table(unittest.TestCase):
    def test_a_wrong_wording_is_replaced(self):
        answer, client = ask(program("answer = {'Total': sum(r['amount'] for r in rows)}", "You spent 1,176 in May."), "How much did I spend?", [("may.csv", SHOPS)])
        self.assertEqual((answer.recipe, answer.text), ("table", "Total: 1167"))
        self.assertIn("In your list, 1167 is the sum of amount.", answer.label.text)

    def test_yes_or_no_is_shown_beside_the_answer(self):
        answer, _ = ask(program("answer = {'Enough': sum(r['amount'] for r in rows) <= 1000}", "Yes, 1000 is enough."), "Is 1000 enough for this?", [("may.csv", SHOPS)])
        self.assertIn("The program itself said Enough: no. Please compare it with the answer.", answer.label.text)

    def test_sorting(self):
        names = "Name;Points\nSorin;93\nPaul;71\nAna;88\nDan;54\nEva;79\nIon;66"
        answer, _ = ask(program("answer = sorted(rows, key=lambda r: -r['points'])"), "Sort this table by points.", [("points.csv", names)])
        self.assertEqual([line.split(" | ")[0] for line in answer.text.split("\n")[2:]], ["| Sorin", "| Ana", "| Eva", "| Paul", "| Ion", "| Dan"])
        self.assertIn("a program put them in order", answer.label.text)
        self.assertEqual([r["name"] for r in answer.details[1]["rows"]], ["Sorin", "Ana", "Eva", "Paul", "Ion", "Dan"])
        answer, _ = ask(program("answer = [r['name'] for r in sorted(rows, key=lambda r: -r['points'])]"), "Sort them by points.", [("points.csv", names)])
        self.assertEqual(answer.text, "Result: Sorin, Ana, Eva, Paul, Ion, Dan", "nobody gets another person's place")

    def test_new_values_or_the_old_ones_in_another_order(self):
        rows = [{"name": n, "points": p} for n, p in (("Sorin", 93), ("Paul", 71), ("Ana", 88))]
        for values, only in ((["Ana", "Paul", "Sorin"], True), (["Sorin (93)", "Ana (88)", "Paul (71)"], True), ([93, 88, 71], True), (["Sorin: 1", "Paul: 3", "Ana: 2"], False), ([1, 3, 2], False),
                             (["good", "bad", "good"], False), ([9.3, 7.1, 8.8], False)):
            self.assertEqual(_only_sorted(values, rows), only, values)

    def test_what_a_program_can_give(self):
        for code, text in (("n = len(rows)\nanswer = [('Tesco', 45), ('Rent', 900)]", "Tesco: 45\nRent: 900"), ("n = len(rows)\nanswer = {'Total': 1167, 'Average': 233.4}", "Total: 1167\nAverage: 233.40"),
                           ("answer = [r for r in rows if r['amount'] > 100]", "| date | shop | amount |\n| --- | --- | --- |\n| 4 May | Ikea | 150 |\n| 6 May | Rent | 900 |")):
            answer, _ = ask(program(code), "What do you see?", [("may.csv", SHOPS)])
            self.assertEqual(answer.text, text, code)


class Conversation(unittest.TestCase):
    """Which files a later message is about."""
    total = "answer = {'Total': sum(r['amount'] for r in rows)}"

    def test_the_newest_file_and_the_earlier_ones(self):
        past = talk(("may.csv", SHOPS), "How much in May?", "1167") + shown([("june.csv", JUNE)])
        for reads, text, hint in (("new", "Total: 1050", "Only june.csv was read for this, not may.csv."), ("all", "Total: 2217", "Code read all 10 rows of may.csv, june.csv")):
            answer, _ = ask(program(self.total, reads=reads), "How much is it?", [("june.csv", JUNE)], past[:4], at=4)
            self.assertEqual((answer.recipe, answer.text), ("table", text), reads)
            self.assertIn(hint, answer.label.text)
            self.assertEqual([o.words for o in answer.offers if "every_file" in o.send], ["Read may.csv as well"] if reads == "new" else [])

    def test_the_button_reads_all(self):
        answer, client = ask(program(self.total), "How much is it?", [("june.csv", JUNE)], talk(("may.csv", SHOPS), "How much in May?", "1167"), at=4, every_file=True)
        self.assertEqual(answer.text, "Total: 2217")
        self.assertFalse(any("What has to be read" in p for p in client.asked), "nobody asks the model what the person has already said")

    def test_a_file_that_is_called_by_its_name(self):
        for message in ("And how much was it in may.csv?", "Compare it with the may.csv please", "How much together with JUNE.csv and May.CSV?"):
            answer, client = ask(program(self.total, reads="new"), message, [("june.csv", JUNE)], talk(("may.csv", SHOPS), "How much in May?", "1167"), at=4)
            self.assertEqual(answer.text, "Total: 2217", message)
            self.assertFalse(any("What has to be read" in p for p in client.asked), message)

    def test_a_list_typed_after_a_file(self):
        """"How much is it?" after a typed list once added up the older file."""
        typed = "What does this cost?\nbread 3\nmilk 2\nsoap 4\nbrush 6\nlamp 20"
        past = talk(("may.csv", SHOPS), "How much in May?", "1167", typed, "35")
        answer, _ = ask(program(self.total), "And with 10 percent off?", [("may.csv", SHOPS)], past[2:], at=0)
        self.assertEqual(answer.text, "Total: 35")
        self.assertIn("not may.csv", answer.label.text)

    def test_judgements_stay_with_their_rows(self):
        """A table that was sorted, or belongs to another list of the same length, once gave its judgements to the wrong rows."""
        code = "answer = {'Food': [r['shop'] for r in rows if r.get('kind') == 'food']}"
        rows = [{"date": d, "shop": s, "amount": a, "kind": k} for d, s, a, k in (("6 May", "Rent", 900, "other"), ("4 May", "Ikea", 150, "other"), ("2 May", "Shell", 60, "other"), ("1 May", "Tesco", 45, "food"), ("3 May", "Boots", 12, "other"))]
        past = talk("Sort them.", "Done.")
        answer, _ = ask(program(code), "Which are food?", [("may.csv", SHOPS)], past, table=rows, table_at=1)
        self.assertEqual(answer.text, "Food: Tesco")
        self.assertEqual({r["shop"]: r["kind"] for r in answer.details[1]["rows"]}["Tesco"], "food")
        answer, _ = ask(program("answer = {'Columns': len(rows[0])}"), "How many columns?", [("june.csv", JUNE)], talk("Sort them.", "Done.") + shown([("may.csv", SHOPS)]), at=4, table=rows, table_at=1)
        self.assertEqual(answer.text, "Columns: 3", "a table that is older than the newest file is not about it")

    def test_a_list_of_its_own_beside_a_file(self):
        stock = "Stock\n\n" + "\n".join(f"{n}: {i} pieces" for i, n in enumerate("lamp rug chair desk bed sofa vase".split()))
        answer, client = ask(program(self.total), "Which of these are in stock?\n1. stool\n2. lamp\n3. rug\n4. vase\n5. mirror", [("stock.txt", stock)])
        self.assertEqual((answer.recipe, answer.label.kind), ("direct", "none"))
        self.assertIn("1. stool", client.asked[-1])
        self.assertIn("sofa: 5 pieces", str(client.asked[-1].messages))

    def test_two_months_in_one_label(self):
        answer, _ = ask(program(self.total), "How much is it?", [("may.csv", SHOPS), ("june.csv", JUNE)])
        self.assertEqual(answer.text, "Total: 2217")
        self.assertIn("Code read all 10 rows of may.csv, june.csv", answer.label.text)


class Letters(unittest.TestCase):
    """An e-mail with questions in it, and an order for the assistant around it."""

    def test_questions_of_somebody_else(self):
        letter = ("Dear Sir,\n\nwe have looked at the flat and have some points before we can sign the contract with you.\nThe heating was cold.\nThe kitchen window does not close.\n"
                  "When can we move in?\nIs the rent fixed?\nWho pays for the window?\nKind regards, Ana")
        self.assertIsNone(split.questions(letter))
        self.assertIsNone(split.questions("Put this into good English:\nHello Mr Smith,\nwhen can we move in?\nIs the rent fixed?\nWho pays for the window?"))
        self.assertEqual(len(split.questions("When can we move in?\nIs the rent fixed?\nWho pays for the window?").items), 3)
        self.assertEqual(len(split.questions("Please answer:\n1. What is the capital of Peru?\n2. How long is a mile?\n3. Who wrote Faust?").items), 3)

    def test_an_order_with_questions_goes_to_one_pass(self):
        def model(prompt, schema, temperature, seed):
            if words(schema) == ["A", "B"]:                  # not meant for the assistant
                return "B" if "A: go through" in prompt or "A: an answer to each" in prompt else "A"
            return "no" if schema else "the whole letter in French"
        answer, _ = ask(model, "Translate this into French:\n\n1. When can we move in?\n2. Is the rent fixed?\n3. Who pays for the window?")
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("direct", "the whole letter in French", "none"))


class Stop(unittest.TestCase):
    """Whatever is finished when the person presses "finish now", when the time is up or when the engine is gone, is kept."""

    def stopped_at(self, sign, model, task, mode="auto", nth=1):
        """The answer when the person presses Stop while the nth request with these words is answered."""
        seen = []

        def watched(prompt, *rest):
            if sign in prompt:
                seen.append(1)
                if len(seen) == nth:
                    work.finish()
            return model(prompt, *rest)
        work, _ = job(watched)
        return run(work, task, mode)

    def test_an_answer_that_goes_on(self):
        answer = self.stopped_at("Once upon", lambda *_: "there was a king.", Task("Tell me a story.", so_far="Once upon a time "))
        self.assertEqual((answer.text, answer.label.kind, answer.cut), ("Once upon a time there was a king.", "open", True))

    def test_the_wording_of_a_result(self):
        answer = self.stopped_at("These results are correct", program("answer = {'Total': sum(r['amount'] for r in rows)}", "You spent 1167."), Task("How much is it?", [("may.csv", SHOPS)]))
        self.assertEqual((answer.recipe, answer.text), ("table", "Total: 1167"), "the sum was there, only the sentence around it was missing")

    def test_a_list(self):
        def model(prompt, schema, temperature, seed):
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if "columns" in fields(schema):
                return {"columns": [{"name": "kind", "kind": "choice", "words": ["good", "bad"]}], "line_for_every_item": True, "whole_list": "counts"}
            if schema:
                return "bad" if "cold" in prompt.split("Item ")[1] else "good"
            return "\n".join(f"{n}: {v}" for n, v in re.findall(r"Item (\S+): kind = (\w+)", prompt)) or "Bad: 5"
        task = Task("Which reviews are bad?\n" + "\n".join(f"{i + 1}. The soup was {'cold' if i % 3 == 0 else 'fine'}, said {n}" for i, n in enumerate("Ana Ben Cid Dan Eva Fay Gus Hal Ion Jan Kim Leo Mia".split())))
        answer = self.stopped_at("Item 9:", model, task)
        self.assertEqual(len(answer.details[0]["rows"]), 8)
        self.assertIn("Only 8 of 13 items were done when it was stopped. Nothing was counted or added up.", answer.label.text)
        answer = self.stopped_at("code counted this", model, task)
        self.assertEqual(len(answer.details[0]["rows"]), 13)
        self.assertIn("\nbad: 5 (1, 4, 7, 10, 13)", answer.text, "all was read and counted")
        self.assertIn("1: bad\n2: good", answer.text)

    def test_questions(self):
        message = "Please answer:\n1. What is the capital of Peru?\n2. How long is a mile?\n3. Who wrote Faust?"
        answer = self.stopped_at("Question 3: Who", lambda prompt, schema, *_: ("A" if "A: a short answer to each" in prompt else "C") if schema else "an answer", Task(message), "careful")
        self.assertEqual((answer.recipe, answer.text, answer.label.kind), ("parts", "1. an answer\n2. an answer", "open"))
        self.assertIn("Only 2 of 3 questions were answered, because it was stopped.", answer.label.text)

    def test_a_long_text(self):
        text = "\n\n".join((f"Paragraph {i} is about the rent of {400 + i} euro, and it goes on for a while so that the text is long enough. " * 4).strip() for i in range(30))
        answer = self.stopped_at("This is the part to do now", lambda prompt, *_: prompt.split("This is the part to do now:\n<part>\n")[1].split("\n</part>")[0] if "This is the part" in prompt else "A",
                                 Task("Write this in simple words.", [("lease.txt", text)], goal="rewrite"), nth=3)
        self.assertEqual((answer.recipe, answer.label.kind, answer.text), ("rewrite", "open", text[:len(answer.text)]))
        self.assertRegex(answer.label.text, r"Only 2 of \d+ parts are done, because it was stopped\.")


@mock.patch.object(choose, "EACH_FROM", 5)
class Offers(unittest.TestCase):
    def test_the_first_five_keep_all_files(self):
        """A button of a long job must send along that the earlier files were meant as well."""
        def model(prompt, schema, temperature, seed):
            if "What has to be read" in prompt:
                return which(prompt, "all")
            if "loaded in Python" in prompt:
                return "NO"
            if words(schema) == ["A", "B"]:
                return "A" if "A: go through" in prompt else "B"
            if "columns" in fields(schema):
                return {"columns": [{"name": "kind", "kind": "choice", "words": ["food", "other"]}], "line_for_every_item": False, "whole_list": "counts"}
            return "food" if schema else "one pass"
        from manyhands.engine import Speed
        work, _ = job(model, speed=Speed(20.0, 2.0), allowed=False)
        with self.assertRaises(AskFirst) as caught:
            run(work, Task("Which are food?", [("june.csv", JUNE)], talk(("may.csv", SHOPS), "How much in May?", "1167"), at=4))
        self.assertTrue(caught.exception.offers)
        self.assertTrue(all(o.send.get("every_file") for o in caught.exception.offers), [o.send for o in caught.exception.offers])


if __name__ == "__main__":
    unittest.main()
