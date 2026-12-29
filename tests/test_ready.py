"""Files, first start and remembered settings, with the stand-in engine."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import engine, fit, ready  # noqa: E402
from tests.pace import SLOW  # noqa: E402
from manyhands.client import Cancel, Stopped  # noqa: E402
from manyhands.engine import Speed, StartError  # noqa: E402
from manyhands.fit import Entry, File  # noqa: E402
from manyhands.probe import Computer, Gpu  # noqa: E402
from manyhands.work import OutOfTime  # noqa: E402
from tests import fake_engine  # noqa: E402

G = 1024 ** 3
SMALL = Entry("small", "Small", 10, 1000, "tests", "none", "", [File("small.gguf", 5, "x", "https://huggingface.co/a/b")], 10 ** 6, 10 ** 6, 100, 8192)
OLD_PC = Computer("windows", "x64", "old", 4, 8, ["avx2"], 8 * G, 6 * G, 100 * G, [Gpu("intel", "UHD", None, True)], True, 20e9)
CHIP = "Vulkan0: Intel(R) UHD Graphics 620 (4096 MiB, 4000 MiB free)"     # what the engine finds on that computer


class Start(unittest.TestCase):  # slow
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.program = fake_engine.program(self.home)
        (self.home / "models").mkdir()
        (self.home / "models" / "small.gguf").write_bytes(b"12345")
        self.speeds = []
        for patch in (mock.patch.dict(os.environ, {"MANYHANDS_ENGINE": str(self.program), "FAKE_DEVICES": CHIP}),
                      mock.patch.object(ready, "look", lambda *a, **k: OLD_PC),
                      mock.patch.object(engine, "measure", self.measure)):
            patch.start()
            self.addCleanup(patch.stop)

    def measure(self, client, lanes=4, cancel=None):
        """The built-in graphics of this imaginary computer read fast; what it writes is up to the test."""
        args = client.call("GET", "/state")["args"]
        self.speeds.append("--device" not in args)
        return self.graphics if "--device" not in args else Speed(40, 9, 9, lanes) if self.graphics.write > 2 else self.graphics

    def test_the_faster_way_wins_and_is_remembered(self):
        for self.graphics, graphics_wins in ((Speed(150, 8, 14, 2), True), (Speed(50, 3, 3, 2), False)):
            with self.subTest(graphics_wins):
                self.speeds.clear()
                with ready.Ready(self.home, OLD_PC) as us:
                    us.start(SMALL, again=True)
                    self.assertEqual(self.speeds, [True, False], "both ways were measured")
                    self.assertEqual(us.engine.settings.graphics, graphics_wins)
                    self.assertEqual(us.lanes, 2 if graphics_wins else 1)
                    self.assertEqual(us.job().ask([{"role": "user", "content": "SAY(hello)"}]).text, "hello")
                with ready.Ready(self.home, OLD_PC) as us:
                    us.start(SMALL)
                    self.assertEqual(self.speeds, [True, False], "nothing is measured twice")
                    self.assertEqual(us.engine.settings.graphics, graphics_wins)

    def test_a_changed_computer_is_measured_again(self):
        self.graphics = Speed(150, 8, 14, 2)
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
        data = json.loads((self.home / "profile.json").read_text())
        for change in ({"memory": 1}, {"chips": ["another engine", "UHD"]}, {"chips": data["small"]["chips"] + ["a second card"]}, {"settings": {"nonsense": 1}}):
            (self.home / "profile.json").write_text(json.dumps({"small": {**data["small"], **change}}))
            self.speeds.clear()
            with ready.Ready(self.home, OLD_PC) as us:
                us.start(SMALL)
            self.assertEqual(len(self.speeds), 2, change)
        (self.home / "profile.json").write_text("{broken")
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)

    def test_one_bad_day_is_not_remembered(self):
        """The graphics chip's memory was full that day, so the engine only started without it."""
        self.graphics = Speed(150, 8, 14, 2)
        with mock.patch.dict(os.environ, {"FAKE_ENGINE": "oom-until-cpu"}), ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
            self.assertFalse(us.engine.settings.graphics)
            self.assertIn("without the graphics chip", " ".join(us.hints))
        self.assertFalse((self.home / "profile.json").exists())
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
            self.assertTrue(us.engine.settings.graphics)
            self.assertEqual(us.measured().keys() & {"small"}, set(), "only models of the list are looked up")

    def test_a_chip_that_the_engine_does_not_see(self):
        """No driver: then the advice, the settings and the measuring are about the processor."""
        self.graphics = Speed(40, 9, 9, 2)
        with mock.patch.dict(os.environ, {"FAKE_DEVICES": ";"}), ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
            self.assertEqual((us.computer.devices, us.engine.settings.graphics, self.speeds, us.hints), ([], False, [False], []))

    def test_a_chip_that_the_engine_refuses_is_not_tried_again(self):
        self.graphics = Speed(40, 9, 9, 2)
        said = []
        with mock.patch.dict(os.environ, {"FAKE_ENGINE": "no-graphics"}):
            with ready.Ready(self.home, OLD_PC) as us:
                us.start(SMALL, said.append)
                self.assertEqual((us.engine.settings.graphics, self.speeds, us.hints), (False, [False], []))
            self.assertNotIn("Trying again", " ".join(said))
            self.speeds.clear()
            with ready.Ready(self.home, OLD_PC) as us:
                self.assertIsNone(fit.usable_graphics(us.computer), "already the advice knows it")
                us.start(SMALL)
                self.assertEqual((us.engine.settings.graphics, self.speeds), (False, []))
        with mock.patch.object(ready.time, "time", lambda now=time.time(): now + 40 * 86400), ready.Ready(self.home, OLD_PC) as us:
            self.assertIsNotNone(fit.usable_graphics(us.computer), "after some weeks a new driver may have come")
        self.graphics, other = Speed(150, 8, 14, 2), replace(OLD_PC, gpus=[Gpu("intel", "Arc", None, True)])
        with mock.patch.object(ready, "look", lambda *a, **k: other), ready.Ready(self.home, other) as us:
            us.start(SMALL)
            self.assertTrue(us.engine.settings.graphics, "another chip gets its own chance")

    def test_notes_that_cannot_be_written(self):
        """The model runs, and that is what counts. The measuring is simply done again next time."""
        self.graphics = Speed(150, 8, 14, 2)
        (self.home / "profile.json.new").mkdir()
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
            self.assertTrue(us.engine.alive)

    def test_a_download_that_was_stopped(self):
        us = ready.Ready(self.home, OLD_PC)
        us.entries["small"] = SMALL
        self.assertEqual(us.begun(SMALL), 0)
        part = us.files(SMALL)[0].with_name(us.files(SMALL)[0].name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(b"123")
        self.assertEqual(us.missing()["small"], 0, "it is here")
        us.files(SMALL)[0].unlink()
        self.assertEqual(us.missing()["small"], 2)
        self.assertEqual((us.begun(SMALL), us.remove(SMALL) >= 3, part.exists(), us.begun(SMALL)), (3, True, False, 0))
        us.entries["two"] = replace(SMALL, key="two", files=SMALL.files + [File("second.gguf", 7, "x", "https://huggingface.co/a/b")])
        us.files(SMALL)[0].write_bytes(b"12345")
        self.assertEqual(us.missing()["two"], 7, "the first of its files is here")

    def test_stop_while_measuring(self):
        self.graphics, cancel = Speed(150, 8, 14, 2), Cancel()

        def slow(client, lanes=4, cancel=None):
            threading.Timer(0.3, cancel.stop).start()
            client.chat([{"role": "user", "content": "WAIT(20)"}], cancel=cancel)
        begin = time.monotonic()
        with mock.patch.object(engine, "measure", slow), ready.Ready(self.home, OLD_PC) as us:
            with self.assertRaises(Stopped):
                us.start(SMALL, cancel=cancel)
            self.assertLess(time.monotonic() - begin, 6 * SLOW)
            self.assertIsNone(us.client)

    def test_a_model_that_ends_by_itself(self):
        self.graphics = Speed(150, 8, 14, 2)
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(SMALL)
            work = us.job()
            with self.assertRaises(OutOfTime) as caught:
                work.ask([{"role": "user", "content": "DIE"}])
            self.assertEqual((caught.exception.text, work.lost, work.ended), ("half an ans", "the model stopped answering", "the model stopped answering"))
            self.assertIsNone(us.client)
            self.assertEqual(us.ending(), "Small ended by itself, because there was not enough free memory.")
            us.start(SMALL)
            self.assertEqual(us.job().ask([{"role": "user", "content": "SAY(back)"}]).text, "back")

    @unittest.skipIf(os.name == "nt", "it is the other way round there")
    def test_python_from_the_microsoft_store(self):
        """It sees a private copy of the data folder. The engine is another program and only finds it by its real name."""
        (self.home / "link").symlink_to(self.home / "models", target_is_directory=True)
        with mock.patch.object(ready.os, "name", "nt"), mock.patch.object(ready, "Path", type(self.home)):
            real = ready._real(self.home / "link")
        self.assertEqual(real, (self.home / "models").resolve())

    def test_a_card_does_not_hide_that_memory_is_short(self):
        """A model bigger than the card also needs ordinary memory. Nobody looked at that when there was a card."""
        us = ready.Ready(self.home, replace(OLD_PC, memory=16 * fit.GIB, available=5 * fit.GIB, gpus=[Gpu("nvidia", "RTX 3050", 4 * fit.GIB)]))
        big, small = next(e for e in fit.models() if e.key == "minicpm5-15b"), next(e for e in fit.models() if e.key == "minicpm5-1b")
        wish = fit.fit(us.computer, big).settings
        use, note = us._fitting(big, wish)
        self.assertEqual((use.context, use.slots, use.cache), (4096, 1, 0))
        self.assertIn("Closing other programs helps", note)
        wish = fit.fit(us.computer, small).settings
        self.assertEqual(us._fitting(small, wish), (wish, ""), "this one lies on the card with everything it needs")

    def test_a_hint_never_names_a_model_that_is_too_big(self):
        us = ready.Ready(self.home, replace(OLD_PC, gpus=[], vulkan=False))
        us.entries = {e.key: e for e in fit.models()}
        hint = us._too_slow(us.entries["qwen3.5-4b"], Speed(12, 3))
        self.assertRegex(hint[0], r"MiniCPM5 2B would answer about 1\.\d times as fast", "the big sparse one is faster, too, but there is no room for it")
        self.assertEqual(us._too_slow(us.entries["minicpm5-1b"], Speed(12, 3)), [], "there is nothing smaller")

    def test_little_free_memory(self):
        """Less is asked for before the start, and the full settings come back on a better day."""
        self.graphics = Speed(150, 8, 14, 2)
        heavy = replace(SMALL, weights=3 * G)
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(heavy)
            full = us.engine.settings
            self.assertEqual((full.context, full.cache, us.hints), (8192, 384, []))
        busy = replace(OLD_PC, available=int(3.6 * G))
        with mock.patch.object(ready, "look", lambda *a, **k: busy), ready.Ready(self.home, busy) as us:
            us.start(heavy)
            self.assertEqual((us.engine.settings.context, us.engine.settings.cache, us.engine.settings.slots), (4096, 0, 1))
            self.assertIn("Closing other programs helps", us.hints[0])
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(heavy)
            self.assertEqual(us.engine.settings, full)

    def test_a_slow_model_is_named(self):
        self.graphics = Speed(30, 2, 2, 2)
        with ready.Ready(self.home, OLD_PC) as us:
            us.start(replace(SMALL, active=int(6e9)))
            self.assertRegex(us.hints[-1], r"slow on this computer\. .* times as fast")

    def test_nothing_starts_without_files(self):
        with ready.Ready(self.home, OLD_PC) as us:
            other = replace(SMALL, key="other", files=[File("other.gguf", 7, "x", "https://huggingface.co/a/b")])
            self.assertFalse(us.installed(other))
            self.assertEqual(us.to_fetch(other), [("other.gguf", 7, "https://huggingface.co/a/b")])
            with self.assertRaises(StartError):
                us.start(other)
            with self.assertRaises(StartError):
                us.job()

    def test_folders_are_meant_from_where_the_person_is(self):
        with mock.patch.dict(os.environ, {"MANYHANDS_FROM": str(self.home), "MANYHANDS_HOME": "disk", "MANYHANDS_ENGINE": "my-server"}):
            self.assertEqual((ready.home(), ready.Ready(self.home, OLD_PC).program()), (self.home / "disk", self.home / "my-server"))
            os.environ["MANYHANDS_HOME"] = str(self.home / "other")
            self.assertEqual(ready.home(), self.home / "other")
            with mock.patch.object(ready.shutil, "which", return_value="/usr/bin/my-server"):
                self.assertEqual(ready.Ready(self.home, OLD_PC).program(), Path("my-server"), "a program the system knows")
                (self.home / "my-server").write_bytes(b"")
                self.assertEqual(ready.Ready(self.home, OLD_PC).program(), self.home / "my-server")

    def test_remove(self):
        mine = self.home / "mine.gguf"
        mine.write_bytes(b"keep")
        with ready.Ready(self.home, OLD_PC) as us:
            self.assertEqual(us.remove(replace(SMALL, key=f"file:{mine}", files=[])), 0)
            self.assertTrue(mine.exists())
            self.assertEqual(us.remove(SMALL), 5)
            self.assertFalse(us.installed(SMALL))

    def test_a_computer_without_an_engine(self):
        with mock.patch.dict(os.environ):
            del os.environ["MANYHANDS_ENGINE"]
            with ready.Ready(self.home, replace(OLD_PC, system="other", arch="x86")) as us:
                with self.assertRaisesRegex(StartError, "MANYHANDS_ENGINE"):
                    us.to_fetch(SMALL)
            with ready.Ready(self.home, OLD_PC) as us:
                names = [name for name, _, _ in us.to_fetch(next(e for e in fit.models() if e.key == "minicpm5-1b"))]
                self.assertEqual(len(names), 2)
                self.assertIn("vulkan", names[0])


if __name__ == "__main__":
    unittest.main()
