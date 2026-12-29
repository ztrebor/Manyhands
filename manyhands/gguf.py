"""Read what a GGUF model file says about itself: shape, size, experts, memory for the conversation.

Everything the fit rules need comes from the file, so a model nobody here has heard of can still be
sized. Tensor sizes are taken from the distance between tensor offsets, which also works for number
formats that did not exist when this was written.
"""

from __future__ import annotations

import mmap
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_STRING, _ARRAY = 8, 9
_KEEP_ITEMS = 1024          # longer lists (the vocabulary) are counted, not kept


class NotAModel(ValueError):
    """The file is not a complete GGUF file."""


@dataclass
class Model:
    path: str
    file_size: int
    name: str
    family: str                       # the "general.architecture" word
    layers: int
    context: int                      # longest text the model was trained for, in tokens
    embedding: int
    heads: int
    kv_heads: List[int]               # per layer; 0 for layers that keep a small fixed state instead
    key_size: int
    value_size: int
    experts: int = 0
    experts_used: int = 0
    weights: int = 0                  # bytes of all tensors
    expert_weights: int = 0           # bytes of the tensors that belong to experts
    table_weights: int = 0            # look-up tables: only a few rows are read per token
    disk_weights: int = 0             # of those, tables so large that the engine leaves them on the disk
    copy_x64: int = 0                 # bytes the engine copies into a faster order on Intel and AMD processors
    copy_arm: int = 0                 # the same on ARM processors
    vocabulary: int = 0
    chat_template: str = ""
    fields: Dict[str, Any] = field(default_factory=dict)

    @property
    def active_bytes(self) -> int:
        """Bytes of weights read to write one token. This, with memory speed, sets the writing speed."""
        fixed = self.weights - self.expert_weights - self.table_weights
        if not self.experts:
            return fixed
        return int(fixed + self.expert_weights * self.experts_used / self.experts)

    def conversation_bytes(self, tokens: int, bytes_per_value: float = 2.0) -> int:
        """Memory for a conversation of this many tokens.

        An upper bound: models with sliding-window or linear attention need less than this.
        """
        per_token = sum(heads * (self.key_size + self.value_size) for heads in self.kv_heads)
        return int(per_token * tokens * bytes_per_value)


class _Reader:
    def __init__(self, data, size: int):
        self.data, self.size, self.at = data, size, 0

    def take(self, count: int) -> bytes:
        end = self.at + count
        if count < 0 or end > self.size:
            raise NotAModel("the file ends too early (an unfinished download?)")
        piece = self.data[self.at:end]
        self.at = end
        return piece

    def number(self, form: str):
        return struct.unpack(form, self.take(struct.calcsize(form)))[0]

    def text(self) -> str:
        return self.take(self.number("<Q")).decode("utf-8", "replace")

    def value(self, kind: int, depth: int = 0) -> Any:
        if kind in _SCALAR:
            return self.number(_SCALAR[kind])
        if kind == _STRING:
            return self.text()
        if kind != _ARRAY or depth > 4:
            raise NotAModel(f"unknown field type {kind}")
        inner, count = self.number("<I"), self.number("<Q")
        if inner in _SCALAR and count > _KEEP_ITEMS:
            self.take(struct.calcsize(_SCALAR[inner]) * count)
            return _Long(count)
        if inner == _STRING and count > _KEEP_ITEMS:
            for _ in range(count):
                self.take(self.number("<Q"))
            return _Long(count)
        return [self.value(inner, depth + 1) for _ in range(count)]


class _Long:
    """A list too long to keep; only its length is remembered."""

    def __init__(self, count: int):
        self.count = count

    def __len__(self) -> int:
        return self.count


# Number formats (by their number in the file) for which the engine has a faster order on a processor.
_COPIED_X64 = {2, 12, 20}             # Q4_0, Q4_K, IQ4_NL
_COPIED_ARM = {2, 8, 12, 13, 14, 20}  # also Q8_0, Q5_K, Q6_K


def _header(path: Path) -> Tuple[Dict[str, Any], List[Tuple[str, int, int]], int]:
    """Fields, (tensor name, bytes, number format) of each tensor, and the file's size."""
    size = path.stat().st_size
    if size < 32:
        raise NotAModel("the file is too small to be a model")
    with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        read = _Reader(data, size)
        if read.take(4) != b"GGUF":
            raise NotAModel("this is not a GGUF model file")
        version = read.number("<I")
        if not 2 <= version <= 99:
            raise NotAModel(f"GGUF version {version} is not supported")
        tensor_count, field_count = read.number("<Q"), read.number("<Q")
        if tensor_count > 1_000_000 or field_count > 100_000:
            raise NotAModel("the file's header is damaged")
        fields: Dict[str, Any] = {}
        for _ in range(field_count):
            key = read.text()
            fields[key] = read.value(read.number("<I"))
        offsets: List[Tuple[int, str, int]] = []
        for _ in range(tensor_count):
            name = read.text()
            if not name:                      # zeros where the names should be: a file reserved but not filled
                raise NotAModel("the file is not complete (an unfinished download?)")
            dims = read.number("<I")
            if dims > 8:
                raise NotAModel("the file's header is damaged")
            read.take(8 * dims)
            form = read.number("<I")
            offsets.append((read.number("<Q"), name, form))
        align = fields.get("general.alignment") or 32
        start = (read.at + align - 1) // align * align
    if len({name for _, name, _ in offsets}) != len(offsets):
        raise NotAModel("the file's header is damaged")
    offsets.sort()
    ends = [offset for offset, _, _ in offsets[1:]] + [size - start]
    tensors = [(name, end - offset, form) for (offset, name, form), end in zip(offsets, ends)]
    if any(length < 0 for _, length, _ in tensors):
        raise NotAModel("the file ends too early (an unfinished download?)")
    return fields, tensors, size


def parts(path: Path) -> List[Path]:
    """All files of a model that is cut into "-00001-of-00003" pieces, or just the one file."""
    found = re.match(r"(.*)-(\d{5})-of-(\d{5})\.gguf$", path.name)
    if not found:
        return [path]
    total = int(found.group(3))
    return [path.with_name(f"{found.group(1)}-{i:05d}-of-{total:05d}.gguf") for i in range(1, total + 1)]


def read(path) -> Model:
    path = Path(path)
    fields: Dict[str, Any] = {}
    tensors: List[Tuple[str, int, int]] = []
    total = 0
    for part in parts(path):
        if not part.exists():
            raise NotAModel(f"a part of this model is missing: {part.name}")
        more, named, size = _header(part)
        fields = {**more, **fields}
        tensors += named
        total += size

    family = str(fields.get("general.architecture", "unknown"))

    def get(key: str, default: Any = 0) -> Any:
        value = fields.get(f"{family}.{key}", default)
        return default if value is None or isinstance(value, _Long) else value

    layers = int(get("block_count"))
    embedding = int(get("embedding_length"))
    heads = get("attention.head_count")
    heads = int(max(heads) if isinstance(heads, list) and heads else heads or 0)
    kv = get("attention.head_count_kv", heads)
    kv_heads = [int(k) for k in kv] if isinstance(kv, list) else [int(kv)] * layers
    # Newer models remember the conversation in some layers only; the others keep a small fixed state.
    fixed_state, every = get("attention.recurrent_layers", None), int(get("full_attention_interval") or 0)
    if isinstance(fixed_state, list) and len(fixed_state) == len(kv_heads):
        kv_heads = [0 if fixed else k for fixed, k in zip(fixed_state, kv_heads)]
    elif every > 1:
        kv_heads = [k if (i + 1) % every == 0 else 0 for i, k in enumerate(kv_heads)]
    size_each = embedding // heads if heads else 0

    expert = sum(length for name, length, _ in tensors if "_exps" in name)
    on_disk = sum(length for name, length, _ in tensors if name == "per_layer_token_embd.weight")
    table = on_disk + sum(length for name, length, _ in tensors if name == "token_embd.weight")
    copied = [(length, form) for name, length, form in tensors if name.endswith(".weight") and "token_embd" not in name]
    if not any(name == "output.weight" for name, _, _ in tensors):
        table = on_disk               # the word table also writes the output here, so all of it is read
    words = fields.get("tokenizer.ggml.tokens")
    return Model(
        path=str(path), file_size=total, name=str(fields.get("general.name") or path.stem), family=family,
        layers=layers, context=int(get("context_length")), embedding=embedding, heads=heads, kv_heads=kv_heads,
        key_size=int(get("attention.key_length", size_each)), value_size=int(get("attention.value_length", size_each)),
        experts=int(get("expert_count")), experts_used=int(get("expert_used_count")),
        weights=sum(length for _, length, _ in tensors), expert_weights=expert, table_weights=table, disk_weights=on_disk,
        copy_x64=sum(length for length, form in copied if form in _COPIED_X64), copy_arm=sum(length for length, form in copied if form in _COPIED_ARM),
        vocabulary=len(words) if words is not None else 0,
        chat_template=str(fields.get("tokenizer.chat_template") or ""),
        fields={k: v for k, v in fields.items() if not isinstance(v, (_Long, list)) and len(str(v)) < 200},
    )


def is_complete(path) -> Optional[str]:
    """None when every part of the model is present and readable, else the reason in plain words."""
    try:
        read(path)
        return None
    except (OSError, NotAModel, struct.error) as problem:
        return str(problem)
