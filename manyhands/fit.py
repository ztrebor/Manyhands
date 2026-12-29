"""Which model does this computer run well, and how should the engine be asked to run it?

Two facts decide: does the model fit into memory, and how many bytes must be read from memory for
each written word. Both come from the model file and one short measurement of this computer. The
speeds here are only estimates for choosing; after the first start the real ones are measured.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from .engine import Settings, Speed, step_for
from .probe import Computer, Gpu, best, vendor_of

GIB = 1024 ** 3
MIB = 1024 ** 2
GOOD = 45.0                           # seconds for a quick answer (600 tokens read, 200 written) that are fine
SLOW = 120.0                          # beyond this, waiting is no fun any more
SHARE = 0.55                          # of all memory: a model that takes more leaves too little for other programs


@dataclass(frozen=True)
class File:
    file: str
    size: int
    sha256: str
    url: str


@dataclass(frozen=True)
class Entry:
    """One model of the list, with what its file says about its size and speed."""
    key: str
    name: str
    quality: int                      # published test score of the original model, for the order only
    reads_well: int                   # tokens it reads without losing facts
    purpose: str
    licence: str
    page: str
    files: List[File]
    weights: int                      # bytes in memory
    active: int                       # bytes read for each written token
    talk: int                         # bytes of memory for each token it keeps in mind
    context: int                      # the most tokens it was made for
    experts: int = 0
    can_think: bool = False
    copy_x64: int = 0                 # bytes of the second copy the engine makes on a processor
    copy_arm: int = 0
    state: int = 0                    # fixed bytes per conversation, for models that also remember in another way

    @property
    def download(self) -> int:
        return sum(f.size for f in self.files)


def models(path: Optional[Path] = None) -> List[Entry]:
    data = json.loads((path or Path(__file__).with_name("models.json")).read_text(encoding="utf-8"))
    return [Entry(m["key"], m["name"], m["quality"], m["reads_well"], m["for"], m["licence"], m["page"], [File(**f) for f in m["files"]],
                  m["weights"], m["active"], m["talk"], m["context"], m["experts"], m["can_think"], m.get("copy_x64", 0), m.get("copy_arm", 0), m.get("state", 0)) for m in data["models"]]


@dataclass
class Fit:
    entry: Entry
    where: str                        # graphics | shared graphics | processor | graphics and memory
    needs: int                        # bytes of memory while it runs
    room: str                         # now | after closing programs | tight | no
    speed: Speed
    settings: Settings
    measured: bool = False            # False: the speed is only expected

    @property
    def wait(self) -> float:
        """Seconds for a quick answer, without thinking before it."""
        return self.speed.seconds(600, 200)

    def words(self) -> str:
        """One line for the person."""
        size = f"needs {self.needs / GIB:.1f} GB of memory"
        if self.room == "no":
            return f"too big for this computer ({size})"
        pace = "quick" if self.wait < 12 else "fluent" if self.wait <= GOOD else "slow" if self.wait <= SLOW else "very slow"
        extra = {"now": "", "after closing programs": "; close some programs first", "tight": "; leaves little memory for other programs"}[self.room]
        return f"{pace}, a quick answer {'took' if self.measured else 'takes'} about {_time(self.wait)}, {size}{extra}"


def _time(seconds: float) -> str:
    return f"{max(1, round(seconds))} seconds" if seconds < 90 else f"{round(seconds / 60)} minutes"


def needs(entry: Entry, settings: Settings) -> int:
    """Memory that has to stay while it runs: the model, the conversations and the engine's work space."""
    return int(entry.weights + entry.talk * settings.context + entry.state * (settings.slots + 4) + (settings.cache + 250) * MIB)


def copy(computer: Computer, entry: Entry, settings: Settings) -> int:
    """The second copy of the model that makes a processor read faster. The first one can then leave the memory."""
    if settings.graphics or not settings.repack:
        return 0
    return entry.copy_arm if computer.arch == "arm64" else entry.copy_x64 if "avx2" in computer.features else 0


def reserve(computer: Computer) -> int:
    """Memory to leave free for everything else."""
    return int(max(0.5 * GIB, computer.memory / 8))


def usable_graphics(computer: Computer) -> Optional[Gpu]:
    """The graphics chip the engine can work with. A chip that is there may lack a driver, or be switched off."""
    if computer.system == "macos":
        return computer.best_gpu if computer.arch == "arm64" else None        # the engine for Intel Macs has no graphics part
    if not computer.vulkan:
        return None
    named = computer.devices
    return best(computer.gpus if named is None else [g for g in computer.gpus if any(vendor_of(name) == g.vendor for name in named)])


def first_settings(computer: Computer) -> Settings:
    """Careful settings for a computer, before anything was measured."""
    gpu = usable_graphics(computer)
    small, large = computer.memory < 6 * GIB, computer.memory >= 15 * GIB
    base = Settings(context=4096 if small else 16384 if large else 8192, cache=128 if small else 1024 if large else 384,
                    sleep=600 if computer.memory < 10 * GIB else 0)
    if computer.memory < 3 * GIB:                            # a very old computer: short conversations, but it runs
        base = replace(base, context=2048, cache=0)
    if gpu and (gpu.vendor == "apple" and gpu.shared or gpu.memory and not gpu.shared):
        return replace(base, slots=4)
    cores = max(1, computer.cores)
    every = max(cores, computer.cores_all)
    # Writing waits for memory, so a few fast cores are best. Reading uses all there is.
    hands = dict(threads=min(6, max(cores, min(4, every))), threads_read=computer.threads if every > cores else every)
    if gpu:                                                  # built-in graphics: good at reading, no faster at writing
        return replace(base, slots=2, spare=512, flash=gpu.vendor != "intel", **hands)
    return replace(base, slots=2 if cores >= 6 else 1, graphics=False, **hands)


def expected(computer: Computer, entry: Entry, settings: Settings) -> Speed:
    """Rough speeds from memory speed, processor kind and the model's size."""
    memory = computer.copy_speed or (68e9 if computer.arch == "arm64" and computer.system == "macos" else 25e9)
    active = max(entry.active, 1)
    f = computer.features
    core = 18e9 if "i8mm" in f or "avx512" in f else 11e9 if "avx2" in f or "dotprod" in f else 4.5e9 if "avx" in f or "neon" in f else 2e9
    power = core * max(1, computer.cores)                    # bytes of model a processor can work through per second
    everybody = power + 0.5 * core * max(0, computer.cores_all - computer.cores)       # the slow cores help with reading
    read, write = 1.3 * everybody / active * (1.0 if settings.repack or settings.graphics else 0.6), min(0.9 * memory, power) / active
    gpu = usable_graphics(computer) if settings.graphics else None
    if gpu is None:
        return Speed(read, write)
    if gpu.shared and gpu.vendor == "apple":
        return Speed(8 * memory / active, 0.95 * memory / active, 2.0 * memory / active, 4)
    if gpu.shared or not gpu.memory:
        return Speed(3 * read, 0.8 * min(0.9 * memory, 60e9) / active)
    inside = min(1.0, max(0.0, gpu.memory - settings.spare * MIB) / needs(entry, settings))
    card = 180e9                                             # a careful guess for any card with its own memory
    seconds = active * inside / card + active * (1 - inside) / min(0.9 * memory, power)
    fast = Speed(20 * card / active, 1 / seconds)
    return Speed(max(read, fast.read * inside ** 3), fast.write, fast.write * (2 if inside >= 1 else 1.2), 4)


def fit(computer: Computer, entry: Entry, settings: Optional[Settings] = None) -> Fit:
    settings = settings or first_settings(computer)
    settings = replace(settings, context=min(settings.context, entry.context))
    gpu = usable_graphics(computer) if settings.graphics else None
    wanted = needs(entry, settings)
    system = max(min(1.5 * GIB, 0.45 * computer.memory), 0.2 * computer.memory)     # the operating system and what is open anyway
    most, now, where = computer.memory - system, computer.available - reserve(computer), "processor"
    if gpu and gpu.vendor == "apple" and gpu.shared:
        where = "shared graphics"
        most = min(most, computer.memory * (0.72 if computer.memory > 12 * GIB else 0.66))   # macOS keeps the rest for itself
    elif gpu and gpu.memory and not gpu.shared:
        card = gpu.memory - settings.spare * MIB
        where = "graphics" if wanted <= card else "graphics and memory"
        most, now = most + card, now + card
    elif gpu:
        where = "shared graphics"
    if where == "processor" and wanted + copy(computer, entry, settings) > computer.available:
        settings = replace(settings, repack=False)           # no room for the second, faster copy right now
    share = SHARE * computer.memory + max(0.0, most - computer.memory + system) * (where in ("graphics", "graphics and memory"))
    room = "no" if wanted > most else "tight" if wanted > share else "now" if wanted <= now else "after closing programs"
    speed = expected(computer, entry, settings)
    if where in ("processor", "shared graphics") and not (gpu and gpu.vendor == "apple"):
        settings = replace(settings, step=step_for(speed.read))
    return Fit(entry, where, wanted, room, speed, settings)


@dataclass
class Advice:
    best: Fit                         # the best answers at a speed that is fine
    start: Optional[Fit]              # a small one that is ready soon, when the best is a long download
    all: List[Fit]


def advise(computer: Computer, entries: Optional[List[Entry]] = None, measured: Optional[Dict[str, Speed]] = None, missing: Optional[Dict[str, int]] = None) -> Advice:
    """Never empty-handed: on the weakest computer the smallest model is the advice. `measured`: speeds known from real runs.
    `missing`: bytes that still have to be downloaded, 0 for a model that is here."""
    entries = entries or models()
    fits = sorted((fit(computer, e) for e in entries), key=lambda f: -f.entry.quality)
    for f in fits:
        if measured and f.entry.key in measured:
            f.speed, f.measured = measured[f.entry.key], True
    if computer.disk_free is not None:
        lacks = {f.entry.key: (missing or {}).get(f.entry.key, f.entry.download) for f in fits}
        fits_disk = [f for f in fits if not lacks[f.entry.key] or lacks[f.entry.key] < computer.disk_free - 2 * GIB] or [min(fits, key=lambda f: lacks[f.entry.key])]
    else:
        fits_disk = fits
    easy = [f for f in fits_disk if f.room in ("now", "after closing programs")]
    if computer.memory < 6 * GIB:                            # hardly anything to close there: what fits right now counts
        easy = [f for f in easy if f.room == "now"] or sorted(easy, key=lambda f: f.needs)[:1]
    best = next((f for f in easy if f.wait <= GOOD), None) or next((f for f in easy if f.wait <= SLOW), None) or \
        min(easy or [f for f in fits_disk if f.room == "tight"] or fits_disk, key=lambda f: f.needs)
    start = None
    if best.entry.download > 3e9:
        small = [f for f in easy if f.entry.download < 0.6 * best.entry.download and f.entry.download < 3e9]
        start = max(small, key=lambda f: f.entry.quality) if small else None
        if start and start.entry.download > 2e9:              # "ready soon" means minutes, not half an hour
            quick = [f for f in small if f.entry.download <= 2e9]
            start = max(quick, key=lambda f: f.entry.quality) if quick else start
    return Advice(best, start, fits)


def to_dict(found: Fit) -> Dict[str, Any]:
    e = found.entry
    return {"key": e.key, "name": e.name, "for": e.purpose, "licence": e.licence, "page": e.page, "download": e.download, "needs": found.needs, "room": found.room,
            "where": found.where, "write": round(found.speed.write, 1), "read": round(found.speed.read, 1), "words": found.words()}
