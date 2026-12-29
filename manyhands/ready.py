"""From "the program was started" to "a model answers": folders, downloads, start and first measurement."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import engine, fetch, fit, gguf
from .client import Cancel, Client
from .engine import Engine, Settings, Speed, StartError
from .fit import Entry
from .probe import Computer, look
from .work import Job, Model, Say

Tell = Callable[[str], None]
REFUSED_FOR = 30 * 86400          # seconds until a graphics chip that the engine could not use is tried again: a new driver may have come


def named(path: Path) -> Path:
    """A path the person wrote. The start files change to the program's folder and leave in MANYHANDS_FROM where the person is."""
    return Path(os.environ.get("MANYHANDS_FROM") or "") / path


def home() -> Path:
    """Where models and settings are kept. MANYHANDS_HOME changes it."""
    if os.environ.get("MANYHANDS_HOME"):
        return named(Path(os.environ["MANYHANDS_HOME"]).expanduser())
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Manyhands"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Manyhands"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "manyhands"


def _real(folder: Path) -> Path:
    """Windows gives Python from the Microsoft Store a private copy of the data folder. Other programs, such as the engine, only find it by its real name."""
    if os.name != "nt":
        return folder
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass                                                 # the first download will say what is wrong
    return Path(os.path.realpath(folder))


def own_model(path: Path) -> Entry:
    """An entry for a model file the person already has. Everything comes from the file itself."""
    problem = gguf.is_complete(path)
    if problem:
        raise gguf.NotAModel(problem)
    m = gguf.read(path)
    active = m.active_bytes
    reads = 2500 if m.weights < 1.2e9 else 4000 if m.weights < 2.5e9 else 6000 if m.weights < 6e9 else 8000
    return Entry(f"file:{path}", m.name or path.stem, 0, min(reads, max(1000, m.context // 2)), "your own file", "see its publisher", "", [],
                 m.weights - m.disk_weights, active, m.conversation_bytes(1), m.context, m.experts, "enable_thinking" in m.chat_template, m.copy_x64, m.copy_arm,
                 50 * fit.MIB if 0 in m.kv_heads else 0)


class Ready:
    """The program's one engine and its files."""

    def __init__(self, folder: Optional[Path] = None, computer: Optional[Computer] = None):
        self.home = _real(Path(folder or home()))
        self.computer = computer or look(str(self.home), measure=True)
        self.entries: Dict[str, Entry] = {e.key: e for e in fit.models()}
        self.engine: Optional[Engine] = None
        self.entry: Optional[Entry] = None
        self.speed: Optional[Speed] = None
        self.lanes = 1
        self.log = "engine.log"                              # two programs must not write into the same one
        self.hints: List[str] = []                           # what the person should know about this start
        self._turn = threading.Lock()                        # one start at a time
        self._see()

    # ---------------------------------------------------------------------------------- files

    def files(self, entry: Entry) -> List[Path]:
        if entry.key.startswith("file:"):
            return [Path(entry.key[5:])]
        return [self.home / "models" / f.file for f in entry.files]

    def installed(self, entry: Entry) -> bool:
        """A download gets its final name only after its checksum was right, so the size is enough here."""
        if entry.key.startswith("file:"):
            return self.files(entry)[0].is_file()
        return all(p.is_file() and p.stat().st_size == f.size for p, f in zip(self.files(entry), entry.files))

    def begun(self, entry: Entry) -> int:
        """Bytes of a download that was stopped. The next one goes on from there."""
        parts = [] if entry.key.startswith("file:") else [p.with_name(p.name + ".part") for p in self.files(entry)]
        return sum(p.stat().st_size for p in parts if p.is_file())

    def missing(self) -> Dict[str, int]:
        """Bytes that each model still needs on the disk: 0 when it is here."""
        here = {e.key: sum(f.size for p, f in zip(self.files(e), e.files) if p.is_file() and p.stat().st_size == f.size) for e in self.entries.values()}
        return {e.key: 0 if self.installed(e) else max(1, e.download - here[e.key] - self.begun(e)) for e in self.entries.values()}

    def program(self) -> Optional[Path]:
        """The engine: one the person names in MANYHANDS_ENGINE, else ours when it is installed."""
        if os.environ.get("MANYHANDS_ENGINE"):
            path = Path(os.environ["MANYHANDS_ENGINE"]).expanduser()
            # Only a name, and no such file where the person is: then it is a program the system knows.
            return path if len(path.parts) == 1 and not named(path).exists() and shutil.which(str(path)) else named(path)
        build = engine.pick_build(self.computer)
        return engine.find_program(self.home / "engine" / f"{build.tag}-{build.key}") if build else None

    def to_fetch(self, entry: Entry) -> List[Tuple[str, int, str]]:
        """What a download would bring: (file, bytes, from where). This is what the person says yes to."""
        out = []
        if self.program() is None:
            build = engine.pick_build(self.computer)
            if build is None:
                raise StartError(f"{self.no_engine()}. Whoever can build llama.cpp for it can name its llama-server in MANYHANDS_ENGINE.")
            out.append((build.file, build.size, build.url))
        for path, f in zip(self.files(entry), entry.files):
            if not (path.is_file() and path.stat().st_size == f.size):
                out.append((f.file, f.size, f.url))
        return out

    def fetch(self, entry: Entry, progress: Optional[fetch.Progress] = None, cancel: Optional[threading.Event] = None) -> None:
        """Download what is missing. The caller has the person's yes for exactly the list of to_fetch()."""
        wanted = self.to_fetch(entry)
        total, before = sum(size for _, size, _ in wanted), 0

        def part(done: int, _: int) -> None:
            if progress:
                progress(before + done, total)

        if self.program() is None:
            build = engine.pick_build(self.computer)
            assert build is not None
            hoped = fit.fit(self.computer, entry)
            engine.install(build, self.home, part, cancel)
            before += build.size
            self._see()                                      # now the engine can say whether it can use the graphics chip
            real = fit.fit(self.computer, entry)
            if real.wait > max(fit.GOOD, 1.5 * hoped.wait) or real.room in ("tight", "no") and hoped.room not in ("tight", "no"):
                raise StartError(f"The engine is here, but it cannot use this computer's graphics chip. Without it, {entry.name} is {real.words()}. "
                                 "So it was not downloaded: please choose again.")
        for path, f in zip(self.files(entry), entry.files):
            if not (path.is_file() and path.stat().st_size == f.size):
                fetch.download(f.url, path, f.size, f.sha256, part, cancel)
                before += f.size

    def remove(self, entry: Entry) -> int:
        """Delete a downloaded model. Files of the person's own are never touched. Returns the bytes freed."""
        freed = 0
        if entry.key.startswith("file:"):
            return 0
        if self.entry and self.entry.key == entry.key:
            self.stop()
        for path in self.files(entry):
            for file in (path, path.with_name(path.name + ".part")):
                if file.is_file():
                    freed += file.stat().st_size
                    file.unlink()
        return freed

    def no_engine(self) -> str:
        """Why nothing can run here, or "" when there is an engine for this computer."""
        return "" if self.program() or engine.pick_build(self.computer) else engine.why_none(self.computer)

    # ---------------------------------------------------------------------------- what we learned

    def _see(self) -> None:
        """Which graphics chips can the engine really use? A chip may lack a driver, and some engines have no graphics part."""
        program, c = self.program(), self.computer
        if c.devices is not None or program is None or not fit.usable_graphics(c) or c.system == "macos":
            return
        build = None if os.environ.get("MANYHANDS_ENGINE") else engine.pick_build(c)
        plain, refused = bool(build and build.key.endswith("-cpu")), self._profile().get("refused")
        no = isinstance(refused, dict) and refused.get("chips") == self._chips(program) and 0 <= time.time() - refused.get("at", 0) < REFUSED_FOR
        self.computer = replace(c, devices=[] if plain or no else engine.devices(program))

    def _chips(self, program: Path) -> List[str]:
        """The engine and the graphics chips: with another one of them, everything is found out anew."""
        return [str(program)] + [g.name for g in self.computer.gpus]

    def _profile(self) -> Dict[str, Any]:
        try:
            data = json.loads((self.home / "profile.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _known(self, entry: Entry, program: Path) -> Optional[Tuple[Settings, Speed, int]]:
        """Settings and speeds measured earlier with the same engine, file, memory and graphics chips."""
        item = self._profile().get(entry.key)
        try:
            if item and item["chips"] == self._chips(program) + (self.computer.devices or []) and item["weights"] == entry.weights and item["memory"] == self.computer.memory:
                return Settings(**item["settings"]), Speed(**item["speed"]), int(item["lanes"])
        except (KeyError, TypeError, ValueError):
            pass
        return None

    def _remember(self, entry: Entry, program: Path, settings: Settings, speed: Speed, lanes: int) -> None:
        self._note(entry.key, {"chips": self._chips(program) + (self.computer.devices or []), "weights": entry.weights, "memory": self.computer.memory, "settings": asdict(settings), "speed": asdict(speed), "lanes": lanes})

    def _note(self, key: str, what: Any) -> None:
        """Keep something for the next start. When that fails, it is found out again then: no reason to stop anything."""
        data, fresh = {**self._profile(), key: what}, self.home / "profile.json.new"
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            fresh.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(fresh, self.home / "profile.json")
        except OSError:
            pass

    def measured(self) -> Dict[str, Speed]:
        """Real speeds of the models that ran here before."""
        program = self.program()
        out: Dict[str, Speed] = {}
        for entry in self.entries.values():
            known = self._known(entry, program) if program else None
            if known:
                out[entry.key] = known[1]
        return out

    # ---------------------------------------------------------------------------------- running

    def start(self, entry: Entry, tell: Tell = lambda _: None, cancel: Optional[Cancel] = None, again: bool = False) -> None:
        """Start a model. The first time on this computer, find out what runs best and remember it."""
        with self._turn:
            if self.engine and self.engine.alive and self.entry and self.entry.key == entry.key and not again:
                return
            self._stop()
            program = self.program()
            if program is None or not self.installed(entry):
                raise StartError("the engine or the model is not downloaded yet")
            self.computer = replace(look(str(self.home)), copy_speed=self.computer.copy_speed, devices=self.computer.devices)
            self._see()
            running, file = Engine(program, self.home, self.log), self.files(entry)[0]
            known = None if again else self._known(entry, program)
            if known and known[0].graphics and self.computer.devices == []:
                known = None                                 # it was measured with a chip that cannot be used any more
            wish = known[0] if known else fit.fit(self.computer, entry).settings
            use, note = self._fitting(entry, wish)
            try:
                tell(f"Starting {entry.name}." if known else f"Starting {entry.name} for the first time and measuring its speed.")
                try:
                    running.start(file, use, tell, cancel)
                except engine.NoGraphics:                    # it only finds out while starting: then the processor does the work, today and later
                    self._note("refused", {"chips": self._chips(program), "at": int(time.time())})
                    self.computer, known = replace(self.computer, devices=[]), None
                    wish = fit.fit(self.computer, entry).settings
                    use, note = self._fitting(entry, wish)
                    running.start(file, use, tell, cancel)
                if known and running.settings == use:
                    speed, lanes = known[1], known[2]
                else:
                    speed, lanes, best = self._measure(running, entry, tell, cancel)
                    # A day on which only a smaller start worked says nothing about other days.
                    if best and replace(use, repack=wish.repack) == wish:
                        self._remember(entry, program, replace(best, step=wish.step if best.graphics else engine.step_for(speed.read)), speed, lanes)
            except BaseException:
                running.stop()
                raise
            self.hints = ([note] if note else []) + running.notes + self._too_slow(entry, speed)
            self.engine, self.entry, self.speed, self.lanes = running, entry, speed, lanes

    def _fitting(self, entry: Entry, wish: Settings) -> Tuple[Settings, str]:
        """Ask for less when memory is short right now. The engine would not notice: the computer would only become very slow."""
        found, gpu = fit.fit(self.computer, entry, wish), fit.usable_graphics(self.computer)
        if found.where == "graphics":
            return wish, ""
        card = gpu.memory - wish.spare * fit.MIB if found.where == "graphics and memory" and gpu and gpu.memory else 0
        free, note = self.computer.available + card - fit.reserve(self.computer), ""
        use = wish
        for use in (wish, replace(wish, cache=0), replace(wish, cache=0, slots=max(1, wish.slots // 2), context=max(min(4096, wish.context), wish.context // 2)),
                    replace(wish, cache=0, slots=1, context=min(4096, wish.context))):
            if fit.needs(entry, use) <= free:
                break
        else:
            note = f"Little memory is free, so this may be slow. Closing other programs helps: about {(fit.needs(entry, use) - free) / fit.GIB:.1f} GB more would be good."
        if use.repack and not use.graphics and fit.needs(entry, use) + fit.copy(self.computer, entry, use) > self.computer.available:
            use = replace(use, repack=False)
        return use, note

    def _too_slow(self, entry: Entry, speed: Speed) -> List[str]:
        """The first real measurement can show that a model is too much for this computer."""
        if speed.write >= 5 and speed.seconds(600, 200) <= 60:
            return []
        smaller = [e for e in self.entries.values() if e.active < 0.75 * entry.active and fit.fit(self.computer, e).room in ("now", "after closing programs")]
        if not smaller:
            return []
        other = max(smaller, key=lambda e: e.quality)
        return [f"This model is slow on this computer. {other.name} would answer about {entry.active / other.active:.1f} times as fast."]

    def _measure(self, running: Engine, entry: Entry, tell: Tell, cancel: Optional[Cancel]) -> Tuple[Speed, int, Optional[Settings]]:
        """(speed, answers at the same time, the best settings or None when the start needed gentler ones)."""
        assert running.client and running.settings
        settings = running.settings
        asked_for = not running.notes
        speed = engine.measure(running.client, settings.slots, cancel)
        gpu = fit.usable_graphics(self.computer)
        if settings.graphics and gpu and gpu.shared and gpu.vendor != "apple":
            # Built-in graphics often read faster but write slower than the processor. Only a test tells.
            tell("Trying it on the processor alone, to keep whichever is faster.")
            file = self.files(entry)[0]
            plain = replace(settings, graphics=False, flash=True)
            running.start(file, plain, tell, cancel)
            alone = engine.measure(running.client, plain.slots, cancel)
            if alone.seconds(600, 200) < speed.seconds(600, 200):
                settings, speed = plain, alone
            else:
                running.start(file, settings, tell, cancel)
        lanes = settings.slots if settings.slots > 1 and speed.together >= 1.25 * speed.write else 1
        return speed, lanes, settings if asked_for else None

    def job(self, say: Optional[Say] = None, cancel: Optional[Cancel] = None, seconds: Optional[float] = None, seed: int = 1, allowed: bool = True) -> Job:
        """A new job for the running model. `allowed` False: long work has to be asked about first."""
        if not (self.engine and self.engine.alive and self.engine.client and self.engine.settings and self.entry):
            raise StartError("no model is running")
        settings = self.engine.settings
        model = Model(self.entry.name, settings.context, min(self.entry.reads_well, int(settings.context * 0.75)), self.entry.can_think)
        return Job(self.engine.client, model, self.speed, min(self.lanes, settings.slots), say, cancel, seconds, seed, allowed)

    def ending(self) -> str:
        """What happened to a model that is not there any more although nobody stopped it."""
        name = self.entry.name if self.entry else "The model"
        code = self.engine.process.returncode if self.engine and self.engine.process else None
        words = engine.explain(self.engine.log_text(20_000), code)[0] if self.engine else ""
        return f"{name} ended by itself, because there was not enough free memory." if "memory" in words else f"{name} ended by itself."

    @property
    def client(self) -> Optional[Client]:
        return self.engine.client if self.engine and self.engine.alive else None

    def _stop(self) -> None:
        running, self.engine, self.entry, self.speed = self.engine, None, None, None
        if running:
            running.stop()

    def stop(self) -> None:
        with self._turn:
            self._stop()

    def __enter__(self) -> "Ready":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()
