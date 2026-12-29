"""Starting, stopping, falling back, cancelling, and never leaving the engine behind."""

import errno
import hashlib
import http.server
import io
import json
import os
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from manyhands import engine, fetch, probe  # noqa: E402
from tests.pace import SLOW  # noqa: E402
from manyhands.client import Cancel, EngineError, Stopped  # noqa: E402
from tests import fake_engine  # noqa: E402


def running(marker):
    windows = ["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"]
    out = subprocess.run(windows if os.name == "nt" else ["ps", "-axo", "pid=,command="], stdout=subprocess.PIPE).stdout.decode("utf-8", "replace")
    return any(marker in line and "fake_engine.py" in line for line in out.splitlines())


class Starting(unittest.TestCase):  # slow
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.home = Path(self.folder.name)
        self.model = self.home / f"model-{os.getpid()}-{id(self)}.gguf"
        self.model.write_bytes(b"x")
        self.engine = engine.Engine(fake_engine.program(self.home), self.home)
        os.environ.pop("FAKE_ENGINE", None)

    def tearDown(self):
        self.engine.stop()
        os.environ.pop("FAKE_ENGINE", None)
        self.folder.cleanup()

    def test_start_ask_stop(self):
        client = self.engine.start(self.model, engine.Settings())
        heard = []
        reply = client.chat([{"role": "user", "content": "SAY(hello big world)"}], listen=lambda k, t: heard.append(t))
        self.assertEqual((reply.text, reply.finish, reply.tokens_out), ("hello big world", "stop", 3))
        self.assertEqual("".join(heard), "hello big world")
        self.assertEqual(client.count("one two three"), 3)
        self.assertTrue(running(self.model.name) or os.name == "nt")
        self.engine.stop()
        time.sleep(0.2)
        self.assertFalse(running(self.model.name))

    def test_only_we_can_talk_to_it(self):
        client = self.engine.start(self.model, engine.Settings())
        client.key = "wrong"
        with self.assertRaises(EngineError) as caught:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(caught.exception.code, 401)
        args = client.call("GET", "/state")["args"]
        self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
        self.assertIn("--offline", args)
        self.assertFalse(any("key" in a.lower() for a in args), "the key must not be on the command line")

    def test_waits_for_loading(self):
        os.environ["FAKE_ENGINE"] = "slow-start"
        start = time.monotonic()
        self.engine.start(self.model, engine.Settings())
        self.assertGreater(time.monotonic() - start, 0.8)

    def test_steps_down_when_memory_is_short(self):
        os.environ["FAKE_ENGINE"] = "oom-until-cpu"
        said = []
        self.engine.start(self.model, engine.Settings(context=32768), say=said.append)
        self.assertFalse(self.engine.settings.graphics)
        self.assertTrue(any("graphics" in s for s in said))
        self.assertIn("there is not enough free memory", self.engine.notes)

    def test_gives_a_reason(self):
        os.environ["FAKE_ENGINE"] = "unknown"
        with self.assertRaisesRegex(engine.StartError, "does not know this kind of model"):
            self.engine.start(self.model, engine.Settings())
        os.environ["FAKE_ENGINE"] = "crash"
        with self.assertRaises(engine.StartError):
            self.engine.start(self.model, engine.Settings())
        self.assertFalse(running(self.model.name))

    def test_a_chip_that_the_engine_refuses(self):
        """Asking for less memory would not help, so nobody tries that: the caller starts it on the processor."""
        with mock.patch.dict(os.environ, {"FAKE_ENGINE": "no-graphics"}):
            said = []
            with self.assertRaises(engine.NoGraphics):
                self.engine.start(self.model, engine.Settings(), say=said.append)
            self.assertEqual(said, [])
            self.engine.start(self.model, engine.Settings(graphics=False))
            self.assertTrue(self.engine.alive)

    def test_which_chips_it_can_use(self):
        for found, names in (("Vulkan0: AMD Radeon RX 6600 (RADV NAVI23) (8176 MiB, 7890 MiB free)", ["AMD Radeon RX 6600 (RADV NAVI23)"]),
                             ("Vulkan0: Intel(R) UHD Graphics 620 (4096 MiB, 4000 MiB free); BLAS: Accelerate (0 MiB, 0 MiB free); Vulkan1: NVIDIA GeForce MX150 (2048 MiB, 2000 MiB free)",
                              ["Intel(R) UHD Graphics 620", "NVIDIA GeForce MX150"]), (";", [])):
            with mock.patch.dict(os.environ, {"FAKE_DEVICES": found}):
                self.assertEqual(engine.devices(self.engine.program), names)
        self.assertIsNone(engine.devices(self.home / "nothing"))
        self.assertIsNone(engine.devices(Path(sys.executable)), "a program that does not know the question")

    @unittest.skipIf(os.name == "nt", "folders are not forbidden that way there")
    def test_a_folder_that_programs_may_not_run_from(self):
        self.engine.program.chmod(0o644)
        with self.assertRaisesRegex(engine.StartError, "MANYHANDS_HOME can name another folder"):
            self.engine.start(self.model, engine.Settings())

    def test_cancel_stops_waiting_and_writing(self):
        client = self.engine.start(self.model, engine.Settings())
        for question in ("WAIT(5) hi", "LONG(2000)"):
            cancel = Cancel()
            threading.Timer(0.3, cancel.stop).start()
            start = time.monotonic()
            with self.assertRaises(Stopped):
                client.chat([{"role": "user", "content": question}], limit=5000, cancel=cancel)
            self.assertLess(time.monotonic() - start, 1.5 * SLOW, question)

    def test_broken_answers_are_noticed(self):
        client = self.engine.start(self.model, engine.Settings())
        with self.assertRaises(EngineError) as caught:
            client.chat([{"role": "user", "content": "BREAK"}])
        self.assertTrue(caught.exception.retry)
        with self.assertRaises(EngineError) as caught:
            client.chat([{"role": "user", "content": "REFUSE"}])
        self.assertFalse(caught.exception.retry)
        self.assertIn("context size", str(caught.exception))
        self.assertTrue(client.chat([{"role": "user", "content": "LONG(50)"}], limit=5).cut_off)

    def test_measure(self):
        speed = engine.measure(self.engine.start(self.model, engine.Settings()), 3)
        self.assertGreater(speed.read, 0)
        self.assertEqual(speed.lanes, 3)

    def test_engine_dies_with_the_program(self):
        """Even kill -9 of the main program must not leave an engine holding gigabytes."""
        code = (f"import sys, time; sys.path.insert(0, {str(ROOT)!r})\n"
                f"from manyhands import engine\n"
                f"e = engine.Engine({str(self.engine.program)!r}, {str(self.home)!r})\n"
                f"e.start({str(self.model)!r}, engine.Settings()); print('up', flush=True); time.sleep(60)\n")
        main = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
        self.assertEqual(main.stdout.readline().strip(), b"up")
        self.assertTrue(running(self.model.name))
        main.kill()
        main.wait()
        main.stdout.close()
        end = time.monotonic() + 20
        while running(self.model.name) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertFalse(running(self.model.name), "the engine was left behind")


class Choosing(unittest.TestCase):
    def pc(self, system="linux", arch="x64", gpus=(), vulkan=False):
        return probe.Computer(system, arch, "cpu", 4, 8, [], 8 << 30, 4 << 30, gpus=list(gpus), vulkan=vulkan)

    def test_every_common_computer_gets_an_engine(self):
        intel = probe.Gpu("intel", "UHD", None, True)
        self.assertEqual(engine.pick_build(self.pc()).key, "linux-x64-cpu")
        self.assertEqual(engine.pick_build(self.pc(gpus=[intel], vulkan=True)).key, "linux-x64-vulkan")
        self.assertEqual(engine.pick_build(self.pc(gpus=[intel])).key, "linux-x64-cpu")
        self.assertEqual(engine.pick_build(self.pc(arch="arm64")).key, "linux-arm64-cpu")
        self.assertEqual(engine.pick_build(self.pc("windows")).key, "windows-x64-cpu")
        self.assertEqual(engine.pick_build(self.pc("windows", "arm64")).key, "windows-arm64-cpu")
        self.assertEqual(engine.pick_build(self.pc("macos", "arm64")).key, "macos-arm64-metal")
        self.assertEqual(engine.pick_build(self.pc("macos", "x64")).key, "macos-x64-cpu")
        self.assertIsNone(engine.pick_build(self.pc("linux", "x86")))

    def test_engine_list_is_complete(self):
        for key, item in engine.builds()["builds"].items():
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$", key)
            self.assertTrue(fetch.allowed(item["url"]) and item["tag"] in item["url"] and 5e6 < item["size"] < 60e6, key)

    def test_reasons_in_words(self):
        for log, code, words, less in (("", 3221225781, "Visual C++ runtime", False), ("", -1073741515, "Visual C++ runtime", False), ("", 3221225501, "processor is too old", False), ("", 132, "processor is too old", False),
                                       ("", 137, "memory ran out", True), ("", 1, "(code 1)", True), ("could not start the engine: [Errno 13] Permission denied: 'x'", 127, "MANYHANDS_HOME", False),
                                       ("could not start the engine: [Errno 8] Exec format error", 127, "could not run the engine", False),
                                       ("llama-server: /lib/libc.so.6: version `GLIBC_2.38' not found (required by llama-server)", 1, "system is too old", False),
                                       ("dyld: Symbol not found ... (built for newer macOS version 13.3 than running OS)", 134, "system is too old", False),
                                       ("ggml_vulkan: Failed to allocate pinned memory\nvk::Device::allocateMemory: ErrorOutOfDeviceMemory", 1, "not enough free memory", True),
                                       ("error while loading shared libraries: libgomp.so.1: cannot open shared object file", 127, "system library is missing", False)):
            said, help_ = engine.explain(log, code)
            self.assertEqual((words in said, help_), (True, less), said)

    def test_the_exit_codes_of_windows_arrive(self):
        """Windows counts up to 2**32, and the program that watches the engine must hand its code on."""
        import ctypes
        from manyhands import keeper
        for code in (0, 1, 3221225781, 3221225501):
            with tempfile.TemporaryDirectory() as box, mock.patch.object(sys, "argv", ["keeper", str(Path(box) / "log"), "x"]), mock.patch.object(keeper.subprocess, "Popen") as start, \
                    mock.patch.object(keeper.os, "read", lambda *_: b""), mock.patch.object(keeper.signal, "signal"), mock.patch.object(keeper, "stop"), \
                    mock.patch.object(keeper, "Group"):    # else this test would put itself into the group
                start.return_value.wait.return_value = code
                handed = keeper.main()
            self.assertEqual(ctypes.c_int(handed).value, handed)
            self.assertEqual(engine.explain("", handed % 2 ** 32), engine.explain("", code))

    def test_ladder_ends_small(self):
        last = list(engine.gentler(engine.Settings(context=65536, slots=8)))[-1][0]
        self.assertEqual((last.slots, last.context, last.graphics, last.repack), (1, 4096, False, False))


class Site(http.server.BaseHTTPRequestHandler):
    data, cut, resume = b"", 0, True

    def log_message(self, *_):
        pass

    def do_GET(self):
        begin = 0
        asked = self.headers.get("Range")
        if asked and self.resume:
            begin = int(asked.split("=")[1].split("-")[0])
        self.send_response(206 if begin else 200)
        self.send_header("Content-Length", str(len(self.data) - begin))
        self.end_headers()
        end = len(self.data)
        if Site.cut:
            end, Site.cut = min(end, begin + Site.cut), 0
        try:
            self.wfile.write(self.data[begin:end])
        except ConnectionError:
            pass


class Downloads(unittest.TestCase):  # slow
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.home = Path(self.folder.name)
        Site.data, Site.cut, Site.resume = os.urandom(3_000_000), 0, True
        self.server = fake_engine.Server(("127.0.0.1", 0), Site)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.digest = hashlib.sha256(Site.data).hexdigest()
        port = self.server.server_address[1]
        self.asked = []

        def opener(url, headers, timeout):               # the real address rules stay in force; only the wire is local
            import urllib.request
            self.asked.append(headers)
            return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/", headers=headers), timeout=timeout)
        self.opener = opener

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.folder.cleanup()

    def get(self, digest=None, size=None, **more):
        return fetch.download("https://github.com/x", self.home / "f.bin", size or len(Site.data), digest or self.digest,
                              opener=self.opener, **more)

    def test_plain(self):
        self.assertEqual(self.get().read_bytes(), Site.data)
        self.get()
        self.assertEqual(len(self.asked), 1, "a finished file is not fetched again")

    def test_broken_connection_resumes(self):
        Site.cut = 1_200_000
        self.assertEqual(self.get().read_bytes(), Site.data)
        self.assertEqual(self.asked[1], {"Range": "bytes=1200000-"})

    def test_site_without_resume(self):
        Site.cut, Site.resume = 1_200_000, False
        self.assertEqual(self.get().read_bytes(), Site.data)

    def test_wrong_file_is_thrown_away(self):
        with self.assertRaisesRegex(fetch.FetchError, "not the one expected"):
            self.get(digest="0" * 64)
        with self.assertRaisesRegex(fetch.FetchError, "bigger than expected"):
            self.get(size=1000)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_certificates_of_the_system(self):
        """Python from python.org knows none on a Mac until its own script was run."""
        with mock.patch.object(ssl, "create_default_context", lambda: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)):
            context = fetch._trust()
        self.assertEqual(bool(context.cert_store_stats()["x509_ca"]), any(map(os.path.isfile, fetch.BUNDLES)))
        self.assertTrue(context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED)

    def test_a_secure_connection_that_cannot_be_checked(self):
        """Trying again would change nothing, and "try again later" would be a wrong hint."""
        def opener(url, headers, timeout):
            self.asked.append(headers)
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate"))
        self.opener = opener
        with self.assertRaisesRegex(fetch.FetchError, "really talking to github.com.*virus scanner"):
            self.get()
        self.assertEqual(len(self.asked), 1)

    def test_a_full_disk_keeps_what_arrived(self):
        def full(done, total):
            if done > 2_000_000:
                raise OSError(errno.ENOSPC, "No space left on device")
        with self.assertRaisesRegex(fetch.FetchError, "the disk is full. What has arrived is kept"):
            self.get(progress=full)
        self.assertGreater((self.home / "f.bin.part").stat().st_size, 1_000_000)
        self.assertEqual(self.get().read_bytes(), Site.data)
        self.assertIn("Range", self.asked[-1], "it went on where it stopped")

    def test_a_disk_for_small_files_only(self):
        def limit(done, total):
            if done > 2_000_000:
                raise OSError(errno.EFBIG, "File too large")
        with self.assertRaisesRegex(fetch.FetchError, "cannot hold a single file of .* on another disk"):
            self.get(progress=limit)
        self.assertEqual(len(self.asked), 1, "trying again would change nothing")

    def test_only_known_sites(self):
        for url in ("http://github.com/x", "https://github.com.evil.example/x", "https://evilgithub.com/x", "file:///etc/passwd"):
            self.assertFalse(fetch.allowed(url), url)
        for url in ("https://github.com/a", "https://release-assets.githubusercontent.com/a", "https://cas-bridge.xethub.hf.co/a"):
            self.assertTrue(fetch.allowed(url), url)

    def test_cancel_keeps_what_arrived(self):
        stop = threading.Event()
        with self.assertRaises(fetch.Cancelled):
            self.get(cancel=stop, progress=lambda done, total: stop.set())
        self.assertTrue((self.home / "f.bin.part").exists())

    def test_archives(self):
        tar = self.home / "a.tar.gz"
        with tarfile.open(tar, "w:gz") as box:
            item = tarfile.TarInfo("b/llama-server"); item.size, item.mode = 2, 0o755
            box.addfile(item, io.BytesIO(b"hi"))
            link = tarfile.TarInfo("b/lib.so"); link.type, link.linkname = tarfile.SYMTYPE, "llama-server"
            box.addfile(link)
        out = fetch.unpack(tar, self.home / "out")
        self.assertEqual((out / "b/lib.so").read_bytes(), b"hi")
        self.assertTrue(os.name == "nt" or (out / "b/llama-server").stat().st_mode & stat.S_IXUSR)

    def test_hostile_archives(self):
        def tar_with(name, kind=tarfile.REGTYPE, link=""):
            path = self.home / "bad.tar.gz"
            with tarfile.open(path, "w:gz") as box:
                item = tarfile.TarInfo(name); item.type, item.linkname = kind, link
                box.addfile(item)
            return path
        for case in (("../evil",), ("/tmp/evil",), ("C:/evil",), ("a", tarfile.SYMTYPE, "../../etc/passwd"),
                     ("a", tarfile.SYMTYPE, "/etc/passwd"), ("a", tarfile.LNKTYPE, "/etc/passwd"), ("a", tarfile.CHRTYPE)):
            with self.assertRaises(fetch.FetchError, msg=case):
                fetch.unpack(tar_with(*case), self.home / "out")
        bad = self.home / "bad.zip"
        with zipfile.ZipFile(bad, "w") as box:
            box.writestr("..\\..\\evil.txt", "x")
        with self.assertRaises(fetch.FetchError):
            fetch.unpack(bad, self.home / "out")
        bad.write_bytes(b"not a zip")
        with self.assertRaises(fetch.FetchError):
            fetch.unpack(bad, self.home / "out")
        self.assertFalse((self.home / "out").exists())


if __name__ == "__main__":
    unittest.main()
