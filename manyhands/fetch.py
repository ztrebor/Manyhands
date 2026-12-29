"""Download files that are too big to lose: resumable, checked against a known SHA-256, never half-installed.

Nothing here decides to download anything. The caller asks the person first.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import ssl
import stat
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

CHUNK = 1024 * 1024
SPARE_DISK = 1024 ** 3                 # always leave this much of the disk free
AGENT = "manyhands"                    # nothing about the person or the computer is sent

# Where a download may start, and where these sites may send us on to.
HOSTS = ("github.com", "githubusercontent.com", "huggingface.co", "hf.co")
# Where systems keep the list of certificates they trust.
BUNDLES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem")

Progress = Callable[[int, int], None]


class FetchError(Exception):
    """A plain-words reason that can be shown to the person."""


class Cancelled(FetchError):
    pass


def allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in HOSTS)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise FetchError("the download was sent on to an unknown site and has been stopped")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _trust() -> ssl.SSLContext:
    """Which certificates count. Python from python.org knows none on a Mac until its own script was run: then the system's list is used."""
    context = ssl.create_default_context()
    if not context.cert_store_stats().get("x509_ca"):
        for bundle in filter(os.path.isfile, BUNDLES):
            context.load_verify_locations(cafile=bundle)
            break
    return context


def _open(url: str, headers: dict, timeout: float):
    opener = urllib.request.build_opener(_Redirects(), urllib.request.HTTPSHandler(context=_trust()))
    return opener.open(urllib.request.Request(url, headers={"User-Agent": AGENT, **headers}), timeout=timeout)


def sha256(path: Path, progress: Optional[Progress] = None, cancel: Optional[threading.Event] = None) -> str:
    total, done, digest = path.stat().st_size, 0, hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            piece = handle.read(4 * CHUNK)
            if not piece:
                return digest.hexdigest()
            if cancel and cancel.is_set():
                raise Cancelled("stopped")
            digest.update(piece)
            done += len(piece)
            if progress:
                progress(done, total)


def download(url: str, target, size: int, digest: str, progress: Optional[Progress] = None,
             cancel: Optional[threading.Event] = None, tries: int = 6, opener=_open) -> Path:
    """Fetch one file. It appears at `target` only when its size and SHA-256 are right."""
    target = Path(target)
    if target.exists() and target.stat().st_size == size and sha256(target, cancel=cancel) == digest:
        return target
    if not allowed(url):
        raise FetchError("this address is not on the list of download sites")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(str(target.parent)).free < size - have + SPARE_DISK:
        raise FetchError(f"not enough free disk space: this needs {(size - have + SPARE_DISK) / 1e9:.1f} GB")

    wait = 1.0
    failures = 0
    while have < size:
        before = have
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with opener(url, headers, 30) as answer:
                if have and getattr(answer, "status", 200) != 206:      # the site cannot resume: start again
                    have = 0
                with open(part, "ab" if have else "wb") as out:
                    while True:
                        if cancel and cancel.is_set():
                            raise Cancelled("stopped")
                        piece = answer.read(CHUNK)
                        if not piece:
                            break
                        have += len(piece)
                        if have > size:
                            raise FetchError("the file is bigger than expected and has been thrown away")
                        out.write(piece)
                        if progress:
                            progress(have, size)
            problem = "the connection ended early"
        except FetchError as stop:
            if not isinstance(stop, Cancelled):
                part.unlink(missing_ok=True)
            raise
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 404, 410):
                raise FetchError(f"the file is not available any more (error {error.code})") from None
            if error.code == 416:
                part.unlink(missing_ok=True)
                have = 0
            problem = f"error {error.code}"
        except (OSError, urllib.error.URLError, ssl.SSLError) as error:
            cause = getattr(error, "reason", error)
            if isinstance(cause, ssl.SSLCertVerificationError):          # trying again would change nothing
                raise FetchError(f"this computer could not check that it is really talking to {urllib.parse.urlsplit(url).hostname}, so nothing was downloaded. "
                                 "A virus scanner or a company network that looks into secure connections can cause this, or a wrong date on this computer"
                                 + (", or a Python that never got its list of certificates: run \"Install Certificates.command\" in the folder of Python once"
                                    if sys.platform == "darwin" else "") + ".") from None
            full = getattr(cause, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
            if getattr(cause, "errno", None) == errno.EFBIG or full and have > 4.2e9 and shutil.disk_usage(str(target.parent)).free > SPARE_DISK:
                raise FetchError(f"this disk cannot hold a single file of {size / 1e9:.1f} GB (many USB sticks stop at 4.3 GB). Take a smaller model, or keep the models "
                                 "on another disk: the README says how.") from None
            if full:
                raise FetchError("the disk is full. What has arrived is kept: make room and start the download again.") from None
            problem = f"{cause.strerror or cause}" if isinstance(cause, OSError) else str(cause)
        have = part.stat().st_size if part.exists() else 0               # what is really on the disk: writing can fail, too
        if have >= size:
            break
        failures = 1 if have > before else failures + 1                 # progress resets the count
        if failures >= tries:
            raise FetchError(f"the download keeps failing ({problem}). {'What has arrived is kept; try' if have else 'Try'} again later.")
        if cancel and cancel.wait(wait):
            raise Cancelled("stopped")
        if not cancel:
            time.sleep(wait)
        wait = min(wait * 2, 20.0) if failures > 1 else 1.0

    if sha256(part, cancel=cancel) != digest:
        part.unlink(missing_ok=True)
        raise FetchError("the file that arrived is not the one expected, so it has been thrown away. Try again.")
    os.replace(part, target)
    return target


def _inside(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or (path.parts and ":" in path.parts[0]):
        raise FetchError("the archive contains an unsafe path")
    return path


def unpack(archive, folder) -> Path:
    """Unpack a .zip or .tar.gz into `folder`, which appears only when everything is out."""
    archive, folder = Path(archive), Path(folder)
    work = folder.with_name(folder.name + ".unpacking")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as box:
                for item in box.infolist():
                    path = _inside(item.filename)
                    if stat.S_ISLNK(item.external_attr >> 16):
                        raise FetchError("the archive contains an unexpected link")
                    if item.is_dir():
                        (work / path).mkdir(parents=True, exist_ok=True)
                        continue
                    (work / path).parent.mkdir(parents=True, exist_ok=True)
                    with box.open(item) as source, open(work / path, "wb") as out:
                        shutil.copyfileobj(source, out, CHUNK)
                    if (item.external_attr >> 16) & 0o111:
                        (work / path).chmod(0o755)
        else:
            with tarfile.open(archive, "r:gz") as box:
                links = []
                for item in box:
                    path = _inside(item.name)
                    place = work / path
                    if item.isdir():
                        place.mkdir(parents=True, exist_ok=True)
                    elif item.isfile():
                        place.parent.mkdir(parents=True, exist_ok=True)
                        source = box.extractfile(item)
                        assert source is not None
                        with source, open(place, "wb") as out:
                            shutil.copyfileobj(source, out, CHUNK)
                        place.chmod(0o755 if item.mode & 0o111 else 0o644)
                    elif item.issym():
                        # Library names such as libggml.so -> libggml.so.1: only a neighbour in the same folder.
                        if "/" in item.linkname or "\\" in item.linkname or item.linkname in ("", ".", ".."):
                            raise FetchError("the archive contains an unsafe link")
                        links.append((place, item.linkname))
                    else:
                        raise FetchError("the archive contains an unexpected item")
                for place, other in links:
                    place.parent.mkdir(parents=True, exist_ok=True)
                    if place.exists() or place.is_symlink():
                        raise FetchError("the archive contains the same name twice")
                    os.symlink(other, place)
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(work, folder)
        return folder
    except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError) as problem:
        raise FetchError(f"the archive could not be unpacked: {problem}") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
