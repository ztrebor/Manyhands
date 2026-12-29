"""Write manyhands/models.json from the publishers' own pages on Hugging Face.

For every model below it asks for the exact revision, size, SHA-256 and licence, and reads only the
first few megabytes of the file (its description of itself), so the numbers the fit rules need come
from the model and not from anybody's memory. No model is downloaded.

    python3 tools/make_model_list.py
"""

import concurrent.futures
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from manyhands import gguf  # noqa: E402

# Order: the better the answers, the higher `quality` (Artificial Analysis Progress Index, read 2026-12-25; it
# tested the original models, not these smaller files). `reads_well`: tokens one request may hold before
# finding facts in it becomes unreliable; start values, to be replaced by the benchmark. `state`: bytes one
# conversation takes beside its tokens, for models that keep a running summary (seen in the engine's log).
MODELS = [
    {"key": "minicpm5-1b", "name": "MiniCPM5 1B", "repo": "openbmb/MiniCPM5-1B-GGUF", "files": ["MiniCPM5-1B-Q4_K_M.gguf"],
     "quality": 164, "reads_well": 2500, "for": "very old or very small computers"},
    {"key": "minicpm5-2b", "name": "MiniCPM5 2B", "repo": "openbmb/MiniCPM5-2B-GGUF", "files": ["MiniCPM5-2B-Q4_K_M.gguf"],
     "quality": 221, "reads_well": 4000, "for": "a good start on most computers"},
    {"key": "qwen3.5-4b", "name": "Qwen3.5 4B", "repo": "unsloth/Qwen3.5-4B-GGUF", "files": ["Qwen3.5-4B-Q4_K_M.gguf"],
     "quality": 231, "reads_well": 6000, "for": "better answers from 8 GB of memory", "state": 50 * 1024 ** 2},
    {"key": "minicpm5-15b", "name": "MiniCPM5 15B (sparse)", "repo": "openbmb/MiniCPM5-15B-A2.5B-GGUF",
     "files": ["MiniCPM5-15B-A2.5B-Q4_K_M.gguf"], "quality": 264, "reads_well": 8000, "for": "the best choice from 16 GB of memory, also without a graphics card"},
    {"key": "qwen4-35b", "name": "Qwen4 35B (sparse)", "repo": "unsloth/Qwen4-35B-A3B-GGUF", "match": "UD-Q2_K_XL",
     "quality": 305, "reads_well": 12000, "for": "computers with 32 GB of memory or more"},
]
AGENT = {"User-Agent": "manyhands"}


def get(url, start=None, count=None):
    headers = dict(AGENT)
    if count:
        headers["Range"] = f"bytes={start}-{start + count - 1}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as answer:
        return answer.read(count) if count else answer.read()


def fetch_header(url, size, path):
    """A hollow copy: the real first megabytes, then nothing, at the real length."""
    have = b""
    while True:
        have += get(url, len(have), 8 * 1024 ** 2)
        with open(path, "wb") as out:
            out.write(have[:size])
            out.truncate(size)
        try:
            gguf._header(path)
            return
        except (gguf.NotAModel, UnicodeError, MemoryError, OverflowError):
            if len(have) >= min(size, 48 * 1024 ** 2):
                raise SystemExit(f"{path.name}: no readable header in the first 48 MB")


def entry(item):
    page = json.loads(get(f"https://huggingface.co/api/models/{item['repo']}?blobs=true"))
    listed = {s["rfilename"]: s for s in page["siblings"]}
    names = item.get("files") or sorted(n for n in listed if item["match"] in n and n.endswith(".gguf"))
    base = f"https://huggingface.co/{item['repo']}/resolve/{page['sha']}"
    files = [{"file": n.split("/")[-1], "size": listed[n]["size"], "sha256": listed[n]["lfs"]["sha256"], "url": f"{base}/{n}"} for n in names]
    with tempfile.TemporaryDirectory() as folder:
        for f in files:
            fetch_header(f["url"], f["size"], Path(folder) / f["file"])
        model = gguf.read(Path(folder) / files[0]["file"])
    out = {k: item[k] for k in ("key", "name", "quality", "reads_well", "for")}
    out.update({
        "licence": next((t.split(":", 1)[1] for t in page.get("tags", []) if t.startswith("license:")), "unknown"),
        "page": f"https://huggingface.co/{item['repo']}", "files": files, "family": model.family,
        "weights": model.weights - model.disk_weights, "on_disk": model.disk_weights, "active": model.active_bytes,
        "talk": model.conversation_bytes(1), "layers": model.layers, "context": model.context, "experts": model.experts,
        "can_think": "enable_thinking" in model.chat_template, "copy_x64": model.copy_x64, "copy_arm": model.copy_arm, "state": item.get("state", 0),
    })
    return out


def main():
    with concurrent.futures.ThreadPoolExecutor(len(MODELS)) as pool:
        out = list(pool.map(entry, MODELS))
    for m in out:
        print(f"{m['key']:14s} download {sum(f['size'] for f in m['files']) / 1e9:6.2f} GB  in memory {m['weights'] / 1e9:5.2f}  "
              f"read per word {m['active'] / 1e9:5.2f}  {m['talk'] / 1024:5.0f} KB per token kept  {m['layers']} layers  "
              f"experts {m['experts']}  {m['licence']}  {m['family']}  thinks {m['can_think']}")
    (ROOT / "manyhands" / "models.json").write_text(json.dumps({"models": out}, indent=2) + "\n")


if __name__ == "__main__":
    main()
