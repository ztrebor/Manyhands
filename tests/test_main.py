"""The command line as a person or a script uses it, in a process of its own, with the stand-in engine."""

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from manyhands import __main__ as program, ready  # noqa: E402
from manyhands.server import Running  # noqa: E402
from tests import fake_engine  # noqa: E402
from tests.test_fit import MAC_24  # noqa: E402

BEGIN = f"""
import sys
sys.path.insert(0, {str(ROOT)!r})
from manyhands import __main__ as program, engine, ready
from manyhands.engine import Speed
from manyhands.fit import Entry, File
small = Entry("small", "Small", 10, 1000, "tests", "none", "", [File("x.gguf", 5, "x", "https://huggingface.co/a/b")], 10 ** 6, 10 ** 6, 100, 8192)
engine.measure = lambda client, lanes=4, cancel=None: Speed(100, 10, 20, lanes)
real = ready.Ready.__init__
def begin(self, *a, **k):
    real(self, *a, **k)
    self.entries["small"] = small
ready.Ready.__init__ = begin
sys.exit(program.main(sys.argv[1:]))
"""


class CommandLine(unittest.TestCase):  # slow
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        (self.home / "models").mkdir()
        (self.home / "models" / "x.gguf").write_bytes(b"12345")
        self.engine = fake_engine.program(self.home)

    def about(self, **more):
        return {**os.environ, "MANYHANDS_HOME": str(self.home), "MANYHANDS_ENGINE": str(self.engine), "PYTHONIOENCODING": "cp1252", **more}

    def run_it(self, *words, typed=b"", **more):
        done = subprocess.run([sys.executable, "-B", "-c", BEGIN, *words], input=typed, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.about(**more), timeout=60)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def test_an_answer_in_letters_that_old_windows_files_do_not_know(self):
        code, out, err = self.run_it("ask", "SAY(\u0219ase \u21d2 6 \u20ac)", "--model", "small")
        self.assertEqual((code, out.strip()), (0, "\u0219ase \u21d2 6 \u20ac"), err)
        self.assertIn("Not checked", err)

    def test_question_and_file_from_somewhere_else(self):
        (self.home / "note.txt").write_bytes("Chiria este 450 \u20ac. SAY(citit)".encode("cp1250"))
        code, out, err = self.run_it("ask", "-", "--file", str(self.home / "note.txt"), "--model", "small", "--json", typed="C\u00e2t este chiria?".encode("utf-16"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["text"], "citit")

    def test_a_file_beside_the_person(self):
        """The start files change to the program's folder. A bare file name is still meant from where the person is."""
        (self.home / "docs").mkdir()
        (self.home / "docs" / "note.txt").write_text("SAY(found)")
        code, out, err = self.run_it("ask", "What does it say?", "--file", "note.txt", "--model", "small", MANYHANDS_FROM=str(self.home / "docs"))
        self.assertEqual((code, out.strip()), (0, "found"), err)

    def test_mistakes_are_said_in_words(self):
        for words, hint in ((("ask", "x", "--model", "nobody"), "no model called nobody"), (("ask", "x", "--model", "small", "--file", str(self.home / "gone.txt")), "gone.txt"),
                            (("remove", "nobody"), "no model called nobody"), (("ask", "x", "--model", "minicpm5-1b"), "not downloaded yet")):
            code, out, err = self.run_it(*words)
            self.assertEqual((code, out), (1, ""), words)
            self.assertIn(hint, err)
            self.assertNotIn("Traceback", err)

    def test_started_twice(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = str(free.getsockname()[1])
        with subprocess.Popen([sys.executable, "-B", "-c", BEGIN, "--no-browser", "--port", port, "--model", "small"], stderr=subprocess.PIPE, env=self.about()) as first:
            try:
                self.assertIn(f"running at http://127.0.0.1:{port}/", first.stderr.readline().decode())
                for more, code, hint in (((), 0, f"already running at http://127.0.0.1:{port}/"), (("--model", "small"), 1, "End it there first")):
                    done = self.run_it("--no-browser", "--port", port, *more)
                    self.assertEqual((done[0], done[1]), (code, ""), done[2])
                    self.assertIn(hint, done[2])
                end = time.monotonic() + 30                  # while the model of the first one starts, its log begins anew
                while time.monotonic() < end:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=10) as state:
                        if json.load(state)["running"]:
                            break
                    time.sleep(0.05)
                (self.home / "logs" / "engine.log").write_bytes(b"of the first one")
                code, out, err = self.run_it("ask", "SAY(beside it)", "--model", "small")
                self.assertEqual((code, out.strip()), (0, "beside it"), err)
                self.assertIn(f"already running at http://127.0.0.1:{port}/. If a model is loaded there, this one comes into memory in addition", err)
                self.assertIn(b"of the first one", (self.home / "logs" / "engine.log").read_bytes(), "the page still needs it")
            finally:
                first.terminate()
        end = time.monotonic() + 20                          # on Windows this ended the program at once; its engine follows, and then lets go of the log
        while True:
            try:
                (self.home / "logs" / "engine.log").unlink()
                break
            except PermissionError:
                self.assertLess(time.monotonic(), end, "the engine was left behind")
                time.sleep(0.1)

    def test_a_start_that_fails_leaves_no_note(self):
        code, out, err = self.run_it("--no-browser", "--port", "0", "--model", "nobody")
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn("no model called nobody", err)
        self.assertFalse((self.home / "running.json").exists())

    def test_look(self):
        code, out, err = self.run_it("look")
        self.assertEqual(code, 0, err)
        self.assertIn("This computer:", out)
        self.assertIn("minicpm5-2b", out)


class Choices(unittest.TestCase):
    def test_a_second_model_in_memory_is_asked_about(self):
        """The page runs. Without a yes, no second model is loaded beside it."""
        options = argparse.Namespace(question="Hello", file=None, mode="auto", yes=False, json=False)
        for typed, starts in (("\n", 0), ("n\n", 0), ("y\n", 1)):
            us, keyboard, said = mock.Mock(), io.StringIO(typed), io.StringIO()
            us.start.side_effect = program.StartError("far enough")
            keyboard.isatty = lambda: True
            with mock.patch.object(program, "running", return_value=Running(7717)), mock.patch("sys.stdin", keyboard), mock.patch("sys.stderr", said):
                try:
                    self.assertEqual(program.ask(us, None, options), 1)
                except program.StartError:
                    pass
            self.assertEqual(us.start.call_count, starts, typed)
            self.assertIn("already running at http://127.0.0.1:7717/", said.getvalue())

    def test_the_model_that_is_here_is_started_on_a_full_disk(self):
        with tempfile.TemporaryDirectory() as box:
            us = ready.Ready(Path(box), replace(MAC_24, disk_free=4 * 1024 ** 3))
            with mock.patch.object(us, "installed", lambda e: e.key in ("minicpm5-2b", "minicpm5-15b")):
                self.assertEqual(program.pick(us, None).key, "minicpm5-15b")
                with mock.patch("sys.stdout", io.StringIO()) as out:
                    program.look(us)
                self.assertRegex(out.getvalue(), r"best +minicpm5-15b")

    def test_a_model_file_beside_the_person(self):
        with tempfile.TemporaryDirectory() as box, mock.patch.dict(os.environ, {"MANYHANDS_FROM": box}), mock.patch.object(program, "own_model") as own:
            (Path(box) / "my.gguf").write_bytes(b"x")
            program.pick(mock.Mock(entries={}), "my.gguf")
            own.assert_called_once_with((Path(box) / "my.gguf").resolve())


class StartFiles(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows has its own")
    def test_they_say_where_the_person_is(self):
        with tempfile.TemporaryDirectory() as box:
            stand_in, docs = Path(box) / "python3", Path(box).resolve() / "my docs"
            docs.mkdir()
            stand_in.write_text('#!/bin/sh\n[ "$1" = -c ] || printf "%s\\n" "$MANYHANDS_FROM" "$(pwd -P)" "$@"\n')
            stand_in.chmod(0o755)
            for file in ("start.sh", "Start Manyhands.command"):
                done = subprocess.run(["sh", str(ROOT / file), "ask", "x", "--file", "a b.txt"], cwd=str(docs), env={**os.environ, "PATH": f"{box}:{os.environ['PATH']}"}, stdout=subprocess.PIPE, timeout=30)
                self.assertEqual(done.stdout.decode().splitlines(), [str(docs), str(ROOT.resolve()), "-m", "manyhands", "ask", "x", "--file", "a b.txt"], file)

    def test_the_one_for_windows(self):
        words = (ROOT / "Start Manyhands.bat").read_text(encoding="ascii")
        self.assertIn('set "MANYHANDS_FROM=%CD%"', words)
        self.assertLess(words.index("MANYHANDS_FROM"), words.index("cd /d"))


if __name__ == "__main__":
    unittest.main()
