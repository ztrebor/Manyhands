"""What the program finds out about computers we do not have: their system files and answers are played back here."""

import ctypes
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import engine, fit, probe  # noqa: E402

G = 1024 ** 3
FLAGS = "fpu sse sse2 ssse3 fma cx16 sse4_1 sse4_2 avx f16c avx2"


class Linux(unittest.TestCase):
    def look(self, files, machine="x86_64", library="glibc 2.39", bits=8, threads=8, vulkan="libvulkan.so.1", nvidia=None):
        """A Linux computer that consists of these files. `nvidia`: what NVIDIA's own tool says, None: it is not there."""
        with tempfile.TemporaryDirectory() as box:
            for name, text in files.items():
                path = Path(box) / name.lstrip("/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

            def place(path):
                return Path(box) / str(path).lstrip("/") if str(path).startswith(("/sys", "/proc")) else Path(path)

            def library_name(_):
                if library is None:
                    raise ValueError("unrecognized configuration name")
                return library
            with mock.patch.object(probe, "Path", place), mock.patch.object(probe.platform, "machine", lambda: machine), mock.patch.object(probe.struct, "calcsize", lambda _: bits), \
                    mock.patch.object(os, "confstr", library_name, create=True), mock.patch.object(os, "sched_getaffinity", lambda _: set(range(threads)), create=True), \
                    mock.patch.object(probe.ctypes.util, "find_library", lambda _: vulkan), mock.patch.object(probe.shutil, "which", lambda _: "/usr/bin/nvidia-smi" if nvidia is not None else None), \
                    mock.patch.object(probe, "_run", lambda *_: nvidia or ""):
                return probe._linux()

    def files(self, memory=8, free=5, cores=4, twice=True, name="Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", flags=FLAGS, cards=(), **more):
        """The files of an ordinary computer; `cards`: (vendor, bytes of its own memory or None)"""
        out = {"/proc/meminfo": f"MemTotal: {memory * 1024 ** 2} kB\nMemFree: 100 kB\nMemAvailable: {free * 1024 ** 2} kB\n", "/proc/cpuinfo": f"processor : 0\nmodel name\t: {name}\nflags\t\t: {flags}\n"}
        for n in range(cores * (2 if twice else 1)):
            out[f"/sys/devices/system/cpu/cpu{n}/topology/thread_siblings_list"] = f"{n % cores},{n % cores + cores}" if twice else str(n)
        for n, (vendor, own) in enumerate(cards):
            out[f"/sys/class/drm/card{n}/device/vendor"] = vendor + "\n"
            if own is not None:
                out[f"/sys/class/drm/card{n}/device/mem_info_vram_total"] = str(own)
        return {**out, **{k.replace("__", "/"): v for k, v in more.items()}}

    def test_a_laptop(self):
        c = self.look(self.files(cards=[("0x8086", None)]))
        self.assertEqual((c.system, c.arch, c.cores, c.cores_all, c.threads, c.version, c.memory, c.available), ("linux", "x64", 4, 4, 8, "2.39", 8 * G, 5 * G))
        self.assertEqual(c.features, ["sse42", "avx", "avx2", "fma", "f16c"])
        self.assertEqual([(g.vendor, g.shared, g.memory) for g in c.gpus], [("intel", True, None)])
        self.assertEqual(engine.pick_build(c).key, "linux-x64-vulkan")
        self.assertEqual(engine.pick_build(self.look(self.files(cards=[("0x8086", None)]), vulkan=None)).key, "linux-x64-cpu", "without a Vulkan driver")

    def test_two_kinds_of_cores(self):
        files = self.files(cores=4)
        files.update({f"/sys/devices/system/cpu/cpu{n}/topology/thread_siblings_list": str(n) for n in range(8, 16)})
        files["/sys/devices/cpu_core/cpus"] = "0-7\n"
        c = self.look(files, threads=16)
        self.assertEqual((c.cores, c.cores_all, c.threads), (4, 12, 16))

    def test_a_container(self):
        """2 GB are allowed, and 1.5 of them are used, most of it by files that the system gives back at once."""
        files = self.files(memory=64, free=50, cores=16)
        files.update({"/sys/fs/cgroup/memory.max": str(2 * G), "/sys/fs/cgroup/memory.current": str(3 * G // 2), "/sys/fs/cgroup/memory.stat": f"anon 5\ninactive_anon 9\nactive_anon 9\ninactive_file {G // 4}\nactive_file {3 * G // 4}\n", "/sys/fs/cgroup/cpu.max": "250000 100000\n"})
        c = self.look(files, threads=32)
        self.assertEqual((c.memory, c.available, c.threads, c.cores), (2 * G, 3 * G // 2, 3, 3))
        old = self.files(memory=64, free=50, cores=16)
        old.update({"/sys/fs/cgroup/memory/memory.limit_in_bytes": str(4 * G), "/sys/fs/cgroup/memory/memory.usage_in_bytes": str(G), "/sys/fs/cgroup/memory/memory.stat": "total_inactive_file 0\n",
                    "/sys/fs/cgroup/cpu/cpu.cfs_quota_us": "-1", "/sys/fs/cgroup/cpu/cpu.cfs_period_us": "100000"})
        c = self.look(old, threads=32)
        self.assertEqual((c.memory, c.available, c.threads), (4 * G, 3 * G, 32))
        none = self.files()
        none.update({"/sys/fs/cgroup/memory.max": "max\n", "/sys/fs/cgroup/cpu.max": "max 100000\n"})
        self.assertEqual(self.look(none).memory, 8 * G)

    def test_systems_that_the_engine_cannot_run_on(self):
        pi = self.files(memory=8, cores=4, twice=False, name="x", flags="")
        pi["/proc/cpuinfo"] = "processor : 0\nFeatures : fp asimd evtstrm crc32 asimddp\nModel : Raspberry Pi 5 Model B Rev 1.0\n"
        for more, build, words in ((dict(machine="aarch64", library="glibc 2.41"), "linux-arm64-cpu", ""), (dict(machine="aarch64", library="glibc 2.36"), None, "Debian 13, Ubuntu 24.04"),
                                   (dict(machine="aarch64", library="glibc 2.41", bits=4), None, "linux, arm"), (dict(machine="x86_64", library="glibc 2.31"), None, "Debian 12, Ubuntu 22.04"),
                                   (dict(machine="x86_64", library="glibc 2.35"), "linux-x64-cpu", ""), (dict(machine="x86_64", library=None), None, "has another")):
            c = self.look(pi, threads=4, vulkan=None, **more)
            found = engine.pick_build(c)
            self.assertEqual(found and found.key, build, more)
            self.assertIn(words, engine.why_none(c) if not found else "")
        c = self.look(pi, threads=4, machine="aarch64", library="glibc 2.41")
        self.assertEqual((c.cpu, c.features), ("Raspberry Pi 5 Model B Rev 1.0", ["neon", "dotprod"]))

    def test_graphics_cards(self):
        for cards, nvidia, wanted in (([("0x1002", 8 * G)], None, [("amd", False, 8 * G)]), ([("0x1002", G // 2)], None, [("amd", True, None)]),
                                      ([("0x10de", None)], None, [("nvidia", False, None)]), ([("0x10de", None)], "No devices were found\n", []),
                                      ([("0x10de", None)], "", [("nvidia", False, None)]), ([("0x10de", None)], "Tesla T4, [N/A]\n", [("nvidia", False, None)]),
                                      ([("0x8086", None), ("0x10de", None)], "NVIDIA GeForce RTX 3060, 12288\n", [("nvidia", False, 12 * G), ("intel", True, None)])):
            c = self.look(self.files(cards=cards), nvidia=nvidia)
            self.assertEqual([(g.vendor, g.shared, g.memory) for g in c.gpus], wanted, (cards, nvidia))


class Windows(unittest.TestCase):
    CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"

    def look(self, cpu="Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", build=22631, cards=(), features=(38, 39, 40), native=0x8664, cores=((1, 4),), threads=8, memory=8, nvidia=None, vulkan=True):
        """A Windows computer. `cards`: (name, bytes of its own memory or None); `cores`: (kind, how many)"""
        table = {(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"): cpu}
        for n, (name, own) in enumerate(cards):
            table[(rf"{self.CLASS}\{n:04d}", "DriverDesc")] = name
            if own is not None:
                table[(rf"{self.CLASS}\{n:04d}", "HardwareInformation.qwMemorySize")] = own

        class Key(str):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def value(key, name):
            if (key, name) not in table:
                raise FileNotFoundError(name)
            return table[(str(key), name)], 1
        winreg = types.SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=lambda _, path: Key(path), QueryValueEx=value)
        entries = b"".join(bytes([0, 0, 0, 0]) + (48).to_bytes(4, "little") + bytes([1, kind]) + bytes(38) for kind, many in cores for _ in range(many))

        def status(ref):
            ref._obj.total, ref._obj.available = memory * G, memory * G // 2
            return 1

        def machine(_, process, own):
            own._obj.value = native
            return 1

        def layout(kind, room, size):
            size._obj.value = len(entries)
            if room is None:
                return 0
            ctypes.memmove(room, entries, len(entries))
            return 1

        def current():
            return 1
        kernel = types.SimpleNamespace(GlobalMemoryStatusEx=status, GetCurrentProcess=current, IsWow64Process2=machine, GetLogicalProcessorInformationEx=layout,
                                       IsProcessorFeaturePresent=lambda code: code in features)
        with tempfile.TemporaryDirectory() as root:
            if vulkan:
                (Path(root) / "System32").mkdir()
                (Path(root) / "System32" / "vulkan-1.dll").write_bytes(b"")
            with mock.patch.dict(sys.modules, {"winreg": winreg}), mock.patch.object(ctypes, "windll", types.SimpleNamespace(kernel32=kernel), create=True), \
                    mock.patch.object(sys, "getwindowsversion", lambda: types.SimpleNamespace(build=build), create=True), mock.patch.object(probe.platform, "machine", lambda: "AMD64"), \
                    mock.patch.object(os, "cpu_count", lambda: threads), mock.patch.dict(os.environ, {"SystemRoot": root}), \
                    mock.patch.object(probe.shutil, "which", lambda _: "nvidia-smi" if nvidia is not None else None), mock.patch.object(probe, "_run", lambda *_: nvidia or ""):
                return probe._windows()

    def test_a_laptop(self):
        c = self.look(cards=[("Microsoft Basic Display Adapter", None), ("Intel(R) UHD Graphics 620", 128 * 1024 ** 2)])
        self.assertEqual((c.system, c.arch, c.cores, c.cores_all, c.threads, c.version, c.memory, c.available), ("windows", "x64", 4, 4, 8, "22631", 8 * G, 4 * G))
        self.assertEqual([(g.vendor, g.name, g.shared) for g in c.gpus], [("intel", "Intel(R) UHD Graphics 620", True)])
        self.assertIn("avx2", c.features)
        self.assertEqual(engine.pick_build(c).key, "windows-x64-vulkan")
        self.assertEqual(engine.pick_build(self.look(cards=[("Intel(R) UHD Graphics 620", None)], vulkan=False)).key, "windows-x64-cpu")

    def test_two_kinds_of_cores(self):
        c = self.look("12th Gen Intel(R) Core(TM) i5-1240P", cores=((1, 4), (0, 8)), threads=16)
        self.assertEqual((c.cores, c.cores_all), (4, 12))

    def test_windows_before_2004_does_not_say_what_the_processor_can_do(self):
        for cpu, wanted in (("Intel(R) Core(TM) i7-4770 CPU @ 3.40GHz", True), ("Intel(R) Core(TM) i5-2400 CPU @ 3.10GHz", False), ("Intel(R) Core(TM) i7-3770 CPU", False), ("Intel(R) Core(TM) i5-10210U CPU", True),
                            ("AMD Ryzen 5 3600 6-Core Processor", True), ("Intel(R) Celeron(R) CPU N3050", False), ("Intel(R) Xeon(R) CPU E5-2670 v3 @ 2.30GHz", True), ("Intel(R) Xeon(R) CPU E5-2670 0 @ 2.60GHz", False)):
            self.assertEqual("avx2" in self.look(cpu, build=17763, features=()).features, wanted, cpu)
            self.assertNotIn("avx2", self.look(cpu, build=19045, features=(38,)).features, "newer versions are believed")

    def test_cards(self):
        """Windows also lists cards that were taken out. NVIDIA's own tool only names those that are there."""
        cards = [("NVIDIA GeForce RTX 3060", 12 * G), ("AMD Radeon(TM) Graphics", 512 * 1024 ** 2)]
        self.assertEqual([(g.vendor, g.shared) for g in self.look(cards=cards).gpus], [("nvidia", False), ("amd", True)])
        self.assertEqual([(g.vendor, g.memory) for g in self.look(cards=cards, nvidia="NVIDIA GeForce RTX 3060, 12288\n").gpus], [("nvidia", 12 * G), ("amd", None)])
        self.assertEqual([g.vendor for g in self.look(cards=cards, nvidia="No devices were found\n").gpus], ["amd"], "it is switched off or was taken out")
        self.assertEqual([g.vendor for g in self.look(cards=cards, nvidia="").gpus], ["nvidia", "amd"], "the tool failed: that says nothing about the card")

    def test_windows_on_arm(self):
        for cpu, build, wanted in (("Snapdragon(R) X Elite - X1E80100 - Qualcomm(R) Oryon(TM) CPU", 26100, "windows-arm64-cpu"), ("Snapdragon (TM) 8cx Gen 3 @ 3.0 GHz", 22631, "windows-x64-cpu"),
                                   ("Microsoft SQ2 @ 3.15 GHz", 19045, None)):
            c = self.look(cpu, build=build, native=0xAA64, features=(43,))
            found = engine.pick_build(c)
            self.assertEqual((c.arch, found and found.key), ("arm64", wanted), cpu)
            if not wanted:
                self.assertIn("Windows 11", engine.why_none(c))


class Mac(unittest.TestCase):
    def look(self, answers, machine="x86_64", cards=()):
        run = {"vm_stat": "Mach Virtual Memory Statistics: (page size of 4096 bytes)\nPages free: 1000.\nPages inactive: 2000.\n",
               "system_profiler": json.dumps({"SPDisplaysDataType": [{"sppci_model": name, "spdisplays_vram": vram} for name, vram in cards]})}
        with mock.patch.object(probe, "_sysctl", lambda name: str(answers.get(name, ""))), mock.patch.object(probe.platform, "machine", lambda: machine), \
                mock.patch.object(probe, "_run", lambda args, *_: run.get(Path(args[0]).name, "")):
            return probe._macos()

    def test_an_intel_mac_with_a_card_that_its_engine_cannot_use(self):
        answers = {"hw.memsize": 16 * G, "hw.physicalcpu": 6, "machdep.cpu.brand_string": "Intel(R) Core(TM) i7-9750H", "machdep.cpu.features": "SSE4.2 AVX1.0 FMA F16C",
                   "machdep.cpu.leaf7_features": "AVX2", "kern.osproductversion": "14.5", "kern.memorystatus_level": 50}
        c = self.look(answers, cards=[("AMD Radeon Pro 5300M", "4 GB"), ("Intel UHD Graphics 630", "")])
        self.assertEqual((c.arch, c.cores, c.version, c.available), ("x64", 6, "14.5", 8 * G))
        self.assertEqual([(g.vendor, g.memory) for g in c.gpus], [("amd", 4 * G), ("intel", None)])
        self.assertIsNone(fit.usable_graphics(c))
        self.assertEqual(engine.pick_build(c).key, "macos-x64-cpu")
        self.assertFalse(fit.fit(c, fit.models()[0]).settings.graphics)
        old = self.look({**answers, "kern.osproductversion": "12.7.6"})
        self.assertIsNone(engine.pick_build(old))
        self.assertEqual(engine.why_none(old), "the engine needs macOS 13.3 or newer, and this Mac has 12.7.6")

    def test_an_apple_chip(self):
        c = self.look({"hw.memsize": 24 * G, "hw.perflevel0.physicalcpu": 4, "hw.physicalcpu": 10, "machdep.cpu.brand_string": "Apple M4", "kern.osproductversion": "15.1", "sysctl.proc_translated": 1})
        self.assertEqual((c.arch, c.cores, c.cores_all, c.gpus[0].vendor), ("arm64", 4, 10, "apple"), "also under a Python for Intel")
        self.assertEqual(engine.pick_build(c).key, "macos-arm64-metal")


class Unknown(unittest.TestCase):
    def test_it_never_fails(self):
        with mock.patch.object(probe.sys, "platform", "plan9"), mock.patch.object(probe.os, "name", "other"):
            c = probe.look()
        self.assertEqual((c.system, c.memory), ("other", 4 * G))
        self.assertTrue(c.notes)
        self.assertIsNone(engine.pick_build(c))
        with mock.patch.object(probe, "_run", lambda *_: ""), mock.patch.object(probe.sys, "platform", "darwin"):
            self.assertEqual(probe.look().memory, 4 * G, "a computer whose tools say nothing")


if __name__ == "__main__":
    unittest.main()
