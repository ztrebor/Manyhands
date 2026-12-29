"""The page: what a person sees and can do. Its program runs under node, in a small stand-in for a browser window."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "manyhands" / "page"


class Page(unittest.TestCase):
    def test_every_part_it_asks_for_is_there(self):
        page, program = (PAGE / "index.html").read_text(encoding="utf-8"), (PAGE / "page.js").read_text(encoding="utf-8")
        there = set(re.findall(r'\bid="([^"]+)"', page))
        self.assertEqual(set(re.findall(r'\$\("([^"]+)"\)', program)) - there, set())

    def test_nothing_a_model_says_can_become_code(self):
        program = (PAGE / "page.js").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", program), [])
        self.assertNotRegex((PAGE / "index.html").read_text(encoding="utf-8"), r"<script(?! src=\"/page\.js\"></script>)|\bon\w+=|<style|\bstyle=", "the page's rules allow only its own two files")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_what_a_person_sees_and_can_do(self):
        done = subprocess.run(["node", str(HERE / "page_cases.js")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        self.assertEqual(done.returncode, 0, "\n" + done.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
