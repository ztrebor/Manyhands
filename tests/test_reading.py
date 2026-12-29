"""What code reads out of lists by itself, and what it does with the programs that a model writes over them."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import calc, split  # noqa: E402
from manyhands.recipes.calculate import run_program  # noqa: E402
from manyhands.recipes.table import NeedsJudgement, block_fields, clock, names_in, over_rows, table_of, tables  # noqa: E402
from manyhands.recipes.base import Task  # noqa: E402
from manyhands.work import OutOfTime  # noqa: E402
from tests.scripted import job  # noqa: E402


def blocks(*texts):
    return split.Listing("blocks", [split.Item(str(n), t) for n, t in enumerate(texts, 1)])


class Fields(unittest.TestCase):
    def test_receipts(self):
        ends = [("CARD", "19.70"), ("CASH", "4.08"), ("CARD", "7.90"), ("CASH", "10.52"), ("CARD", "8.10")]
        rows, notes = block_fields(blocks(*(f"SHOP {'ABCDE'[n]}\nReceipt {4295 + n}   0{n + 1}/03/2024 15:41\nThing 1.00\nTOTAL EUR      {total}\n{paid}" for n, (paid, total) in enumerate(ends))))
        self.assertEqual(rows[1], {"receipt": 4296, "total_eur": 4.08, "last_line": "CASH"})
        self.assertEqual((round(sum(r["total_eur"] for r in rows), 2), notes), (50.3, []))

    def test_totals_that_look_like_days(self):
        rows, _ = block_fields(blocks(*(f"Total: {t}\nThanks" for t in ("2.09", "4.08", "7.10", "1.12", "3.05"))))
        self.assertEqual([r["total"] for r in rows], [2.09, 4.08, 7.1, 1.12, 3.05])

    def test_heads_of_mails(self):
        rows, _ = block_fields(blocks(*(f"From: {who}\nDate: {n} October 2024\nTo: me\n\nHello, {n} jars please." for n, who in enumerate(("Ana", "Bo", "Cid", "Dan", "Eva"), 1))))
        self.assertEqual(rows[2], {"from": "Cid", "date": "2024-10-03"})

    def test_a_name_that_stands_twice(self):
        rows, notes = block_fields(blocks(*(f"Suma: {n},50\nx\nSuma: {n + 1},50" for n in range(10, 15))))
        self.assertEqual(rows[0], {"suma": 11.5})
        self.assertIn("suma stands more than once", notes[0])

    def test_a_telephone_number_is_no_amount(self):
        rows, _ = block_fields(blocks(*(f"Name: {who}\nTel: 0744 555 12{n}" for n, who in enumerate(("Ana", "Bo", "Cid", "Dan", "Eva")))))
        self.assertEqual(rows[0], {"name": "Ana", "tel": "0744 555 120"})

    @staticmethod
    def field(name, *values):
        """One field of forms with these values: (its cells, its units, the notes)."""
        rows, notes = block_fields(blocks(*(f"Order {n}\nName: {'ABCDEFGHIJKLMNOPQRST'[n]}\n{name}: {v}\nThanks" for n, v in enumerate(values))))
        key = name.lower()
        return [r[key] for r in rows], [r.get(f"{key}_unit") for r in rows], " ".join(notes)

    def test_minus(self):
        cells, _, notes = self.field("Total", "12.50", "(3.20)", "- 3.20", "3.20-", "- \u20ac3.20", "-\u20ac1.20", "\u20ac-1.99")
        self.assertEqual(cells, [12.5, -3.2, -3.2, -3.2, -3.2, -1.2, -1.99])
        self.assertIn("in brackets were read as minus", notes)

    def test_words_behind_a_number_are_not_lost(self):
        for values in (("12 Oak Street", "14 Elm Street", "3 High Road", "5 Oak Street", "6 Oak Street"), ("12A", "12B", "14A", "15A", "16C"), ("10x20", "10x30", "11x2", "4x5", "6x7"),
                       ("3 days", "2 weeks", "1 month", "4 days", "5 days"), ("50.00 CR", "20.00 DR", "5.00 CR", "6.00 CR", "7.00 DR"), ("50 TRY", "20 EUR", "35 BRL", "70 TRY", "12 EUR"),
                       ("3.5. - 5.5.2024", "6.5. - 9.5.2024", "1.6. - 5.6.2024", "2.6. - 5.6.2024", "3.6. - 5.6.2024")):
            self.assertEqual(self.field("Field", *values)[0], list(values))
        cells, _, notes = self.field("Price", "12.50 (cancelled)", "3.50", "4.50", "5.50", "6.50")
        self.assertEqual(cells[:2], ["12.50 (cancelled)", "3.50"])
        self.assertIn("price was left as text and not added up, because not every entry has one clear amount there: 12.50 (cancelled).", notes)

    def test_units_of_fields(self):
        meter = ("1.250", "2.300", "1.900", "3.100", "1.875")
        for unit, said in (("m3", "m\u00b3"), ("m\u00b3", "m\u00b3"), ("miles", "miles")):
            self.assertEqual(self.field("Water", *(f"{v} {unit}" for v in meter))[:2], ([1.25, 2.3, 1.9, 3.1, 1.875], [said] * 5))
        cells, units, notes = self.field("Paid", "50 USD", "20.50 EUR", "35 USD", "70 EUR", "12 EUR")
        self.assertEqual((cells[1], units[:2]), (20.5, ["$", "euro"]))
        self.assertIn("paid has different units ($, euro), and nothing was converted.", notes)

    def test_a_total_that_is_missing_or_a_word(self):
        rows, notes = block_fields(blocks(*(f"Name: {'ABCDEFGHIJKL'[n]}\nTotal{' due' if n == 4 else ''}: {n + 10}.50" for n in range(12))))
        self.assertEqual((rows[4]["total"], notes), (None, ["No total was found in 1 of the entries: 5."]))
        cells, _, notes = self.field("Total", "10.50", "11.50", "free", "12.50", "13.50")
        self.assertEqual(cells, [10.5, 11.5, None, 12.5, 13.5])
        self.assertIn("no number in total but free", notes)

    def test_the_first_sender_and_the_last_amount(self):
        mails = [f"From: {who}\nDate: {n} October 2024\n\nHello, {n} jars please." for n, who in enumerate(("Ana", "Bo", "Cid", "Dan", "Eva"), 1)]
        mails[2] += "\n\n> From: Zoe\n> Date: 1 May 2020\n> 9 chairs"
        rows, notes = block_fields(blocks(*mails))
        self.assertEqual(rows[2], {"from": "Cid", "date": "2024-10-03"})
        self.assertIn("from stands more than once in some of the entries. The first one was taken.", notes)
        rows, _ = block_fields(blocks(*(f"Order {n}\nTotal: {n}.40\nDelivery: 0.9{n}\nTotal: saved 0.10" for n in range(5))))
        self.assertEqual(rows[3]["total"], 3.4)

    def test_times(self):
        self.assertEqual(self.field("Time", "8:05", "9:05", "10:05", "11:05", "13:05")[0][:3], ["08:05", "09:05", "10:05"])
        self.assertEqual(clock(["8:05 AM", "12:10 am", "12:30 PM", "1:05 p.m."]), ["08:05", "00:10", "12:30", "13:05"])
        for cells in (["8:05 AM", "1:05"], ["13:05 PM", "1:05 PM"]):
            self.assertIsNone(clock(cells), "nobody knows")

    def test_nothing_useful(self):
        self.assertEqual(block_fields(blocks(*(f"Message {n}\nThank you, it came on day {n}." for n in range(211, 217)))), ([], []))
        self.assertEqual(block_fields(blocks("Total: 1.50", "Total: 2.50")), ([], []))


class Logs(unittest.TestCase):
    LOG = [f"2024-02-03 0{n % 9}:12:1{n % 7} {('boiler', 'gate')[n % 2]} {('INFO', 'ERROR', 'INFO')[n % 3]} text of its own {n}" for n in range(15)]

    def test_a_log_is_a_table(self):
        table = table_of(split.listing("How many errors?\n\n" + "\n".join(self.LOG)))
        self.assertEqual(table.rows[1], {"date": "2024-02-03", "time": "01:12:11", "word_1": "gate", "word_2": "ERROR", "text": "gate ERROR text of its own 1"})
        self.assertIn("were read as columns", table.notes[0])

    def test_morning_and_afternoon(self):
        lines = [f"{h:02}:{m:02} {half} {kind} pump message" for h, m, half, kind in ((9, 5, "AM", "INFO"), (10, 2, "AM", "ERROR"), (11, 30, "AM", "INFO"), (12, 5, "PM", "INFO"), (1, 10, "PM", "ERROR"),
                                                                                     (2, 15, "PM", "INFO"), (3, 20, "PM", "ERROR"), (4, 0, "PM", "INFO"))]
        rows = table_of(split.listing("When was the first error?\n\n" + "\n".join(lines))).rows
        self.assertEqual(min(r["time"] for r in rows if r["word_1"] == "ERROR"), "10:02")
        self.assertEqual(rows[4]["time"], "13:10")

    def test_the_first_words_stay_in_the_text(self):
        lines = ["08:15 No heating in flat 3", "09:30 The heating works again", "10:10 No water", "11:00 The lift is stuck"] * 2
        table = table_of(split.Listing("lines", [split.Item(str(n), t) for n, t in enumerate(lines)]))
        self.assertEqual(table.rows[0]["text"], "No heating in flat 3")

    def test_other_lines_are_none(self):
        for lines in ([f"Flat {n}: the lamp is broken since {n} days, please come" for n in range(10, 22)], [f"5/5 {('Great', 'Bad')[n % 2]} hotel, came again" for n in range(12)],
                       [f"{n} June: rain all day, about {n} degrees" for n in range(10, 22)], self.LOG[:5]):
            self.assertIsNone(table_of(split.Listing("lines", [split.Item(str(n), t) for n, t in enumerate(lines)])), lines[0])


class Slips(unittest.TestCase):
    @staticmethod
    def slip(n, *lines):
        return f"slip{n}.txt", f"DELIVERY SLIP\n{n} September 2024\nDriver: {'Hill' if n % 2 else 'Costa'}\n\n" + "\n".join(lines) + "\n\nSigned: kitchen\n"

    def test_entries_of_several_files(self):
        files = [self.slip(2, "Carrots - 8 crates", "4 crates of apples", "Onions - 17 crates"), self.slip(3, "potatoes: 15 crates", "Apples - 7 crates", "Carrots - 2 crates"),
                 self.slip(4, "Onions - 4 crates", "5 crates of carrots", "apples: 18 crates", "Onions - 1 crates")]
        found = split.listing("How many crates?\n\nCarrots: <crates>\nPotatoes: <crates>\nOnions: <crates>\nApples: <crates>", files)
        self.assertEqual((found.kind, len(found.items), found.items[3].group), ("lines", 10, "slip3.txt, 3 September 2024"))
        self.assertIn("Driver: Hill", found.left)
        self.assertEqual(sum(r["amount"] for r in table_of(found).rows), 81)

    def test_what_comes_in_every_file_is_still_an_entry(self):
        files = [self.slip(2, "Milk - 5 crates", "Carrots - 8 crates", "Apples - 4 crates", "Leeks - 7 crates"), self.slip(3, "Milk - 9 crates", "Onions - 3 crates", "Kale - 14 crates", "Peas - 7 crates"),
                 self.slip(4, "Beans - 5 crates", "Milk - 3 crates", "Pears - 2 crates", "Carrots - 9 crates")]
        found = split.listing("How many crates came in all?", files)
        self.assertEqual(sum(r["amount"] for r in table_of(found).rows), 76)
        self.assertNotIn("Milk", found.left)

    def test_one_receipt_in_each_file_stays_whole(self):
        files = [(f"{n}.txt", f"CORNER SHOP\nInvoice {n}\n\nbread {n}.50\ntea 3.{n}\n\nTOTAL {n + 9}.00\nThank you") for n in (8, 9, 10, 11, 12)]
        self.assertEqual(split.listing("What did I pay?", files).kind, "files")

    def test_mails_stay_whole(self):
        files = [(f"{n}.txt", f"From: Ana{n}\n\nHello,\nplease send {n} jars.\nBest wishes\nAna") for n in range(5)]
        self.assertEqual(split.listing("How many jars?", files).kind, "files")


class Names(unittest.TestCase):
    MESSAGE = "Who paid what?\n\nJonas: <sum>\nLea: <sum>\nMost: <name>\n\n"
    LINES = "Jonas paid soap - 3,55 \u20ac\nCoffee (Lea) - 11,50 \u20ac\nLea: pizza - 9,00 \u20ac\nBread (Jonas) - 4,20 \u20ac\nJonas paid tea - 2,10 \u20ac"

    def test_exactly_one(self):
        found = split.Listing("lines", [split.Item("1", t) for t in ("Lea and Jonas", "for JONAS", "Leander", "Lea: tea")])
        self.assertEqual(names_in(found, ["Jonas", "Lea"]), [None, "Jonas", None, "Lea"])

    def test_the_table_gets_a_column(self):
        def model(prompt, schema, temperature, seed):
            if "rows is a list of" in prompt:
                self.assertIn('- who_or_what: text, one of: "Jonas", "Lea" (the name found in the row)', prompt)
                return 'd = {}\nfor r in rows:\n    d[r["who_or_what"]] = d.get(r["who_or_what"], 0) + r["amount"]\nanswer = d'
            return "Jonas: 9,85\nLea: 20,50"
        found = split.listing(self.MESSAGE + self.LINES)
        answer = tables(job(model)[0], Task(self.MESSAGE + self.LINES), found, table_of(found))
        self.assertEqual(answer.text, "Jonas: 9,85\nLea: 20,50")
        self.assertIn("was found by the name in it", answer.label.text)

    def test_not_when_a_column_says_it(self):
        text = "Sums?\n\nJonas: <sum>\nLea: <sum>\n\nwho;amount\nJonas;3\nLea;4\nJonas;5\nLea;7"
        found = split.listing(text)

        def model(prompt, *_):
            self.assertNotIn("who_or_what", prompt)
            return "answer = sum(r['amount'] for r in rows)" if "rows is a list of" in prompt else "19"
        self.assertEqual(tables(job(model)[0], Task(text), found, table_of(found)).text, "19")


class Programs(unittest.TestCase):
    TEXT = "loan;who;back\n1;Bo;2024-02-08\n2;Ida;2024-02-09\n3;Bo;\n4;Bo;\n5;Ida;2024-02-11"

    def work(self, *programs, text=TEXT, order="How many are out?", refuse=True):
        said = iter(programs)
        work, client = job(lambda *_: next(said))
        found = split.listing(order, [("a.csv", text)])
        return over_rows(work, order, table_of(found), may_refuse=refuse), client

    def test_an_empty_cell_is_none(self):
        done, client = self.work('out = [r for r in rows if r["back"] is None]\nanswer = {"Out": len(out), "Who": out[0]["who"]}')
        self.assertEqual(done.results, {"Out": 2, "Who": "Bo"})
        self.assertIn("None in 2 of 5 rows", client.asked[0])
        self.assertIn('"back": null', client.asked[0])
        done, _ = self.work("answer = sorted(rows, key=lambda r: -r['loan'])")
        self.assertEqual(done.rows[1], {"loan": 4, "who": "Bo", "back": ""})

    def test_rows_inside_a_result_become_words(self):
        shop = "thing;price\nmirror;17\nguitar;59\nkettle;5\nsledge;19"
        done, _ = self.work('left = [r for r in rows if r["price"] > 10]\nanswer = {"Left": left, "Dearest": max(left, key=lambda r: r["price"])}', text=shop)
        self.assertEqual(done.results, {"Left": "3 (mirror, guitar, sledge)", "Dearest": "guitar"})
        done, _ = self.work('left = [r for r in rows if r["price"] > 10]\nanswer = {"rows": left, "Left": len(left)}', text=shop)
        self.assertEqual((len(done.rows), done.results), (3, {"Left": 3}))

    def test_a_strange_result_gets_a_second_attempt(self):
        good = 'answer = {"Bo": 3, "Ida": 2}'.replace("3", 'len([r for r in rows if r["who"] == "Bo"])')
        done, client = self.work('answer = {"Bo": 0 * len(rows), "Ida": 0}', good)
        self.assertEqual((done.results["Bo"], done.doubt, len(client.asked)), (3, "", 2))
        self.assertIn("Bo, Ida: the result is 0", client.asked[1])
        odd = 'answer = {"Out": len(rows), "Who": None}'
        for second in (odd, "answer = nothing"):             # the first result stays, with a doubt
            done, _ = self.work(odd, second)
            self.assertEqual((done.results, done.doubt), ({"Out": 5, "Who": None}, "Who: the result is None"))

    def test_mistakes_without_an_error(self):
        for program, slip in (("answer = [r for r in rows if r == 1 and r or r]", "stronger"), ("answer = [r for r in rows if (r == 1 and r) or r]", ""), ("answer = [r for r in rows if (r == '\u0219' and r or r)]", "stronger"),
                              ("n = 0\nanswer = {'a': n}\nfor r in rows:\n    n += 1", "before the loop"), ("n = 0\nfor r in rows:\n    n += 1\nanswer = n", ""), ("answer = {}\nfor r in rows:\n    answer[r] = 1", "")):
            (self.assertIn if slip else self.assertEqual)(slip, calc.slip_in(program), program)

    def test_sorting_by_meaning_needs_judgement(self):
        text = "nr;thing\n" + "\n".join(f"{n};{t}" for n, t in enumerate("ring doll sock phone scarf ball necklace glove tablet robot shirt charger teddy hat".split(), 1))
        order = "Sort them. Toys: ... Clothes: ..."
        for program in ('answer = len([r for r in rows if r["thing"] in ("doll", "ball")])', 'answer = len([r for r in rows if "toy" in r["thing"] or "clothes" in r["thing"]])'):
            with self.assertRaises(NeedsJudgement):
                self.work(program, text=text, order=order)
        self.work('answer = len([r for r in rows if r["thing"] in ("doll", "ball")])', text=text, order="How many are a doll or a ball?")
        self.work('answer = len([r for r in rows if r["thing"] in ("doll", "ball")])', text=text, order=order, refuse=False)

    def test_a_program_that_is_too_long(self):
        for given, times in ((None, 1), ({"rows": [1]}, 2)):
            work, client = job(lambda *_: "\n".join(f"item_{n * n} = {n * 37 % 101}" for n in range(300)))
            with self.assertRaises(calc.CalcError):
                run_program(work, [{"role": "user", "content": "x"}], "program", given)
            self.assertEqual(len(client.asked), times)

    def test_time_ends_before_the_second_attempt(self):
        def model(prompt, *_):
            if "did not work" in prompt:
                raise OutOfTime()
            return "answer = {'a': None, 'b': 2}"

        def judge(program, value):
            raise calc.CalcError("no")
        self.assertEqual(run_program(job(model)[0], [{"role": "user", "content": "x"}], "program", judge=judge)[1], {"a": None, "b": 2})


if __name__ == "__main__":
    unittest.main()
