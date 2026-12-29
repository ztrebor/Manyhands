"""Write manyhands/engines.json from the official llama.cpp release pages.

Only names, sizes and SHA-256 values are read; no program is downloaded. Run it to move to a newer
engine, then run the tests and the benchmark before shipping the change.

    python3 tools/make_engine_list.py b13550 b13050

The first build is used wherever it has a file for the system. Later ones fill the gaps: b13050 is
the last official build for Macs with an Intel processor.
"""

import concurrent.futures
import json
import re
import sys
import urllib.request
from pathlib import Path

PAGE = "https://github.com/ggml-org/llama.cpp/releases/expanded_assets/{tag}"
FILE = "https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{name}"

# system-arch-kind -> the end of the file's name. "vulkan" builds also contain the plain processor code.
WANTED = {
    "macos-arm64-metal": "bin-macos-arm64.tar.gz",
    "macos-x64-cpu": "bin-macos-x64.tar.gz",
    "linux-x64-cpu": "bin-ubuntu-x64.tar.gz",
    "linux-x64-vulkan": "bin-ubuntu-vulkan-x64.tar.gz",
    "linux-arm64-cpu": "bin-ubuntu-arm64.tar.gz",
    "linux-arm64-vulkan": "bin-ubuntu-vulkan-arm64.tar.gz",
    "windows-x64-cpu": "bin-win-cpu-x64.zip",
    "windows-x64-vulkan": "bin-win-vulkan-x64.zip",
    "windows-arm64-cpu": "bin-win-cpu-arm64.zip",
    "windows-arm64-vulkan": "bin-win-vulkan-arm64.zip",
}

# The oldest system the official builds run on, by the start of the key: the version of macOS, the build number of Windows, on Linux
# the version of the C library. They follow from the systems the builds are made on and the targets they name, which stand in the
# project's own .github/workflows/release.yml. Look there when moving to a newer engine.
NEEDS = {"macos": "13.3", "windows": "10240", "linux-x64": "2.34", "linux-arm64": "2.38"}


def get(url, method="GET"):
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers={"User-Agent": "manyhands"}), timeout=30)


def listed(tag):
    """File name -> SHA-256, as the release page states them."""
    found = {}
    for row in re.split(r"<li", get(PAGE.format(tag=tag)).read().decode("utf-8", "replace"))[1:]:
        name = re.search(r'href="[^"]*/([^"/]+)"', row)
        digest = re.search(r"sha256:([0-9a-f]{64})", row)
        if name and digest:
            found[name.group(1)] = digest.group(1)
    return found


def main():
    tags = sys.argv[1:]
    if not tags or not all(re.fullmatch(r"b\d+", tag) for tag in tags):
        sys.exit("give one or more build tags such as b13550")
    builds = {}
    for tag in tags:
        found = listed(tag)
        for key, end in WANTED.items():
            name = next((n for n in found if n.startswith("llama-") and n.endswith(end)), None)
            if name and key not in builds:
                builds[key] = {"tag": tag, "file": name, "sha256": found[name], "url": FILE.format(tag=tag, name=name),
                               "needs": next(least for start, least in NEEDS.items() if key.startswith(start))}
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for item, size in zip(builds.values(), pool.map(lambda b: int(get(b["url"], "HEAD").headers["Content-Length"]), builds.values())):
            item["size"] = size
    out = {"project": "llama.cpp", "licence": "MIT", "builds": {key: builds[key] for key in WANTED if key in builds}}
    Path(__file__).resolve().parent.parent.joinpath("manyhands", "engines.json").write_text(json.dumps(out, indent=2) + "\n")
    for key in WANTED:
        item = builds.get(key)
        print(f"{key:24s} {item['size'] / 1e6:7.1f} MB  {item['file']}" if item else f"{key:24s} not offered")


if __name__ == "__main__":
    main()
