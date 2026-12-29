"""A tiny helper process that makes sure the engine never outlives the program that started it.

The engine can hold many gigabytes. If the main program is closed, crashes or is killed, nobody
would be left to stop it. So the main program starts this keeper, the keeper starts the engine, and
the main program holds one end of a pipe. When the main program is gone for any reason, the
operating system closes the pipe, and the keeper stops the engine. This works the same way on
macOS, Linux and Windows and needs no special rights.

    python -m manyhands.keeper LOGFILE PROGRAM [ARGUMENT...]
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading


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
            # Windows counts its codes up to 2**32, but can only be given what fits into a signed number.
            return code - 2 ** 32 if code >= 2 ** 31 else code if code >= 0 or os.name == "nt" else 128 - code
        except subprocess.TimeoutExpired:
            continue


if __name__ == "__main__":
    os._exit(main())                                    # do not wait for the thread that reads the pipe
