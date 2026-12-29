"""A tiny helper process that makes sure the engine never outlives the program that started it.

The engine can hold many gigabytes. If the main program is closed, crashes or is killed, nobody
would be left to stop it. So the main program starts this keeper, the keeper starts the engine, and
the main program holds one end of a pipe. When the main program is gone for any reason, the
operating system closes the pipe, and the keeper stops the engine. This works the same way on
macOS, Linux and Windows and needs no special rights.

On Windows, ending a program leaves the programs running that it started itself. So there the keeper
and everything below it form one group (a "job"). The keeper ends whatever is left in it, and when the
keeper itself is killed, Windows does.

    python -m manyhands.keeper LOGFILE PROGRAM [ARGUMENT...]
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from typing import List, Optional


class Group:
    """Windows only: this process and everything that is started below it."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Limits(ctypes.Structure):                      # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2), ("active", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        class Members(ctypes.Structure):                     # JOBOBJECT_BASIC_PROCESS_ID_LIST
            _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * 256)]

        self.ctypes, self.Members = ctypes, Members
        self.api = api = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, number, yes = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        for name, result, takes in (
                ("CreateJobObjectW", handle, [ctypes.c_void_p, wintypes.LPCWSTR]), ("GetCurrentProcess", handle, []),
                ("SetInformationJobObject", yes, [handle, ctypes.c_int, ctypes.c_void_p, number]), ("AssignProcessToJobObject", yes, [handle, handle]),
                ("QueryInformationJobObject", yes, [handle, ctypes.c_int, ctypes.c_void_p, number, ctypes.c_void_p]),
                ("OpenProcess", handle, [number, yes, number]), ("IsProcessInJob", yes, [handle, handle, ctypes.POINTER(yes)]),
                ("TerminateProcess", yes, [handle, wintypes.UINT]), ("WaitForSingleObject", number, [handle, number]), ("CloseHandle", yes, [handle])):
            getattr(api, name).restype, getattr(api, name).argtypes = result, takes
        self.job = api.CreateJobObjectW(None, None)
        limits = Limits(flags=0x2000)                        # when the last handle is closed, everything in the group ends
        if not self.job or not api.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or \
                not api.AssignProcessToJobObject(self.job, api.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())

    def others(self) -> List[int]:
        found = self.Members()
        self.api.QueryInformationJobObject(self.job, 3, self.ctypes.byref(found), self.ctypes.sizeof(found), None)
        return [pid for pid in found.ids[:min(found.listed, 256)] if pid != os.getpid()]

    def end(self) -> None:
        """End everything but this process, and wait until it is gone. A few rounds, in case something is started meanwhile."""
        for _ in range(5):
            left = self.others()
            if not left:
                return
            for pid in left:
                process = self.api.OpenProcess(0x101001, False, pid)          # may end it, wait for it and ask about it
                if not process:
                    continue                                 # gone already
                ours = self.ctypes.wintypes.BOOL()
                if self.api.IsProcessInJob(process, self.job, self.ctypes.byref(ours)) and ours:
                    self.api.TerminateProcess(process, 1)
                    self.api.WaitForSingleObject(process, 5000)
                self.api.CloseHandle(process)


def stop(child: subprocess.Popen, patience: float = 6.0) -> None:
    if child.poll() is not None:
        return
    try:
        child.terminate()
        child.wait(patience)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(10)
    except OSError:
        pass


def main() -> int:
    log, command = sys.argv[1], sys.argv[2:]
    group: Optional[Group] = None
    if os.name == "nt":
        try:
            group = Group()
        except OSError:                                      # an old or restricted Windows: the engine itself is stopped all the same
            pass
    with open(log, "ab", buffering=0) as out:
        try:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                     creationflags=0x08000000 if os.name == "nt" else 0)
        except OSError as problem:
            out.write(f"could not start the engine: {problem}\n".encode())
            return 127

    # Ctrl-C in a terminal reaches every process of the group; the keeper must stay to clean up.
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), lambda *_: threading.Thread(target=stop, args=(child,)).start())
            except (OSError, ValueError):
                pass

    def watch() -> None:
        try:
            while os.read(0, 1024):                     # returns b"" when the other end is gone
                pass
        except OSError:
            pass
        stop(child)

    threading.Thread(target=watch, daemon=True).start()
    while True:
        try:
            code = child.wait(1.0)
            if group:
                group.end()
            # Windows counts its codes up to 2**32, but can only be given what fits into a signed number.
            return code - 2 ** 32 if code >= 2 ** 31 else code if code >= 0 or os.name == "nt" else 128 - code
        except subprocess.TimeoutExpired:
            continue


if __name__ == "__main__":
    os._exit(main())                                    # do not wait for the thread that reads the pipe
