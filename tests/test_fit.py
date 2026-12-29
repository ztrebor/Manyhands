"""The advice for very different computers. No computer may be sent away empty-handed."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import fit  # noqa: E402
from manyhands.engine import Settings, Speed, arguments, step_for  # noqa: E402
from manyhands.probe import Computer, Gpu, look  # noqa: E402

G = fit.GIB
AVX2 = ["sse42", "avx", "avx2", "fma", "f16c"]


def pc(memory, cores, copy, features=AVX2, gpus=(), vulkan=False, free=0.6, system="windows", arch="x64", disk=100):
    return Computer(system, arch, "test", cores, cores * 2, list(features), int(memory * G), int(memory * free * G), disk * G, list(gpus), vulkan, copy * 1e9)


OLD_LAPTOP = pc(4, 2, 12, ["sse42", "avx"])
ANCIENT = pc(2, 2, 6, ["sse42"], free=0.4)
OFFICE = pc(8, 4, 28, gpus=[Gpu("intel", "UHD 620", None, True)], vulkan=True)
NO_VULKAN = pc(8, 4, 28, gpus=[Gpu("intel", "UHD 620", None, True)])
RYZEN = pc(16, 8, 45, gpus=[Gpu("amd", "Radeon 780M", None, True)], vulkan=True)
GAMER = pc(32, 8, 60, gpus=[Gpu("nvidia", "RTX 3060", 12 * G)], vulkan=True)
SMALL_CARD = pc(16, 6, 38, gpus=[Gpu("nvidia", "GTX 1650", 4 * G)], vulkan=True)
PI = pc(8, 4, 9, ["neon", "dotprod"], system="linux", arch="arm64")
MAC_8 = Computer("macos", "arm64", "Apple M1", 4, 8, ["neon", "dotprod"], 8 * G, 4 * G, 60 * G, [Gpu("apple", "Apple M1", None, True)], False, 55e9)
MAC_24 = Computer("macos", "arm64", "Apple M4", 4, 10, ["neon", "dotprod", "i8mm"], 24 * G, 12 * G, 80 * G, [Gpu("apple", "Apple M4", None, True)], False, 85e9)
ALL = dict(old_laptop=OLD_LAPTOP, ancient=ANCIENT, office=OFFICE, no_vulkan=NO_VULKAN, ryzen=RYZEN, gamer=GAMER, small_card=SMALL_CARD, pi=PI, mac_8=MAC_8, mac_24=MAC_24)


class Advice(unittest.TestCase):
    def test_everybody_gets_a_model(self):
        for name, computer in ALL.items():
            with self.subTest(name):
                advice = fit.advise(computer)
                self.assertIsNotNone(advice.best)
                self.assertGreater(advice.best.speed.write, 0)
                self.assertGreaterEqual(advice.best.settings.slots, 1)
                self.assertTrue(advice.best.words())
                arguments(Path("x"), Path("m"), 1, advice.best.settings)

    def test_sizes_make_sense(self):
        best = {name: fit.advise(c).best.entry.key for name, c in ALL.items()}
        self.assertEqual(best["ancient"], "minicpm5-1b")
        self.assertIn(best["old_laptop"], ("minicpm5-1b", "minicpm5-2b"))
        self.assertEqual(best["mac_24"], "minicpm5-15b", "a model that needs two thirds of the memory is no good default")
        self.assertEqual({f.entry.key: f.room for f in fit.advise(MAC_24).all}["qwen4-35b"], "tight")
        self.assertEqual(best["no_vulkan"], "minicpm5-2b", "reading 600 tokens must not take half a minute")
        self.assertEqual(best["gamer"], "qwen4-35b")
        self.assertNotIn(best["mac_8"], ("minicpm5-15b", "qwen4-35b"))
        self.assertNotIn(best["office"], ("minicpm5-15b", "qwen4-35b"))

    def test_more_memory_never_means_a_worse_model(self):
        before = 0
        for memory in (2, 3, 4, 6, 8, 12, 16, 24, 32, 64):
            quality = fit.advise(pc(memory, 8, 50)).best.entry.quality
            self.assertGreaterEqual(quality, before, memory)
            before = quality

    def test_a_small_one_first(self):
        advice = fit.advise(MAC_24)
        self.assertEqual(advice.start.entry.key, "minicpm5-2b")
        self.assertIsNone(fit.advise(ANCIENT).start)

    def test_full_disk(self):
        computer = pc(32, 8, 60, disk=5)
        self.assertLess(fit.advise(computer).best.entry.download, 3 * G)
        computer.disk_free = 0
        self.assertEqual(fit.advise(computer).best.entry.key, "minicpm5-1b")

    def test_what_is_here_needs_no_room_on_the_disk(self):
        """After the big download the disk was nearly full, and the next start went back to the small model."""
        computer = replace(MAC_24, disk_free=4 * G)
        self.assertEqual(fit.advise(computer).best.entry.key, "minicpm5-2b")
        for free in (4, 1, 0):
            computer.disk_free = free * G
            self.assertEqual(fit.advise(computer, missing={"minicpm5-2b": 0, "minicpm5-15b": 0}).best.entry.key, "minicpm5-15b", free)
        computer.disk_free = 4 * G
        self.assertEqual(fit.advise(computer, missing={"minicpm5-15b": G}).best.entry.key, "minicpm5-15b", "most of it is here already")
        self.assertEqual(fit.advise(computer, missing={"minicpm5-15b": 3 * G}).best.entry.key, "minicpm5-2b")

    def test_settings(self):
        old = fit.first_settings(OLD_LAPTOP)
        self.assertEqual((old.graphics, old.slots, old.context, old.cache, old.threads, old.sleep), (False, 1, 4096, 128, 2, 600))
        self.assertFalse(fit.first_settings(NO_VULKAN).graphics)
        self.assertEqual((fit.first_settings(OFFICE).graphics, fit.first_settings(OFFICE).flash), (True, False), "Intel graphics")
        self.assertTrue(fit.first_settings(RYZEN).flash)
        mac = fit.first_settings(MAC_24)
        self.assertEqual((mac.graphics, mac.slots, mac.context, mac.threads), (True, 4, 16384, 0))
        self.assertEqual((fit.first_settings(pc(16, 12, 40)).threads, fit.first_settings(pc(16, 12, 40)).threads_read), (6, 12))
        self.assertIn("--threads-batch", arguments(Path("x"), Path("m"), 1, Settings(threads=6, threads_read=12)))

    def test_chips_with_two_kinds_of_cores(self):
        chip = pc(16, 2, 40)                                 # 2 fast and 8 slow cores, 12 threads
        chip.cores_all, chip.threads = 10, 12
        self.assertEqual((fit.first_settings(chip).threads, fit.first_settings(chip).threads_read), (4, 12))

    def test_stop_must_work_soon(self):
        """The engine looks at Stop only between two reading steps."""
        for name, computer in ALL.items():
            for found in fit.advise(computer).all:
                if found.where == "processor":
                    self.assertTrue(found.settings.step <= 10 * found.speed.read or found.settings.step == 128, name)
        self.assertEqual([step_for(r) for r in (5, 30, 75, 250, 3000)], [128, 256, 512, 2048, 2048])

    def test_no_second_copy_when_memory_is_short(self):
        small, weak = self.entry("minicpm5-2b"), pc(4, 2, 12)
        self.assertFalse(fit.fit(weak, small).settings.repack)
        self.assertIn("--no-repack", arguments(Path("x"), Path("m"), 1, fit.fit(weak, small).settings))
        self.assertTrue(fit.fit(pc(32, 8, 50), small).settings.repack)
        self.assertTrue(fit.fit(MAC_24, small).settings.repack)
        self.assertLess(fit.fit(weak, small).speed.read, fit.expected(weak, small, Settings(graphics=False)).read)

    @staticmethod
    def entry(key):
        return next(e for e in fit.models() if e.key == key)

    def test_against_measured_memory(self):
        """Peaks that others measured with llama.cpp on processors. The estimate may be too high, but never clearly too low."""
        x64, arm = pc(16, 8, 40), pc(16, 8, 40, ["neon", "dotprod"], arch="arm64")
        for key, computer, context, measured in (("minicpm5-2b", arm, 4096, 2766), ("minicpm5-2b", arm, 16384, 3348), ("qwen3.5-4b", x64, 8192, 4292), ("minicpm5-1b", x64, 512, 1070)):
            settings = Settings(context=context, slots=1, graphics=False, cache=0)
            peak = (fit.needs(self.entry(key), settings) + fit.copy(computer, self.entry(key), settings)) / fit.MIB
            self.assertGreater(peak, 0.98 * measured, key)
            self.assertLess(peak, 1.25 * measured, key)

    def test_a_small_computer_gets_what_fits_now(self):
        self.assertEqual(fit.advise(pc(4, 4, 25, free=0.4)).best.entry.key, "minicpm5-1b")

    def test_less_free_memory_never_means_a_bigger_model(self):
        for memory, cores, copy in ((4, 4, 25), (4, 2, 12), (6, 4, 25), (8, 4, 28), (16, 8, 45)):
            before = 0
            for free in (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7):
                size = fit.advise(pc(memory, cores, copy, free=free)).best.needs
                self.assertGreaterEqual(size, before, (memory, free))
                before = size

    def test_only_chips_that_the_engine_can_use(self):
        card = Gpu("nvidia", "RTX 3060", 12 * G)
        for change, usable in (({}, True), ({"vulkan": False}, False), ({"devices": []}, False), ({"devices": ["NVIDIA GeForce RTX 3060"]}, True), ({"devices": ["Intel(R) UHD Graphics 770"]}, False)):
            computer = pc(16, 8, 45, gpus=[card], vulkan=True)
            for name, value in change.items():
                setattr(computer, name, value)
            self.assertEqual(fit.usable_graphics(computer) is not None, usable, change)
        radeon = Computer("macos", "x64", "Intel Core i5", 6, 6, AVX2, 8 * G, 4 * G, 100 * G, [Gpu("amd", "Radeon Pro 580X", 8 * G)], False, 25e9)
        self.assertIsNone(fit.usable_graphics(radeon), "the engine for these Macs has no graphics part")
        self.assertEqual(fit.advise(radeon).best.entry.key, "minicpm5-2b")

    def test_measured_speeds_count_more_than_estimates(self):
        advice = fit.advise(MAC_24, measured={"minicpm5-15b": Speed(20.0, 1.0)})
        self.assertNotEqual(advice.best.entry.key, "minicpm5-15b")
        self.assertIn("took", next(f for f in advice.all if f.entry.key == "minicpm5-15b").words())

    def test_this_computer(self):
        computer = look(measure=True)
        self.assertGreater(computer.memory, 0)
        self.assertLessEqual(computer.available, computer.memory)
        self.assertTrue(fit.advise(computer).best.words())


if __name__ == "__main__":
    unittest.main()
