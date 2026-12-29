"""What is this computer? Works on macOS, Linux and Windows with the standard library only.

Rule for this file: it never raises and never refuses. A value that cannot be read is None (or
False), and the rest of the program works with what is known. A computer without a graphics card is
a normal computer here, not an error.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

GIB = 1024 ** 3


@dataclass
class Gpu:
    vendor: str                       # apple | nvidia | amd | intel | other
    name: str
    memory: Optional[int] = None      # bytes of its own memory; None when unknown or shared
    shared: bool = False              # True: it uses the computer's normal memory


@dataclass
class Computer:
    system: str                       # macos | linux | windows | other
    arch: str                         # x64 | arm64 | x86 | arm | other
    cpu: str
    cores: int                        # physical cores (the fast ones, where a chip has two kinds)
    threads: int
    features: List[str]               # avx, avx2, avx512, fma, f16c, sse42, neon, dotprod, i8mm
    memory: int                       # bytes this process may use (a container's limit counts)
    available: int                    # bytes free right now without pushing other programs out
    disk_free: Optional[int] = None
    gpus: List[Gpu] = field(default_factory=list)
    vulkan: bool = False              # a Vulkan loader is installed (graphics chips of any make)
    copy_speed: Optional[float] = None  # bytes per second, measured
    notes: List[str] = field(default_factory=list)
    cores_all: int = 0                # physical cores of both kinds, where a chip has two; 0: not known
    version: str = ""                 # macOS: 14.5; Windows: the build, 22631; Linux: the C library, 2.39, or 0 when it is another one
    devices: Optional[List[str]] = None  # graphics chips the engine itself can use; None: it was not asked yet

    @property
    def best_gpu(self) -> Optional[Gpu]:
        return best(self.gpus)

    def to_dict(self) -> Dict:
        return asdict(self)


def best(cards: List[Gpu]) -> Optional[Gpu]:
    """The card with the most memory of its own, else the first one."""
    own = [g for g in cards if g.memory and not g.shared]
    return max(own, key=lambda g: g.memory or 0) if own else cards[0] if cards else None


def _run(args: List[str], timeout: float = 6.0) -> str:
    try:
        flags = 0x08000000 if os.name == "nt" else 0  # no console window on Windows
        done = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, timeout=timeout, creationflags=flags)
        return done.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def _int(text: str) -> Optional[int]:
    try:
        return int(str(text).strip(), 0)
    except (TypeError, ValueError):
        return None


def _arch(machine: str) -> str:
    m = machine.lower()
    if m in ("x86_64", "amd64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m in ("i386", "i486", "i586", "i686", "x86"):
        return "x86"
    if m.startswith("arm"):
        return "arm"
    return "other"


# --------------------------------------------------------------------------------------- macOS

def _sysctl(name: str) -> str:
    return _run(["/usr/sbin/sysctl", "-n", name], 3).strip()


def _macos() -> Computer:
    arch = _arch(platform.machine())
    if _sysctl("sysctl.proc_translated") == "1":   # an Intel Python on an Apple chip
        arch = "arm64"
    total = _int(_sysctl("hw.memsize")) or 0
    cores = _int(_sysctl("hw.perflevel0.physicalcpu")) or _int(_sysctl("hw.physicalcpu")) or os.cpu_count() or 1
    features: List[str] = []
    if arch == "arm64":
        features.append("neon")
        if _sysctl("hw.optional.arm.FEAT_DotProd") == "1":
            features.append("dotprod")
        if _sysctl("hw.optional.arm.FEAT_I8MM") == "1":
            features.append("i8mm")
    else:
        flags = (_sysctl("machdep.cpu.features") + " " + _sysctl("machdep.cpu.leaf7_features")).lower().split()
        for flag, name in (("sse4.2", "sse42"), ("avx1.0", "avx"), ("avx2", "avx2"), ("fma", "fma"),
                           ("f16c", "f16c"), ("avx512f", "avx512")):
            if flag in flags:
                features.append(name)

    page, free_pages = 4096, 0
    for line in _run(["/usr/bin/vm_stat"], 3).splitlines():
        size = re.search(r"page size of (\d+)", line)
        if size:
            page = int(size.group(1))
        row = re.match(r"Pages (free|inactive|speculative):\s+(\d+)", line)
        if row:
            free_pages += int(row.group(2))
    # The system's own gauge also counts what it can give back without slowing anything down.
    level = _int(_sysctl("kern.memorystatus_level")) or 0
    available = max(free_pages * page, total * level // 100 if 0 < level <= 100 else 0)

    gpus: List[Gpu] = []
    chip = _sysctl("machdep.cpu.brand_string") or "Mac"
    if arch == "arm64":
        gpus.append(Gpu("apple", chip, None, True))
    else:
        try:
            info = json.loads(_run(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"], 12) or "{}")
            for card in info.get("SPDisplaysDataType", []):
                name = str(card.get("sppci_model") or card.get("_name") or "graphics")
                own = re.match(r"(\d+)\s*(GB|MB)", str(card.get("spdisplays_vram", "")))
                size = int(own.group(1)) * (GIB if own.group(2) == "GB" else 1024 ** 2) if own else None
                gpus.append(Gpu(vendor_of(name), name, size, size is None))
        except ValueError:
            pass
    return Computer("macos", arch, chip, cores, os.cpu_count() or cores, features, total,
                    min(total, available), gpus=gpus, cores_all=_int(_sysctl("hw.physicalcpu")) or cores, version=_sysctl("kern.osproductversion"))


# --------------------------------------------------------------------------------------- Linux

def _linux_cores() -> Tuple[int, int]:
    """(fast cores, all cores)"""
    seen, every = set(), set()
    fast = set()                                    # Intel chips with two kinds of cores name the fast ones here
    for part in _read("/sys/devices/cpu_core/cpus").split(","):
        ends = [int(n) for n in part.split("-") if n.strip().isdigit()]
        fast.update(range(ends[0], ends[-1] + 1) if ends else ())
    for cpu in Path("/sys/devices/system/cpu").glob("cpu[0-9]*"):
        siblings = _read(str(cpu / "topology" / "thread_siblings_list"))
        if siblings:
            every.add(siblings)
            if not fast or int(cpu.name[3:]) in fast:
                seen.add(siblings)
    return len(seen), len(every)


def _linux_limit() -> Tuple[Optional[int], int, Optional[int]]:
    """What a container allows: (memory limit, memory in use, processors). None where it sets no limit."""
    group, limit, used = Path("/sys/fs/cgroup"), None, 0
    for most, now, start in (("memory.max", "memory.current", ""), ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes", "total_")):
        value = _int(_read(str(group / most)))
        if value and value < 1 << 60:
            # Files that were read lately count as used, but the system gives their room back at once.
            files = re.findall(rf"^{start}(?:in)?active_file (\d+)$", _read(str((group / most).with_name("memory.stat"))), re.M)
            limit, used = value, max(0, (_int(_read(str(group / now))) or 0) - sum(map(int, files)))
            break
    quota = _read(str(group / "cpu.max")).split() or [_read(str(group / "cpu" / f"cpu.cfs_{name}_us")) for name in ("quota", "period")]
    part, whole = (_int(quota[0]), _int(quota[1])) if len(quota) == 2 else (None, None)
    return limit, used, max(1, -(-part // whole)) if part and whole and part > 0 else None


def _linux_library() -> str:
    """The version of the C library. The engine's files need one that is not too old; "0" is a system with another one, such as Alpine."""
    try:
        words = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (ValueError, OSError, AttributeError):
        return "0"
    found = re.search(r"\d+\.\d+", words)
    return found.group() if found else "0"


def _linux() -> Computer:
    arch = _arch(platform.machine())
    if struct.calcsize("P") < 8:                    # a small system on a bigger chip: its programs are the small ones, too
        arch = {"x64": "x86", "arm64": "arm"}.get(arch, arch)
    memory: Dict[str, int] = {}
    for line in _read("/proc/meminfo").splitlines():
        row = re.match(r"(\w+):\s+(\d+) kB", line)
        if row:
            memory[row.group(1)] = int(row.group(2)) * 1024
    total = memory.get("MemTotal", 0)
    available = memory.get("MemAvailable", memory.get("MemFree", 0) + memory.get("Cached", 0))
    notes: List[str] = []
    limit, used, allowed = _linux_limit()
    if limit and total and limit < total:
        total, available = limit, min(available, max(0, limit - used))
        notes.append("This runs in a container with a memory limit.")

    info = _read("/proc/cpuinfo")
    name = re.search(r"^(?:model name|Model|Hardware)\s*:\s*(.+)$", info, re.M)
    row = re.search(r"^(?:flags|Features)\s*:\s*(.+)$", info, re.M)
    flags = set(row.group(1).split()) if row else set()
    features = [ours for theirs, ours in (
        ("sse4_2", "sse42"), ("avx", "avx"), ("avx2", "avx2"), ("fma", "fma"), ("f16c", "f16c"),
        ("avx512f", "avx512"), ("asimd", "neon"), ("neon", "neon"), ("asimddp", "dotprod"), ("i8mm", "i8mm"))
        if theirs in flags]

    named = _nvidia()
    gpus = list(named or [])
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
        vendor = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}.get(_read(str(card / "device/vendor")).lower())
        if vendor is None or vendor == "nvidia" and named is not None:       # its own tool knows better, also when it names none
            continue
        own = _int(_read(str(card / "device/mem_info_vram_total")))
        # A processor's built-in graphics reserves only a little memory and borrows the rest.
        shared = vendor == "intel" and own is None or bool(own and own <= 2 * GIB and vendor == "amd")
        gpus.append(Gpu(vendor, vendor.upper() + " graphics", None if shared else own, shared))

    threads = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    threads = min(threads, allowed or threads)
    cores, every = _linux_cores()
    cores = cores or max(1, threads // (2 if arch == "x64" else 1))
    return Computer("linux", arch, name.group(1).strip() if name else platform.machine(), min(cores, threads) or 1,
                    threads, list(dict.fromkeys(features)), total, available, gpus=gpus,
                    vulkan=bool(ctypes.util.find_library("vulkan")), notes=notes, cores_all=min(every or cores, threads) or 1, version=_linux_library())


# --------------------------------------------------------------------------------------- Windows

def _windows() -> Computer:
    import winreg  # type: ignore

    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "available", "total_page", "available_page",
                                              "total_virtual", "available_virtual", "extended")]

    status = Status()
    status.length = ctypes.sizeof(Status)
    kernel.GlobalMemoryStatusEx(ctypes.byref(status))

    arch = _arch(platform.machine())
    try:                                            # the real chip under an emulated Python
        process, native = ctypes.c_ushort(), ctypes.c_ushort()
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        if kernel.IsWow64Process2(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(process), ctypes.byref(native)):
            arch = {0xAA64: "arm64", 0x8664: "x64", 0x014C: "x86"}.get(native.value, arch)
    except Exception:
        pass

    def value(path: str, name: str):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    cpu = value(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString") or platform.processor()
    features = [name for code, name in ((38, "sse42"), (39, "avx"), (40, "avx2"), (41, "avx512"), (43, "dotprod"))
                if kernel.IsProcessorFeaturePresent(code)]
    build = getattr(sys, "getwindowsversion")().build
    if arch == "x64" and build < 19041:             # before version 2004 Windows did not answer these questions
        features = list(dict.fromkeys(features + _likely(str(cpu))))
    if "avx2" in features:
        features += ["fma", "f16c"]                 # Windows has no question for these; every AVX2 chip has them
    if arch == "arm64":
        features.append("neon")

    named = _nvidia()
    gpus = list(named or [])
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for index in range(16):
        name = value(rf"{base}\{index:04d}", "DriverDesc")
        if not name or "Basic" in name or "Remote" in name or "Virtual" in name:
            continue
        vendor = vendor_of(name)
        if vendor == "nvidia" and named is not None:        # Windows also lists cards that are switched off or were taken out
            continue
        size = value(rf"{base}\{index:04d}", "HardwareInformation.qwMemorySize")
        size = int(size) if isinstance(size, int) else None
        shared = size is None or size <= 2 * GIB
        gpus.append(Gpu(vendor, name, None if shared else size, shared))

    threads = os.cpu_count() or 1
    cores, every = _windows_cores(kernel)
    cores = cores or max(1, threads // 2)
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return Computer("windows", arch, str(cpu).strip(), cores, threads, features,
                    int(status.total), int(status.available), gpus=gpus,
                    vulkan=os.path.exists(os.path.join(root, "System32", "vulkan-1.dll")), cores_all=every or cores, version=str(build))


def _windows_cores(kernel) -> Tuple[int, int]:
    """(fast cores, all cores)"""
    try:
        size = ctypes.c_ulong(0)
        kernel.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))       # 0: one entry for each core
        table = (ctypes.c_ubyte * size.value)()
        if not size.value or not kernel.GetLogicalProcessorInformationEx(0, table, ctypes.byref(size)):
            return 0, 0
        raw, at, kinds = bytes(table)[:size.value], 0, []
        while at + 10 <= len(raw):
            length = int.from_bytes(raw[at + 4:at + 8], "little")
            if length < 10:
                break
            kinds.append(raw[at + 9])               # chips with two kinds of cores give the fast ones the higher number
            at += length
        return kinds.count(max(kinds, default=0)), len(kinds)
    except Exception:
        return 0, 0


def _likely(cpu: str) -> List[str]:
    """What a processor with this name can do."""
    number = re.search(r"\bi[3579]-(\d{4,5})", cpu)
    if re.search(r"\b(?:Ryzen|EPYC|Threadripper)\b|\bUltra \d|\bE\d-\d{4}[A-Z]? v[3-6]\b", cpu) or number and not 2000 <= int(number.group(1)) < 4000:
        return ["avx", "avx2"]
    return ["avx"] if number else []


# --------------------------------------------------------------------------------------- shared

def vendor_of(name: str) -> str:
    text = name.lower()
    for word, vendor in (("nvidia", "nvidia"), ("geforce", "nvidia"), ("quadro", "nvidia"), ("amd", "amd"),
                         ("radeon", "amd"), ("intel", "intel"), ("apple", "apple")):
        if word in text:
            return vendor
    return "other"


def _nvidia() -> Optional[List[Gpu]]:
    """NVIDIA cards that are switched on, or None when NVIDIA's own tool is not there or does not know."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return None
    said, cards = _run([tool, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], 8), []
    for line in said.splitlines():
        parts = [p.strip() for p in line.rsplit(",", 1)]
        if len(parts) == 2 and (_int(parts[1]) or parts[1].startswith("[")):         # "[N/A]": the card is there, its memory is not told
            cards.append(Gpu("nvidia", parts[0], (_int(parts[1]) or 0) * 1024 ** 2 or None))
    return cards if cards or "No devices" in said else None


def measure_copy_speed(threads: int, seconds: float = 0.25, block: int = 48 * 1024 ** 2) -> Optional[float]:
    """How fast this computer moves memory, in bytes per second (reads and writes both counted).

    Writing text with a language model is limited by memory speed far more than by the processor, so
    one short measurement predicts a new computer better than a table of chip names would.
    """
    threads = max(1, min(threads, 8))
    try:
        pairs = [((ctypes.c_char * block)(), (ctypes.c_char * block)()) for _ in range(threads)]
    except MemoryError:
        return None
    for source, target in pairs:                    # touch every page before the clock starts
        ctypes.memset(source, 1, block)
        ctypes.memset(target, 1, block)
    moved = [0] * threads
    gate = threading.Barrier(threads + 1)

    def work(index: int) -> None:
        source, target = pairs[index]
        gate.wait()
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            ctypes.memmove(target, source, block)   # ctypes lets the other threads run meanwhile
            moved[index] += 2 * block

    workers = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(threads)]
    for worker in workers:
        worker.start()
    gate.wait()
    start = time.perf_counter()
    for worker in workers:
        worker.join()
    took = time.perf_counter() - start
    return sum(moved) / took if took > 0 else None


def look(folder: Optional[str] = None, measure: bool = False) -> Computer:
    """Describe this computer. Never raises."""
    try:
        if sys.platform == "darwin":
            found = _macos()
        elif sys.platform.startswith("linux"):
            found = _linux()
        elif os.name == "nt":
            found = _windows()
        else:
            raise OSError("unknown system")
    except Exception as problem:
        found = Computer("other", _arch(platform.machine()), platform.processor() or "unknown", os.cpu_count() or 1,
                         os.cpu_count() or 1, [], 4 * GIB, 2 * GIB,
                         notes=[f"Could not read this computer's details ({problem}); careful guesses are used."])
    if not found.memory:
        found.memory, found.available = 4 * GIB, 2 * GIB
        found.notes.append("Could not read the memory size; 4 GB is assumed.")
    try:
        place = Path(folder or Path.home())
        while not place.exists() and place != place.parent:
            place = place.parent
        found.disk_free = shutil.disk_usage(str(place)).free
    except (OSError, RuntimeError):                          # RuntimeError: there is no home folder
        pass
    if measure:
        found.copy_speed = measure_copy_speed(found.cores)
    return found


if __name__ == "__main__":
    print(json.dumps(look(measure=True).to_dict(), indent=2))
