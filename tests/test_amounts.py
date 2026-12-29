"""Numbers as people write them. A wrong reading here makes every sum wrong."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands.amounts import (amounts, counted, day_there, days, find_dates, hide_days, meanings, month_of, names_apart, number_words, point_of,  # noqa: E402
                               same, value_of, whole_numbers, write)


class Numbers(unittest.TestCase):
    def test_everyday_texts(self):
        for text, wanted in (
                ("Lidl 234,50\nbenzina 300\nchirie 1.850\nTOTAL 2.384,50", [234.5, 300, 1850, 2384.5]),
                ("Daca imprumut 50.000 lei pe 5 ani cu 9% dobanda, cat platesc pe luna?", [50000, 5, 9]),
                ("Paid $1,234.50 and 12.5% tax on 3 items", [1234.5, 12.5, 3]),
                ("Loan of 50,000 for 5 years", [50000, 5]),
                ("12.03.2024 Lidl 45,90\n13.03.2024 Mega 12,00", [45.9, 12]),
                ("1 234,50 lei + 2 000 lei", [1234.5, 2000]),
                ("pi is 3.142", [3.142]),
                ("Total 1.234.567 lei", [1234567]),
                ("0,75 l lapte, 1,5 kg cartofi, 2 oua", [0.75, 1.5, 2]),
                ("CHF 1'250.40 and 99.95", [1250.4, 99.95]),
                ("intalnire la 14:30, 3 persoane, 45,5 lei", [3, 45.5]),
                ("ianuarie 1.850, februarie 1.850, martie 2.100", [1850, 1850, 2100]),
                ("Pretul de 2.000 lei scade cu 7,5%", [2000, 7.5]),
                ("0.125 of 8", [0.125, 8]),
                ("12.03 Lidl 234,50\n13.03 benzina 300", [234.5, 300]),
                ("INV-204 is open, minus \u22124 or -7.5", [-4, -7.5]),
                ("on 2024-03-12 at 8:15 pm we were 4", [4]),
                ("ref A12 and B-7, 9 pcs", [9]),
                ("a rate of 12.5 and a price of 1.850 lei", [12.5, 1850]),
                ("Rent 1 420 RON, food 380 RON, 1 200,50 z\u0142 and 12 500 K\u010d and 3 000 Ft and 2 500 kr", [1420, 380, 1200.5, 12500, 3000, 2500]),
                ("Stuhl 1.299,- und Lampe 49,-- Euro", [1299, 49]),
                ("2k for the car, 1.5k rent, 12K km", [2000, 1500, 12000]),
                ("1\u00bd cups, 2 \u00bc cups and \u00be spoon", [1.5, 2.25, 0.75]),
                ("parcel 340434123456780143", [340434123456780143]),
                ("1,00,000 rupees or 12,34,567.50", [100000, 1234567.5]),
                ("no numbers", [])):
            self.assertEqual([a.value for a in amounts(text)], wanted, text)

    def test_units(self):
        self.assertEqual([(a.value, a.unit) for a in amounts("45 lei, 20 EUR, \u20ac30, 500 g, 12%, 3 mere, $5, 2 RON")],
                         [(45, "lei"), (20, "euro"), (30, "euro"), (500, "g"), (12, "%"), (3, ""), (5, "$"), (2, "lei")])

    def test_minus(self):
        for text, wanted in (("Fuel -$64.90 and -$1,450.00", [-64.9, -1450]), ("-\u20ac12,50", [-12.5]), ("USD -5", [-5]), ("-650,00 \u20ac", [-650]), ("\u2212212.35", [-212.35]),
                             ("Shoes - $80.00", [80]), ("Shoes \u2013 80", [80]), ("10-12 pages", [10, 12]), ("the years 1990\u20131995", [1990, 1995])):
            self.assertEqual([a.value for a in amounts(text)], wanted, text)

    def test_a_name_with_a_number_in_front_of_the_amount(self):
        text = "Ap 1 245 lei\nAp 2 310 lei\nAp 3 198 lei"
        self.assertEqual([a.value for a in amounts(text)], [1, 245, 2, 310, 3, 198])
        self.assertEqual(len(names_apart(text)), len(text))
        self.assertEqual([a.value for a in amounts("Rent 1 245 lei\nCar 2 310 lei\nFood 3 198 lei")], [1245, 2310, 3198])

    def test_dates(self):
        for text, wanted in (("on 12.03.2024", {(2024, 3, 12)}), ("03/04/2026", {(2026, 4, 3), (2026, 3, 4)}), ("14/03/2026", {(2026, 3, 14)}), ("2024-03-12", {(2024, 3, 12)}),
                             ("12 martie 2024", {(2024, 3, 12)}), ("March 12th, 2024", {(2024, 3, 12)}), ("3. Mai", {(None, 5, 3)}), ("1er janvier 2025", {(2025, 1, 1)}),
                             ("12 juin", {(None, 6, 12)}), ("12 juillet", {(None, 7, 12)}), ("2024\u5e743\u670812\u65e5", {(2024, 3, 12)}), ("2 mai mari", None), ("1.45.2024", None)):
            found = find_dates(text)
            self.assertEqual(found[0][1] if found else None, wanted, text)
        self.assertEqual([month_of(m) for m in ("January", "ianuarie", "janv.", "M\u00e4rz", "ao\u00fbt", "pa\u017adziernika", "table")], [1, 1, 1, 3, 8, 10, None])
        self.assertEqual(hide_days("3 March 20 lei"), "        20 lei")

    def test_is_the_date_there(self):
        for ways, text, wanted in (({(2024, 3, 12)}, "am 12.03.2024", True), ({(2024, 3, 12)}, "Tue 12 Mar, 14:30", False), ({(2024, 3, 12)}, "12 martie 2024", True), ({(2024, 5, 14)}, "14 martie 2024", False),
                                   ({(2024, 5, 14)}, "14 lamps, 03.03.2024", False), ({(None, 3, 12)}, "12.03 Lidl", True), ({(2025, 10, 4)}, "April 10, 2025", False),
                                   ({(2026, 3, 14)}, "14. m\u00e1jr 2026", True), ({(2026, 3, 15)}, "March 2026: it closes on the 15 at noon", True)):
            self.assertEqual(day_there(ways, text), wanted, (ways, text))

    def test_what_is_counted(self):
        self.assertEqual([(n, thing) for n, thing, _ in counted("two months' notice, 3 (3) rooms and 14 days")], [(2, "months"), (3, "rooms"), (14, "days")])
        self.assertEqual(number_words("Zwei Monate, trei zile und drei Tage"), {2, 3})
        self.assertEqual(whole_numbers("250 of 1.250, 12,5 and 7."), {250, 7})

    def test_marks(self):
        self.assertEqual(point_of("1.850 lei"), None)
        self.assertEqual(point_of("1.850,00"), ",")
        self.assertEqual(point_of("12.5"), ".")
        self.assertEqual(value_of("1.850", ","), 1850)
        self.assertEqual(value_of("1.850", "."), 1.85)
        self.assertEqual(value_of("1.850", ".", money=True), 1850)

    def test_write(self):
        self.assertEqual(write(1037.9176, "chirie 1.850,00 lei"), "1.037,92")
        self.assertEqual(write(1037.9176, "I pay $1,850.00"), "1,037.92")
        self.assertEqual(write(1037.9176, "50 lei"), "1037.92")
        self.assertEqual(write(1037.9176, "50.000 lei"), "1.037,92")
        self.assertEqual(write(12600.0, "1.850"), "12.600")
        self.assertEqual(write(35.0), "35")
        self.assertEqual(write(-0.001), "-0.001")
        self.assertEqual(write(-7.5), "-7.50")
        self.assertEqual(write(0.0), "0")
        for like, wanted in (("Loyer 1 180 \u20ac", "3 738.50"), ("2\u00a0500,00", "3\u00a0738,50"), ("1'200.50", "3'738.50"), ("234.50 1.850 44.90", "3,738.50"), ("1.045,- 49,-", "3.738,50"),
                             ("call 0733 911 111", "3738.50"), ("12.03.2024: 5 lei", "3738.50"), ("12,50 300", "3738,50")):
            self.assertEqual(write(3738.5, like), wanted, like)

    def test_the_same_amount(self):
        for reply, value, wanted in (
                ("Vei plati 1.037,92 lei pe luna", 1037.9176, True), ("Rata este de aproximativ 1.038 lei.", 1037.9176, True), ("Reducerea este de 12%.", 0.12, True),
                ("Reducerea este de 12%.", 12, True), ("Drumul dureaza 2 ore si 30 de minute.", 150, True), ("Drumul dureaza 2 ore si 30 de minute.", 2.5, True),
                ("It takes 2 h 30 min", 150, True), ("Cela dure 2 h 30.", 150, True), ("2h30", 2.5, True), ("2 h 30,5", 150, False), ("2 h 300", 420, False), ("Fiecare plateste 33,33 lei.", 100 / 3, True), ("Raman 6 mere", 5, False), ("Vei plati 1.120,50 lei pe luna.", 1037.9176, False),
                ("Media este 5,5.", 5.4, False), ("Pretul nou este 1.850 lei.", 1850, True), ("0.03", 0.034, False), ("about 3", 3.4, False)):
            self.assertEqual(any(same(value, m) for m in meanings(reply)), wanted, (reply, value))

    def test_days(self):
        self.assertTrue(days(["12.03", "13.03", "31.10"]))
        self.assertFalse(days(["5.10", "12.03", "99.90"]))
        self.assertFalse(days(["12.50", "13.03"]))


if __name__ == "__main__":
    unittest.main()
