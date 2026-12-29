"""The grader must be right, or the benchmark means nothing."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import grade  # noqa: E402


class Grader(unittest.TestCase):
    def check(self, reply, check, right=True):
        self.assertEqual(grade.passes(reply, check), right, (reply, check))

    def test_numbers(self):
        for reply in ("The answer is 1234.5", "1,234.50", "so **1.234,50** lei", "= 1234,5", "Total -> $1,234.5.", "1\u202f234,5"):
            self.check(reply, {"number": 1234.5})
        self.check("first 7 then 8", {"number": 7}, False)
        self.check("It is -4", {"number": -4})
        self.check("It is \u22124 degrees", {"number": -4})
        self.check("pages 10-12", {"number": 12})
        self.check("no number", {"number": 0}, False)
        self.check("The answer is 18.", {"number": 18})
        self.check("33.33%", {"number": 33.3333, "tolerance": 0.01})
        self.check("1.234", {"number": 1234})
        self.check("1.234", {"number": 1.234})
        self.check("12,34", {"number": 1234}, False)

    def test_labels(self):
        reply = "Here:\n\n1. **Paris**\n2) It is\n   Rome, the city\n3: 42\n- **Total:** 17.50 EUR (12 items)\nTotal = 19"
        self.check(reply, {"label": "1", "has": ["paris"]})
        self.check(reply, {"label": "2", "has": ["Rome"]})
        self.check(reply, {"label": "2", "has": ["Paris"]}, False)
        self.check(reply, {"label": "3", "number": 42})
        self.check(reply, {"label": "Total", "number": 19})
        self.check(reply, {"label": "Totals", "number": 19}, False)
        self.check("Total: 60 (5 items)", {"label": "Total", "number": 60})
        self.check("Total: 5 x 12 = 60", {"label": "Total", "number": 60})
        self.check("Total: 5 x 12 = 60", {"label": "Total", "number": 12}, False)
        self.check("Total: none", {"label": "Total", "number": 60}, False)
        self.check("| Total | 12 | 30.5 |", {"label": "Total", "number": 30.5})
        self.check("Answer 2: 9", {"label": "Answer 2", "number": 9})
        self.check("Answer 2: nine", {"label": "Answer 2", "number": 2}, False)

    def test_marks_in_front_of_the_label(self):
        for reply in ('"Paid: 65.30"', "1. Paid: 65.30", "\u2013 Paid: 65.30", "\u2705 **Paid:** 65.30", "> Paid: 65.30", "3) **Paid**: 65.30", "\u201ePaid: 65,30\u201c", "Paid:\n65.30", "**Paid:**\n\n65.30 EUR", "| Paid | 65.30 |"):
            self.check(reply, {"label": "Paid", "number": 65.3})
        self.check("Paid:\nTotal", {"label": "Paid", "number": 65.3}, False)
        self.check("Paid: nothing yet\n65.30", {"label": "Paid", "number": 65.3}, False)
        self.check("Prepaid: 65.30", {"label": "Paid", "number": 65.3}, False)
        self.check("Paid: 60.00 or 65.30", {"label": "Paid", "number": 65.3}, False)
        self.check("Paid: 65.30 (65,30 or so)", {"label": "Paid", "number": 65.3})

    def test_a_letter_as_label(self):
        reply = "a) positive\nb) negative\n\nA nice day to you, negative or not!"
        self.check(reply, {"label": "a", "has": ["positive"]})
        self.check(reply, {"label": "a", "not": ["negative"]})
        self.check(reply, {"label": "b", "has": ["positive"]}, False)

    def test_only_the_answer_belongs_to_a_label(self):
        reply = "Cheaper plan: A\nPlan B costs more."
        self.check(reply, {"label": "Cheaper plan", "has": ["A"]})
        self.check(reply, {"label": "Cheaper plan", "has": ["B"]}, False)
        self.check(reply, {"label": "Cheaper plan", "not": ["B"]})
        self.check("Cheaper plan:\n\nB", {"label": "Cheaper plan", "has": ["B"]})
        self.check("1. Yes\n2. No\n\nYes, that was all.", {"label": "2", "not": ["yes"]})
        self.check("1. Yes\n2. The first reason.\n\n   The second: Rome", {"label": "2", "has": ["Rome"]})

    def test_a_space_between_thousands(self):
        self.check("Total: 1 662.00 lei", {"label": "Total", "number": 1662})
        self.check("In all 12 300", {"number": 12300})
        self.check("Total: 1 662.00 lei", {"label": "Total", "number": 1}, False)
        self.check("| 14 | 1 250 |", {"row": "14", "number": 1250})
        self.check("5 items 662", {"number": 5662}, False)
        self.check("0733 123 456", {"number": 123456}, False)

    def test_dashes(self):
        for reply in ("a well-known man", "a well\u2013known man", "a well\u2011known man", "a well\u2010known man"):
            self.check(reply, {"has": ["well-known"]})
        self.check("Total \u2013 12.50", {"label": "Total", "number": 12.5})
        self.check("Total \u201312.50", {"label": "Total", "number": 12.5})
        self.check("10\u201312", {"number": 12})

    def test_rows(self):
        reply = "| INV-204 | Anna Pop | 12.50 |\n| INV-2041 | Dan | 13 |\nReview 14: negative"
        self.check(reply, {"row": "INV-204", "number": 12.5})
        self.check(reply, {"row": "INV-204", "number": 13}, False)
        self.check(reply, {"row": "INV-204", "number": 204}, False)
        self.check(reply, {"row": "review 14", "has": ["Negative"]})
        self.check(reply, {"row": "review 1", "has": ["Negative"]}, False)

    def test_words(self):
        self.check("Se numește Ștefan  Popescu.", {"has": ["Stefan Popescu"]})
        self.check("the bluebird", {"has": ["blue"]}, False)
        self.check("the bluebird", {"not": ["blue"]})
        self.check("", {"not": ["blue"]}, False)
        self.check("C++ and (x)", {"has": ["c++"]})
        self.check("line one\nline two", {"has": ["one line"]})


if __name__ == "__main__":
    unittest.main()
