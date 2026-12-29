"""Worked-out answers, checked line by line: a wrong calculation is found, and nothing right is called wrong."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands.recipes.calculate import worked_out  # noqa: E402
from manyhands.steps import first_slip  # noqa: E402
from tests.scripted import job  # noqa: E402


class Slips(unittest.TestCase):
    def test_wrong_ones_are_put_right(self):
        for line, right in (("44.16 x 1.75 = 77.40", "77.28"), ("11:31 + 0:25 = 12:56", "11:56"), ("4 Tuesdays: 4 x 34 = 135", "136"), ("3 + 4 x 2 = 14", "11"),
                            ("4 \u00d7 (15 + 20 + 10 + 20) = 65", "260"), ("240 : 2 = 110", "120"), ("Seed needed = 166.5 x 35 = 5857.5", "5827.50"), ("0.2 x 5 = 1.1", "1"),
                            ("10.95 x 1.86 = 20.337", "20.367")):
            found = first_slip("Start: 5\n" + line + "\nmore")
            self.assertIsNotNone(found, line)
            self.assertEqual(found[2], right, line)
            self.assertTrue(found[0].endswith("= " + right), found[0])

    def test_right_ones_and_unclear_ones_are_left_alone(self):
        for line in ("44.16 x 1.75 = 77.28", "44.16 x 1.75 = 77.3", "690 x 6.4 / 100 = 44.16 litres", "12,000 / 500 = 24 packs", "2300 / 500 = 5 packs", "60 / 16 = 3 full days",
                     "460 x 15% = 69", "460 - 15% = 391", "5 Fridays minus 1 = 4 days: 4 x 34 = 136", "22:30 + 2:00 = 0:30", "11:00 + 2:00 = 1:00", "10,950 g = 10.95 kg", "9180 = 3 x 3",
                     "9.5 x 2 = 19 + 3 = 22", "2 h 30 + 1 = 3", "1.250 x 2 = 2.500", "2 May - 28 March = 31", "1/3 x 100 = 33%", "2 per person x 3 = 7", "a + b = 3", "x = 5", "3 +"):
            self.assertIsNone(first_slip(line), line)
        self.assertIsNone(first_slip("2 x 2 = 4\n---\n2 x 2 = 5"))

    def test_the_model_goes_on_from_the_corrected_line(self):
        seen = []

        def model(prompt, schema, temperature, seed):
            seen.append(prompt)
            return "44.16 x 1.75 = 77.40\n77.40 + 29 = 106.40\n---\n106.40" if len(seen) == 1 else "77.28 + 29 = 106.28\n---\n106.28"
        work, client = job(model)
        self.assertEqual(worked_out(work, [{"role": "user", "content": "What do I pay?"}], "", "steps"), "44.16 x 1.75 = 77.28\n77.28 + 29 = 106.28\n---\n106.28")
        work, _ = job(lambda *_: "2 x 2 = 5")
        self.assertEqual(worked_out(work, [{"role": "user", "content": "?"}], "", "steps"), "")


if __name__ == "__main__":
    unittest.main()
