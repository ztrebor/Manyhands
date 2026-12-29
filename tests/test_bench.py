"""The benchmark runner, with a stand-in for the engine: every way runs, results are kept, and a dead engine ends the run."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "bench")]
import run  # noqa: E402
from manyhands import engine, ready  # noqa: E402
from manyhands.engine import Speed  # noqa: E402
from manyhands.fit import Entry, File  # noqa: E402
from tests import fake_engine  # noqa: E402

SMALL = Entry("small", "Small", 10, 1000, "tests", "none", "", [File("x.gguf", 5, "x", "https://huggingface.co/a/b")], 10 ** 6, 10 ** 6, 100, 8192)


class Runner(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        (self.home / "sets").mkdir()
        (self.home / "x.gguf").write_bytes(b"12345")
        begin = ready.Ready.__init__

        def with_small(this, *a, **k):
            begin(this, *a, **k)
            this.entries["small"] = SMALL
        for patch in (mock.patch.dict(os.environ, {"MANYHANDS_ENGINE": str(fake_engine.program(box.name)), "MANYHANDS_HOME": box.name}),
                      mock.patch.object(ready.Ready, "__init__", with_small), mock.patch.object(run, "HERE", self.home),
                      mock.patch.object(ready.Ready, "installed", lambda *_: True),
                      mock.patch.object(engine, "measure", lambda client, lanes=4, cancel=None: Speed(100, 10, 20, lanes))):
            patch.start()
            self.addCleanup(patch.stop)

    def questions(self, some):
        (self.home / "sets" / "t.jsonl").write_text("\n".join(json.dumps(q) for q in some), encoding="utf-8")

    def call(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["run.py", *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            run.main()
        return out.getvalue(), err.getvalue()

    def kept(self):
        return [json.loads(line) for line in (self.home / "results" / "t" / "small.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_every_way(self):
        self.questions([{"id": f"q{i}", "group": "sums" if i % 2 else "everyday", "message": f"Question {i}: SAY(the answer is {i})", "expect": [{"number": i if i % 3 else i + 1}]} for i in range(6)])
        out, err = self.call("ask", "t", "small", "--ways", "once,auto,vote,think")
        self.assertEqual(len(self.kept()), 24)
        self.assertEqual({(r["way"], r["id"]): r["right"] for r in self.kept()}[("auto", "q4")], True)
        self.assertEqual({(r["way"], r["id"]): r["right"] for r in self.kept()}[("once", "q3")], False)
        self.assertIn("| auto | 6 | 2/3 | 2/3 |", out)
        self.assertIn("vote: 6 questions, 4 right", err)
        self.call("ask", "t", "small", "--ways", "once")            # what is there is not asked again
        self.assertEqual(len(self.kept()), 24)

    def test_the_engine_dies(self):
        self.questions([{"id": f"q{i}", "group": "sums", "message": "DIE" if i == 2 else f"Question {i}: SAY(the answer is {i})", "expect": [{"number": i}]} for i in range(5)])
        with self.assertRaises(SystemExit) as end:
            self.call("ask", "t", "small", "--ways", "once", "--alone")
        self.assertIn("Small ended by itself, because there was not enough free memory. The 2 finished answers of this run are kept.", str(end.exception))
        self.assertEqual([r["id"] for r in self.kept()], ["q0", "q1"])        # no wrong answers in the name of the recipes


if __name__ == "__main__":
    unittest.main()
