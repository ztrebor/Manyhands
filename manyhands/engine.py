"""Install, start, watch and stop the engine (llama.cpp's llama-server, MIT licence, unchanged).

The engine already knows how to spread one model over graphics card, processor, memory and disk.
This file decides how to ask for it on this computer, and when a start fails it asks for less
instead of giving up.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Dict, FrozenSet, Iterator, List, Optional, Tuple

from . import fetch
from .client import Cancel, Client, EngineError
from .probe import Computer

HERE = Path(__file__).resolve().parent
MIB = 1024 ** 2


@dataclass(frozen=True)
class Settings:
    context: int = 8192               # tokens for all conversations together
    slots: int = 4                    # answers written at the same time
    graphics: bool = True             # let the engine use a graphics chip when there is one
    cache: int = 512                  # MiB of memory to remember texts already read
    threads: int = 0                  # for writing; 0: the engine decides
    threads_read: int = 0             # for reading; 0: as many as for writing
    spare: int = 1024                 # MiB of graphics memory to leave free
    sleep: int = 0                    # seconds without work after which the model leaves the memory
    repack: bool = True               # keep a second copy of the model, arranged for faster work on the processor
    step: int = 2048                  # tokens read in one go; the engine notices Stop only between two steps
    flash: bool = True                # a shortcut in the calculation that Intel's built-in graphics do slower


@dataclass(frozen=True)
class Build:
    key: str
    file: str
    size: int
    sha256: str
    url: str
    tag: str


class StartError(Exception):
    """The engine could not be started at all. The message says what was tried."""


class NoGraphics(StartError):
    """The engine runs here, but not with this graphics chip."""


def builds() -> dict:
    return json.loads((HERE / "engines.json").read_text(encoding="utf-8"))


def _order(computer: Computer) -> List[str]:
    """The builds for this computer, the best one first."""
    base = f"{computer.system}-{computer.arch}"
    if base == "windows-arm64" and re.search(r"\b(?:8cx|8c|7c|SQ[123]|835|845|850)\b", computer.cpu):
        # The build for Windows on ARM uses instructions these chips do not have. Windows 11 also runs the one for Intel and AMD.
        return ["windows-x64-cpu"] if _numbers(computer.version) >= (22000,) else []
    order = [f"{base}-metal"]
    if computer.vulkan and any(g.vendor != "apple" for g in computer.gpus):
        order.append(f"{base}-vulkan")
    return order + [f"{base}-cpu"]


def _numbers(version: str) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def pick_build(computer: Computer) -> Optional[Build]:
    """The official engine for this computer, or None when there is none that runs on it."""
    data = builds()["builds"]
    for key in _order(computer):
        item = data.get(key)
        # A version that could not be read does not stand in the way: the start will tell.
        if item and (not computer.version or _numbers(computer.version) >= _numbers(item["needs"])):
            return Build(key, item["file"], item["size"], item["sha256"], item["url"], item["tag"])
    return None


def why_none(computer: Computer) -> str:
    """Why pick_build() found nothing, in words for the person."""
    least = next((item["needs"] for key, item in builds()["builds"].items() if key in _order(computer)), "")
    if computer.system == "macos" and least:
        return f"the engine needs macOS {least} or newer, and this Mac has {computer.version}"
    if computer.system == "windows" and least:
        return "the engine needs Windows 10 or newer"
    if computer.system == "windows" and computer.arch == "arm64":
        return "the engine needs a newer processor than this one, or Windows 11"
    if computer.system == "linux" and least and computer.version == "0":
        return "the engine needs a Linux with the usual C library (glibc), and this one has another"
    if computer.system == "linux" and least:
        known = "Debian 13, Ubuntu 24.04 or Fedora 39" if computer.arch == "arm64" else "Debian 12, Ubuntu 22.04 or Fedora 35"
        return f"this Linux is too old for the engine, which needs {known}, or newer"
    return f"there is no ready-made engine for this kind of computer ({computer.system}, {computer.arch})"


def program_name() -> str:
    return "llama-server.exe" if os.name == "nt" else "llama-server"


def find_program(folder: Path) -> Optional[Path]:
    """llama-server somewhere below a folder (its place in the archive has changed over time)."""
    if not folder.is_dir():
        return None
    found = sorted(folder.rglob(program_name()), key=lambda p: len(p.parts))
    return found[0] if found else None


def install(build: Build, home: Path, progress: Optional[fetch.Progress] = None, cancel=None) -> Path:
    """Download and unpack the engine once. The caller has asked the person first."""
    folder = home / "engine" / f"{build.tag}-{build.key}"
    program = find_program(folder)
    if program:
        return program
    archive = fetch.download(build.url, home / "downloads" / build.file, build.size, build.sha256, progress, cancel)
    fetch.unpack(archive, folder)
    program = find_program(folder)
    if not program:
        raise fetch.FetchError("the engine's archive does not contain the engine")
    archive.unlink(missing_ok=True)
    return program


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


_options: Dict[str, FrozenSet[str]] = {}


def options(program: Path) -> FrozenSet[str]:
    """The options this engine knows. Engines differ in age, and an unknown option would stop the start."""
    key = str(program)
    if key not in _options:
        try:
            done = subprocess.run([key, "--help"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
                                  creationflags=0x08000000 if os.name == "nt" else 0)
            found = frozenset(re.findall(r"--[a-z][a-z0-9-]+", done.stdout.decode("utf-8", "replace")))
        except (OSError, subprocess.SubprocessError):
            return frozenset()
        if not found:
            return found
        _options[key] = found
    return _options[key]


def devices(program: Path) -> Optional[List[str]]:
    """The names of the graphics chips this engine can use, or None when it does not say."""
    try:
        done = subprocess.run([str(program), "--list-devices"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
                              creationflags=0x08000000 if os.name == "nt" else 0)
        said = done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if "Available devices" not in said:
        return None
    # "  Vulkan0: AMD Radeon RX 6600 (RADV NAVI23) (8176 MiB, 7890 MiB free)"
    return [name for kind, name in re.findall(r"^\s+(\w+): (.+?)(?: \(\d+ MiB, \d+ MiB free\))?\s*$", said, re.M) if not re.match(r"BLAS|CPU|RPC", kind)]


def arguments(program: Path, model: Path, port: int, settings: Settings, known: FrozenSet[str] = frozenset()) -> List[str]:
    """The engine's command line. Everything stays on this computer and nothing is fetched.

    `known`: options of this engine; what not every engine has is only used when it stands there.
    """
    out = [
        str(program), "--model", str(model), "--host", "127.0.0.1", "--port", str(port),
        "--offline", "--no-ui", "--cors-origins", "localhost", "--no-slots",
        "--ctx-size", str(settings.context), "--parallel", str(settings.slots), "--kv-unified",
        "--cache-ram", str(settings.cache), "--fit", "on", "--fit-target", str(settings.spare),
        "--fit-ctx", str(settings.context), "--log-colors", "off",
        "--batch-size", str(settings.step), "--ubatch-size", str(min(512, settings.step)),
    ]
    if "--no-chat-input-special" in known:                   # text from a file can never be taken for the model's own marks
        out += ["--no-chat-input-special"]
    if "--ctx-checkpoints" in known:
        out += ["--ctx-checkpoints", "4"]
    if not settings.flash:
        out += ["--flash-attn", "off"]
    if settings.threads:
        out += ["--threads", str(settings.threads)]
    if settings.threads_read:
        out += ["--threads-batch", str(settings.threads_read)]
    if not settings.graphics:
        out += ["--device", "none", "--gpu-layers", "0"]
    if settings.sleep:
        out += ["--sleep-idle-seconds", str(settings.sleep)]
    if not settings.repack:
        out += ["--no-repack"]
    return out


def gentler(settings: Settings) -> Iterator[Tuple[Settings, str]]:
    """Ever smaller requests, for when a start fails."""
    now = settings
    if now.repack and not now.graphics:
        now = replace(now, repack=False)
        yield now, "without the second copy of the model"
    if now.slots > 1 or now.context > 8192:
        now = replace(now, slots=max(1, now.slots // 2), context=max(min(4096, now.context), now.context // 2), cache=min(now.cache, 256))
        yield now, "with less room for long conversations"
    if now.graphics:
        now = replace(now, graphics=False, repack=False)
        yield now, "without the graphics chip"
    if now.context > 4096 or now.slots > 1:
        now = replace(now, slots=1, context=min(4096, now.context), cache=0)
        yield now, "with the smallest settings"


REFUSED = "the engine cannot use this graphics chip"
# What the engine writes when something is wrong -> (words for the person, does asking for less help?)
_TROUBLE = [
    (r"could not start the engine: .*(?:Permission denied|Access is denied|WinError 5\b)",
     "the system does not allow the engine to run from the folder where this program keeps its files. MANYHANDS_HOME can name another folder", False),
    (r"could not start the engine: ", "the system could not run the engine", False),
    (r"GLIBC(?:XX)?_[\d.]+' not found|newer than running OS|built for newer macOS", "this system is too old for this engine", False),
    (r"Unsupported device|does not support 16-bit storage", REFUSED, False),
    (r"unknown model architecture|unsupported model architecture|unknown pre-tokenizer", "this engine does not know this kind of model yet", False),
    (r"out of memory|OutOfDeviceMemory|failed to allocate|unable to allocate|cannot allocate|insufficient memory|bad_alloc|failed to fit",
     "there is not enough free memory", True),
    (r"tensor .* data is not within the file bounds|corrupted or incomplete|invalid magic|failed to read", "the model file is damaged; download it again", False),
    (r"error while loading shared libraries|Library not loaded|cannot open shared object", "a system library is missing", False),
    (r"address already in use|couldn't bind|bind.*failed", "the network port was taken", True),
]


def explain(log: str, code: Optional[int]) -> Tuple[str, bool]:
    for pattern, words, less in _TROUBLE:
        if re.search(pattern, log, re.I):
            return words, less
    if code in (3221225781, -1073741515, 3221225785, -1073741511):
        return "Windows lacks a part the engine needs, Microsoft's Visual C++ runtime. Install it from https://aka.ms/vc14/vc_redist.x64.exe and start the model again", False
    if code in (132, 4, -4, 3221225501, -1073741795):
        return "this processor is too old for this engine", False
    if code in (137, 9, -9):
        return "the system stopped the engine, most likely because memory ran out", True
    return f"the engine stopped while starting (code {code})", True


class Engine:
    """One running engine process. Only this program can talk to it: it listens on this computer only and wants a key."""

    def __init__(self, program: Path, home: Path, log: str = "engine.log"):
        self.program, self.log = Path(program), Path(home) / "logs" / log
        self.process: Optional[subprocess.Popen] = None
        self.client: Optional[Client] = None
        self.settings: Optional[Settings] = None
        self.model: Optional[Path] = None
        self.notes: List[str] = []

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def _spawn(self, model: Path, settings: Settings) -> Client:
        port, key = free_port(), secrets.token_urlsafe(24)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_bytes(b"")                              # one start, one log: it cannot grow for ever
        # The key travels in the environment: a command line can be read by every program on the computer.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_ARG_", "LLAMA_API_KEY", "HF_TOKEN"))}
        env["LLAMA_API_KEY"] = key
        self.process = subprocess.Popen(
            [sys.executable, "-I", str(HERE / "keeper.py"), str(self.log)] + arguments(self.program, model, port, settings, options(self.program)),
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
            creationflags=0x08000000 if os.name == "nt" else 0)
        return Client(f"http://127.0.0.1:{port}", key)

    def _wait(self, client: Client, cancel: Optional[Cancel], patience: float) -> Optional[Tuple[str, bool]]:
        """None when the engine is ready, else what went wrong."""
        end, pause = time.monotonic() + patience, 0.05
        while time.monotonic() < end:
            if cancel and cancel.stopped:
                self.stop()
                cancel.check()
            if not self.alive:
                code = self.process.returncode if self.process else None
                return explain(self.log_text(), code)
            if client.ready():
                return None
            time.sleep(pause)
            pause = min(pause * 1.4, 0.5)
        self.stop()
        return "the engine took too long to start", True

    def log_text(self, last: int = 200_000) -> str:
        try:
            with open(self.log, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - last))
                return handle.read().decode("utf-8", "replace")
        except OSError:
            return ""

    def start(self, model, settings: Settings, say: Optional[Callable[[str], None]] = None,
              cancel: Optional[Cancel] = None, patience: float = 900.0) -> Client:
        """Start with these settings, or with the first gentler ones that work."""
        self.stop()
        self.notes = []
        tries: List[Tuple[Settings, str]] = [(settings, "")]
        steps = gentler(settings)
        while tries:
            now, how = tries.pop()
            if how and say:
                say(f"Trying again {how}.")
            client = self._spawn(Path(model), now)
            trouble = self._wait(client, cancel, patience)
            if trouble is None:
                self.client, self.settings, self.model = client, now, Path(model)
                if how:
                    self.notes.append(f"It runs {how}, because the first start did not work.")
                return client
            words, less = trouble
            self.stop()
            self.notes.append(words)
            if words == REFUSED and now.graphics:
                raise NoGraphics(words)
            following = next(steps, None) if less else None
            if following is None:
                raise StartError(words)
            tries.append(following)
        raise StartError("the engine could not be started")

    def stop(self) -> None:
        process, self.process, self.client = self.process, None, None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()                          # tells the keeper to stop the engine
        except OSError:
            pass
        try:
            process.wait(20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(5)

    def __enter__(self) -> "Engine":
        return self

    def __exit__(self, *_) -> None:
        self.stop()


@dataclass
class Speed:
    read: float                       # tokens per second when reading
    write: float                      # tokens per second when writing one answer
    together: float = 0.0             # tokens per second over several answers at once
    lanes: int = 1                    # how many at once that was measured with

    def seconds(self, tokens_in: int, tokens_out: int, lanes: int = 1) -> float:
        """How long reading and writing this much will take, roughly."""
        write = self.write if lanes <= 1 or not self.together else max(self.write, self.together)
        return tokens_in / max(self.read, 1.0) + tokens_out / max(write, 0.1)


def measure(client: Client, lanes: int = 4, cancel: Optional[Cancel] = None) -> Speed:
    """Time the running engine with real work, for as short as this computer allows: a slow one tells after a few seconds."""
    from concurrent.futures import ThreadPoolExecutor

    words = "The harbour was quiet that morning and the boats lay still while the baker opened his door. "

    def ask(tag: str, sentences: int, limit: int):
        return client.chat([{"role": "user", "content": f"[{tag}] {words * sentences}\n\nContinue this story in the same style."}],
                           limit=limit, temperature=0.7, extra={"ignore_eos": True, "cache_prompt": False}, cancel=cancel)

    first = ask("a", 6, 8)
    if first.seconds < 3:                                    # quick enough for a longer look, which is more exact
        first = ask("b", 24, 32)
    speed = Speed(first.tokens_in / max(first.read_seconds, 1e-3), first.tokens_out / max(first.write_seconds, 1e-3))
    if lanes > 1:
        start = time.monotonic()
        with ThreadPoolExecutor(lanes) as pool:
            replies = list(pool.map(lambda i: ask(f"c{i}", 1, 24), range(lanes)))
        took = max(1e-3, time.monotonic() - start - sum(r.tokens_in for r in replies) / max(speed.read, 1.0))
        speed.together, speed.lanes = sum(r.tokens_out for r in replies) / took, lanes
    return speed


def step_for(read: float) -> int:
    """The largest reading step that takes at most ten seconds: Stop must not feel broken."""
    return next((s for s in (2048, 1024, 512, 256) if s <= 10 * read), 128)


__all__ = ["Build", "Engine", "EngineError", "NoGraphics", "Settings", "Speed", "StartError", "arguments", "devices", "explain", "find_program",
           "gentler", "install", "measure", "options", "pick_build", "step_for", "why_none"]
