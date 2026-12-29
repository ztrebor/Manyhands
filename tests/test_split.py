"""Finding lists, questions, pieces and quotes. Wrong here means wrong everywhere after."""

import random
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import split  # noqa: E402
from tests.pace import SLOW  # noqa: E402

REVIEWS = ["Great phone, love it", "Battery died in a week", "Okay for the price", "Arrived broken", "Best purchase this year", "It works"]


class Lists(unittest.TestCase):
    def test_numbered(self):
        found = split.listing("Sort these reviews into good and bad:\n\n" + "\n".join(f"{i + 1}. {r}" for i, r in enumerate(REVIEWS)) + "\n\nThen tell me how many are bad.")
        self.assertEqual((found.kind, [i.name for i in found.items]), ("numbered", ["1", "2", "3", "4", "5", "6"]))
        self.assertEqual(found.items[3].text, "Arrived broken")
        self.assertIn("Sort these", found.before)
        self.assertEqual(found.after.strip(), "Then tell me how many are bad.")

    def test_number_styles_and_long_items(self):
        for style in ("{}) ", "({}) ", "#{} ", "{}: ", "{}. "):
            text = "Job\n" + "\n".join(style.format(i + 1) + r + "\n   second line" for i, r in enumerate(REVIEWS))
            found = split.listing(text)
            self.assertEqual(len(found.items), 6, style)
            self.assertEqual(found.items[5].text, "It works\n   second line", style)

    def test_bullets(self):
        found = split.listing("Which of these are fruit?\n- apple\n- hammer\n- pear\n- saw\nOne line each.")
        self.assertEqual([i.text for i in found.items], ["apple", "hammer", "pear", "saw"])
        self.assertEqual(found.after, "One line each.")

    def test_rows(self):
        table = "date;shop;total\n2026-01-02;Mega;12,50\n2026-01-03;Lidl;8,00\n2026-01-04;Kaufland;99,10\n2026-01-05;Profi;3,20"
        found = split.listing("How much did I spend?\n" + table)
        self.assertEqual((found.kind, found.header, len(found.items)), ("rows", "date;shop;total", 4))
        self.assertEqual(found.items[0].name, "2026-01-02")
        found = split.listing("| Name | City |\n|---|---|\n| Ana | Iasi |\n| Dan | Cluj |\n| Eva | Arad |\n| Ion | Deva |\n\nWho lives in Arad?")
        self.assertEqual((found.header, [i.name for i in found.items]), ("| Name | City |", ["Ana", "Dan", "Eva", "Ion"]))
        found = split.listing('Which are late?\n\nid,note\nA1,"late, but fine"\nA2,ok\nA3,"no, thanks"\nA4,fine')
        self.assertEqual([i.name for i in found.items], ["A1", "A2", "A3", "A4"])
        found = split.listing("Ana, 23, Iasi\nDan, 31, Cluj\nEva, 28, Arad\nIon, 40, Deva\nWho is the oldest?")
        self.assertEqual((found.kind, len(found.items)), ("rows", 4))
        found = split.listing("Label these:\nGreat phone, love it\nBad battery, sent back\nOkay, I guess\nBroken, sadly\nNice, very nice")
        self.assertEqual((found.kind, len(found.items)), ("lines", 5))

    def test_running_text_is_not_a_table(self):
        text = "\n".join("When we came home, tired and hungry, the lights were off, and nobody answered, not even the dog, which was odd." for _ in range(6))
        found = split.listing(text)
        self.assertTrue(found is None or found.kind != "rows")

    def test_blocks(self):
        receipts = "\n\n".join(f"Receipt R-{i}\nShop {i}\nTotal {i * 3},50 lei" for i in range(1, 9))
        found = split.listing("Make a table of these receipts.\n\n" + receipts + "\n\nWhat is the sum?")
        self.assertEqual((found.kind, len(found.items), found.items[2].name), ("blocks", 8, "R-3"))
        self.assertEqual(found.after, "What is the sum?")

    def test_files_and_lines(self):
        found = split.listing("Summarise each", [("a.txt", "one"), ("b.txt", "two")])
        self.assertEqual([i.name for i in found.items], ["a.txt", "b.txt"])
        found = split.listing("Translate:\ncat\ndog\nhouse\ntree\nwater")
        self.assertEqual([i.text for i in found.items], ["cat", "dog", "house", "tree", "water"])
        self.assertIsNone(split.listing("Hello, how are you?"))
        self.assertIsNone(split.listing(""))

    def test_nothing_is_lost(self):
        """Whatever the layout, every word of the list is in an item and the rest is around it."""
        pick = random.Random(5)
        for round_ in range(400):
            words = [f"w{round_}x{i}" for i in range(pick.randint(4, 25))]
            mark = pick.choice(["- ", "* ", "{n}. ", "{n}) ", "\u2022 "])
            body = "\n".join(mark.replace("{n}", str(i + 1)) + w for i, w in enumerate(words))
            gap = pick.choice(["\n", "\n\n"])
            found = split.listing("before" + gap + body + "\n\nafter")
            self.assertEqual([i.text for i in found.items], words)
            self.assertEqual((found.before.strip(), found.after.strip()), ("before", "after"))

    def test_what_is_no_list(self):
        """Lines are not always a list. Cutting these up would spoil them."""
        wrapped = ("Chiriasul se obliga sa plateasca chiria la timp si sa\npastreze locuinta in stare buna, iar la incetarea\ncontractului sa o predea in aceeasi stare in care a\n"
                   "primit-o, cu exceptia uzurii normale. Proprietarul se\nobliga sa asigure folosinta linistita a locuintei pe toata\ndurata contractului.")
        self.assertIsNone(split.listing("Tradu in engleza:\n" + wrapped))
        self.assertIsNone(split.listing("Cat e garantia?", [("contract.pdf", "CONTRACT\n\n" + wrapped + "\n\nChiria este de 450 euro.\n\nGarantia este de 900 euro.")]))
        self.assertIsNone(split.listing("De ce nu merge?\nfor i in range(10):\n    x = i * 2\n    print(x)\n    y = x + 1\n    print(y)\nprint(z)"))
        remark = "Cat am cheltuit in total?\n- Lidl 234,50\n- benzina 300\n- farmacie 60\n- chirie 1.850\n(de aici in jos sunt cheltuielile firmei, nu le pune)\n- laptop 4.500\n- masa client 210"
        self.assertIsNone(split.listing(remark))
        self.assertIsNone(split.listing("lapte\npaine\noua\nunt\nfaina"), "nobody said what to do with it")
        long = "Some words about my flat and the people in it. " * 30
        self.assertIsNone(split.listing(f"{long}\n\n- a cat\n- a dog\n- a bird\n- a fish\n- a cow\n\n{long}"))

    def test_continued_items_are_fine(self):
        text = "Sort them:\n1. The room was clean and the staff was very\nfriendly to us.\n2. Too loud\n3. Never again\n4. Good food\n5. Fine"
        self.assertEqual(len(split.listing(text).items), 5)

    def test_the_persons_own_line(self):
        amounts = "12.03 Lidl 234,50\n13.03 benzina 300\n14.03 chirie 1.850\n15.03 Mega 89,90\n16.03 farmacie 45"
        for text, order in ((f"Cat am cheltuit in total?\n{amounts}", "Cat am cheltuit in total?"), (f"{amounts}\naduna-le pe toate", "aduna-le pe toate"),
                            ("lapte\npaine\noua\nunt\nfaina\ntradu lista asta in engleza", "tradu lista asta in engleza"), ("tradu in engleza\nlapte\npaine\noua\nunt\nfaina", "tradu in engleza")):
            found = split.listing(text)
            self.assertEqual((found.instruction, len(found.items)), (order, 5), text)
            self.assertEqual(found.items[0].name, "1")

    def test_lists_typed_by_hand(self):
        """A number that is missing or stands there twice does not cost any items."""
        for numbers in ([1, 2, 3, 5, 6, 7, 8], [1, 2, 3, 3, 4, 5, 6], [0, 1, 2, 3, 4, 5, 7]):
            found = split.listing("Good or bad?\n\n" + "\n".join(f"{n}. thing {k}" for k, n in enumerate(numbers)))
            self.assertEqual([i.text for i in found.items], [f"thing {k}" for k in range(7)], numbers)
        two = "\n".join(f"{n}. first {n}" for n in range(1, 7)) + "\n\n" + "\n".join(f"{n}. second {n}" for n in range(1, 9))
        self.assertIsNone(split.listing("Count them, please.\n\n" + two), "two lists: nobody knows which one is meant")
        orders = "1. Say for each one whether it is urgent.\n2. Count the urgent ones.\n\n" + "\n".join(f"{n}. message {n}" for n in range(1, 13))
        self.assertEqual(len(split.listing(orders).items), 12)

    def test_what_is_moved_in_belongs_to_the_item_above(self):
        text = "Which of these take long?\n" + "\n".join(f"- job {k}\n    - tool {k}a\n    - tool {k}b" for k in range(6))
        found = split.listing(text)
        self.assertEqual((len(found.items), found.items[1].text), (6, "job 1\n    - tool 1a\n    - tool 1b"))
        text = "Sort them:\n" + "\n".join(f"{n}. job {n}\n   1. first\n   2. second" for n in range(1, 6))
        self.assertEqual([i.name for i in split.listing(text).items], ["1", "2", "3", "4", "5"])
        crooked = "Sort them:\n1. a\n   2. b\n   3. c\n   4. d\n   5. e"        # copied from another program
        self.assertEqual([i.text for i in split.listing(crooked).items], ["a", "b", "c", "d", "e"])

    def test_groups_with_headings(self):
        for mark in ("- ", "", "{n}. "):
            days = "\n\n".join(f"{day}:\n" + "\n".join(mark.replace("{n}", str(k + 1)) + f"{who} {k + 2} h" for k, who in enumerate(("Ana", "Dan", "Eva"))) for day in ("Monday", "Tuesday", "Friday"))
            found = split.listing(f"How many hours did each of them work?\n\n{days}\n\nThank you!")
            self.assertEqual([(i.group, i.text) for i in found.items][2:5], [("Monday", "Eva 4 h"), ("Tuesday", "Ana 2 h"), ("Tuesday", "Dan 3 h")], mark)
            self.assertEqual((len(found.items), found.before.strip(), found.after.strip()), (9, "How many hours did each of them work?", "Thank you!"), mark)
        unclear = "How many hours is that?\n\nMonday\nAna 2 h\nDan 3 h\nEva 1 h\n\nTuesday\nAna 2 h\nDan 3 h\nEva 1 h"
        self.assertIsNone(split.listing(unclear), "Monday could be an item")
        plain_groups = "How many hours is that?\n\nAna 2 h\nDan 3 h\nEva 1 h\n\nAna 2 h\nDan 3 h\nEva 1 h"
        self.assertEqual(len(split.listing(plain_groups).items), 6)

    def test_torn_tables(self):
        rows = [f"2026-01-{k:02d};shop {k};{k},50" for k in range(1, 21)]
        whole = split.listing("Total?", [("a.csv", "date;shop;total\n" + "\n".join(rows))])
        self.assertEqual((whole.kind, len(whole.items), whole.header), ("rows", 20, "date;shop;total"))
        torn = rows[:15] + ["2026-01-16;shop 16; the big one;16,50"] + rows[16:]
        found = split.listing("Total?", [("a.csv", "date;shop;total\n" + "\n".join(torn))])
        self.assertEqual((found.kind, len(found.items), found.header), ("lines", 20, "date;shop;total"))
        gaps = split.listing("Total?", [("a.csv", "date;shop;total\n\n" + "\n\n".join(rows))])
        self.assertEqual((gaps.kind, len(gaps.items)), ("rows", 20))

    def test_cells_between_dashes(self):
        text = "How much did I take in?\n\nfondue set - 11 - sold, but only for 9\nmirror - 17 - not sold\nchairs (4) - 40 - sold\nbread bin - 6 - not sold\nold radio - 21 - sold\n\nIncome: ..."
        found = split.listing(text)
        self.assertEqual((found.kind, len(found.items), found.mark), ("rows", 5, " - "))
        self.assertEqual(split.listing("Which day is best?\nMonday - rain\nTuesday - sun\nWednesday - fog\nThursday - snow\nFriday - wind").kind, "lines")

    def test_receipts_of_different_length(self):
        shops = [("CAFE", 3), ("GREEN CORNER", 1), ("PAPER & PEN", 4), ("HARDWARE", 2), ("BAKERY", 5), ("KIOSK", 1)]
        text = "\n\n".join(f"{shop}\nReceipt {4000 + k}\n" + "".join(f"thing {j}    {j},50\n" for j in range(n)) + f"TOTAL EUR   {k}9,70\nCASH" for k, (shop, n) in enumerate(shops))
        found = split.listing("Add up all my receipts.\n\nAll: <sum>", [("receipts.txt", text)])
        self.assertEqual((found.kind, len(found.items), found.left), ("blocks", 6, ""))
        found = split.listing(f"Add up all my receipts.\n\n{text}\n\nTotal: <sum>\nCash: <sum of the cash ones>")
        self.assertEqual((found.kind, len(found.items), found.after), ("blocks", 6, "Total: <sum>\nCash: <sum of the cash ones>"))

    def test_the_form_of_the_answer_is_no_item(self):
        things = "\n".join(["melon rind", "jam jar", "old newspaper", "yoghurt cup", "tea bag", "bottle"])
        for form in ("Paper: ?\nGlass: ?\nPlastic: ?", "Paper: ...\nGlass: ...", "Paper: <number>\nGlass: <number>", "Paper: x\nGlass: x\nPlastic: x (all together)", "Paper: ... things\nGlass: ... things"):
            for gap in ("\n", "\n\n"):
                found = split.listing(f"How many go into each bin?\n\n{things}{gap}{form}")
                self.assertEqual((len(found.items), found.after.strip()), (6, form), form)

    def test_lines_of_the_file_that_are_no_items(self):
        text = "Our garage sale, 12 May\n\n" + "\n".join(f"{n}. thing {n}" for n in range(1, 13)) + "\n\nThe lamp was a present."
        found = split.listing("Sort them", [("sale.txt", text)])
        self.assertEqual(len(found.items), 12)
        self.assertEqual(found.rest, ['These lines were not taken for items: "Our garage sale, 12 May"; "The lamp was a present.".'])

    def test_questions_for_somebody_else(self):
        mail = ("Buna Maria,\n\nAi primit oferta? Cand putem semna?\nMai e valabil pretul de 12.500 lei?\n\nAs vrea sa stiu si cine se ocupa de transport?\n\nMultumesc,\nAndrei\n\n"
                "Scrie-i un raspuns scurt si politicos: da, semnam marti, transportul il facem noi.")
        self.assertIsNone(split.questions(mail))
        self.assertIsNone(split.questions("Rezuma-mi lista intr-o fraza:\n1. Suna la banca\n2. Unde e factura de la Enel?\n3. Plateste chiria\n4. Cumpara lapte"))
        self.assertEqual(len(split.questions("Mihai a plecat la 8 si a ajuns la 11.\nCat a durat drumul?\nCu ce viteza a mers daca sunt 240 km?").items), 2)

    def test_questions(self):
        found = split.questions("Hi!\n1. What is the capital of France?\n2. How much is 3 + 4?\n3. Give the opposite of cold.\nAnswer as 1: ...")
        self.assertEqual(len(found.items), 3)
        found = split.questions("Who wrote it?\nWhen was it printed?\n\nPlease be short.")
        self.assertEqual([i.name for i in found.items], ["1", "2"])
        self.assertIsNone(split.questions("What is the capital of France?"))
        # Points that ask nothing themselves are not lost: all of the list, or one plain pass for the whole message.
        found = split.questions("Can you help me?\n\n1. Capital of Portugal\n2. 15% of 260\n3. The opposite of \"expensive\"\n4. How many legs does a spider have?\n5. What is a doctor for teeth called?")
        self.assertEqual([i.name for i in found.items], list("12345"))
        found = split.questions("four things pls\n\n- capital of Hungary?\n- 25% of 480?\n- what is the meat from a pig called?\n- write the number 40 in words")
        self.assertEqual(found.items[3].text, "write the number 40 in words")
        self.assertIsNone(split.questions("Which one is cheaper?\nA: 3 for 10 euros\nB: 5 for 16 euros\nHow much do I save?"))
        self.assertIsNone(split.questions("What is the capital of Hungary?\nWrite the number 40 in words.\nHow much is 3 + 4?"))

    def test_questions_in_one_paragraph(self):
        text = "Which is the largest planet? What is the past tense of \"bring\"? What is 1000 minus 387? What do bees make?"
        found = split.questions(f"For our quiz evening.\n\n{text}\n\nPlease number your answers 1 to 4.")
        self.assertEqual([i.text for i in found.items], ["Which is the largest planet?", "What is the past tense of \"bring\"?", "What is 1000 minus 387?", "What do bees make?"])
        self.assertEqual((found.before.strip(), found.after.strip()), ("For our quiz evening.", "Please number your answers 1 to 4."))
        self.assertEqual(len(split.questions(text).items), 4)
        for other in ("Are you well? And your son?", text + "\n\nAnd which of these is the hardest?", text + " Answer as a poem.",
                      "Hi. I saw your ad. Is it new? It looks good. Does it work? I would come. Is Friday fine?"):
            self.assertIsNone(split.questions(other), other)
        self.assertIsNone(split.questions("1. Peel the potatoes.\n2. Boil them.\n3. Mash them."))


class OwnWords(unittest.TestCase):
    """What does the person want, and what is only the text that was pasted with it?"""
    TEXT = "RENTAL CONTRACT\n\n" + "\n\n".join(f"{n}. Clause {n}. The tenant does this and the landlord does that, as is usual." for n in range(1, 30))

    def test_question_and_form_below_the_text(self):
        question, form = "This is my contract. How long is the notice?", "Please end with:\nNotice: <months>"
        for dashes in ("", "---\n", "* * *\n", "==========\n\n"):
            for some in ((question,), (question, form), (question, form, "Write no more than that.")):
                message = self.TEXT + "\n\n" + dashes + "\n\n".join(some)
                said, spots = split.question_in(message)
                self.assertEqual(said, "\n\n".join(some))
                self.assertNotIn("Clause", "".join(message[a:b] for a, b in spots))
                self.assertIn(question, "".join(message[a:b] for a, b in spots))

    def test_question_above_the_text(self):
        for form in ("", "\n\nNotice: ...", "\n\nEnd with the line \"Notice: ...\""):
            said, spots = split.question_in("How long is the notice?" + form + "\n\n" + self.TEXT)
            self.assertEqual(said, "How long is the notice?" + form)
        said, _ = split.question_in("How long is the notice?\n\n" + self.TEXT + "\n\nNotice: <months>")
        self.assertEqual(said, "How long is the notice?\n\n[here stands the long text]\n\nNotice: <months>")

    def test_questions_of_the_text_itself(self):
        letter = self.TEXT + "\n\nDo you have any questions? Call me under 0722 000 111.\n\nKind regards\n\nMaria"
        message = "What does Maria want from me?\n\n" + letter
        said, spots = split.question_in(message)
        self.assertEqual((said, [message[a:b] for a, b in spots]), ("What does Maria want from me?", ["What does Maria want from me?"]))

    def test_when_nothing_shows_it(self):
        message = "Please translate this into English.\n\n" + self.TEXT
        self.assertEqual(split.question_in(message)[1], [])
        self.assertIn("[here stands the long text]", split.question_in(message)[0])
        self.assertEqual(split.question_in(message, lambda first, last: 0)[0], "Please translate this into English.")
        self.assertEqual(split.question_in(message, lambda first, last: None)[1], [])
        turned = self.TEXT + "\n\nPlease translate this into English."
        self.assertEqual(split.question_in(turned, lambda first, last: 1)[0], "Please translate this into English.")

    def test_short_and_odd_messages(self):
        for text in ("", "Hello", "One\nTwo", "a\n\nb\n\nc", "---\n\n---", "word " * 3000, "---\nx\n---\ny\n---\nz\n---"):
            said, spots = split.question_in(text)
            self.assertTrue(all(0 <= a < b <= len(text) for a, b in spots), text[:20])
            self.assertTrue(said or not text.strip(" -\n"), text[:20])


class Pieces(unittest.TestCase):
    def test_cover_everything(self):
        pick = random.Random(3)
        for _ in range(300):
            text = "".join(pick.choice(["word ", "Long-sentence-without-space" * 9, ". ", "\n", "\n\n", "# Title\n", "3.2 Rent\n", "x"]) for _ in range(pick.randint(1, 300)))
            size = pick.choice([200, 500, 3000])
            found = split.pieces(text, size)
            self.assertEqual("".join(text[p.start:p.end] for p in found), text)
            self.assertTrue(all(p.end - p.start <= size for p in found))

    def test_titles(self):
        text = "# Contract\n\n## 1 Rent\n\n" + "The rent is due. " * 30 + "\n\n## 2 Pets\n\n" + "Pets are fine. " * 30
        found = split.pieces(text, 600)
        self.assertEqual(found[0].title, "Contract")
        self.assertTrue(any(p.title == "Contract > 2 Pets" for p in found), [p.title for p in found])

    def test_headings_at_each_place(self):
        text = "# Anexa 1 Apartament\n\nPlata in 5 zile.\n\n# Anexa 2 Garaj\n\nPlata in 5 zile.\n\nOn Mon, 11 Mar 2024 at 12:40, Dan wrote:\nEu nu pot marti.\n\n[10:03] Ana: vin\n3.2 Penalties\nNone."
        heads = split.headings(text)
        self.assertEqual(split.title_at(heads, 0), "Anexa 1 Apartament")
        self.assertEqual(split.title_at(heads, text.rindex("Plata")), "Anexa 2 Garaj")
        self.assertIn("11 Mar 2024", split.title_at(heads, text.index("Eu nu pot")))
        self.assertEqual(split.title_at(heads, text.index("None.")), "Anexa 2 Garaj > 3.2 Penalties")
        self.assertEqual(split.title_at([], 5), "")

    def test_speed(self):
        text = ("The committee met on Tuesday and decided nothing. " * 12 + "\n\n") * 700
        start = time.monotonic()
        found = split.pieces(text, 4000)
        order = split.rank([text[p.start:p.end] for p in found], "when did the committee meet?")
        self.assertLess(time.monotonic() - start, 2 * SLOW)
        self.assertEqual(len(order), len(found))


class Search(unittest.TestCase):
    def test_rank(self):
        texts = ["The garden has roses.", "The rent is 450 euro per month.", "Dogs are allowed.", "Invoices are paid within 30 days."]
        self.assertEqual(split.rank(texts, "How much rent do I pay monthly?")[0][0], 1)
        self.assertEqual(split.rank(texts, "invoice payment")[0][0], 3)
        self.assertEqual(split.rank(["Chiria este 450 de euro.", "C\u00e2inii sunt accepta\u021bi."], "Am voie cu c\u00e2inele?")[0][0], 1)
        self.assertEqual(split.rank(["a"], "")[0], (0, 0.0))

    def test_exact_quotes(self):
        source = split.Source('The tenant pays 450 euro.\nPets are \u201cnot allowed\u201d in  the\nhall \u2013 ever. **Bold** words. 15 lei. \u015ei \u021bara.')
        for quote in ("the tenant pays 450 euro", "Pets are \"not allowed\" in the hall - ever.", "bold words", "15 lei", "\u0219i \u021bara"):
            found = source.find(quote)
            self.assertIsNotNone(found, quote)
            self.assertTrue(found[2])
        start, end, _ = source.find('pets are "NOT allowed" in the hall')
        self.assertEqual(source.text[start:end], "Pets are \u201cnot allowed\u201d in  the\nhall")
        for quote in ("5 lei", "45 euro", "", ".", "the landlord pays 450 euro"):
            self.assertIsNone(source.find(quote), quote)

    def test_every_place(self):
        text = "\n\n".join(f"Ziua {i}. Ana a pl\u0103tit factura. Dan a plecat." for i in range(40))
        places = split.Source(text).everywhere("Ana a pl\u0103tit factura.")
        self.assertEqual(len(places), 40)
        self.assertTrue(all(text[a:b] == "Ana a pl\u0103tit factura" for a, b in places))
        self.assertEqual(split.Source(text).everywhere("nothing like it"), [])
        self.assertEqual(split.Source(text).everywhere(""), [])

    def test_near_quotes(self):
        text = "Intro words here. The deposit of 900 euro is returned within 30 days after the flat has been handed over. The end."
        source = split.Source(text)
        found = source.find("The deposit of 900 euro is returned within 30 days after the flat was handed over")
        self.assertIsNotNone(found)
        self.assertFalse(found[2])
        self.assertIn("has been handed over", text[found[0]:found[1]])
        self.assertIsNone(source.find("The deposit of 800 euro is returned within 30 days after the flat has been handed over"))
        self.assertIsNone(source.find("The deposit of 900 euro is not returned within 30 days after the flat has been handed over"))
        self.assertIsNone(source.find("A completely different sentence about the weather in the mountains in winter"))

    def test_quote_search_is_quick(self):
        source = split.Source("The meeting on 12 May 2024 was about the roof and the money for the roof. " * 4000)
        start = time.monotonic()
        source.find("The meeting on 12 May 2024 was about a roof and the money for a roof and the garden")
        self.assertLess(time.monotonic() - start, 1.5 * SLOW)

    def test_numbers(self):
        self.assertEqual(split.count_numbers("3 apples, 4.5 kg and x2"), 2)


if __name__ == "__main__":
    unittest.main()
