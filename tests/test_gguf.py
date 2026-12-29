"""The model reader must size any model from its file, and call a damaged file damaged."""

import os
import random
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from manyhands import gguf  # noqa: E402


def text(value):
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def field(key, value):
    if isinstance(value, bool):
        return text(key) + struct.pack("<I?", 7, value)
    if isinstance(value, int):
        return text(key) + struct.pack("<II", 4, value)
    if isinstance(value, float):
        return text(key) + struct.pack("<If", 6, value)
    if isinstance(value, str):
        return text(key) + struct.pack("<I", 8) + text(value)
    if value and isinstance(value[0], bool):
        return text(key) + struct.pack("<IIQ", 9, 7, len(value)) + bytes(value)
    if value and isinstance(value[0], str):
        return text(key) + struct.pack("<IIQ", 9, 8, len(value)) + b"".join(text(v) for v in value)
    return text(key) + struct.pack("<IIQ", 9, 4, len(value)) + b"".join(struct.pack("<I", v) for v in value)


def build(path, fields, tensors, cut=0):
    """tensors: (name, bytes). The data is empty space; only sizes matter here."""
    info, at = b"", 0
    for name, size in tensors:
        info += text(name) + struct.pack("<I", 1) + struct.pack("<Q", size) + struct.pack("<I", 0) + struct.pack("<Q", at)
        at += (size + 31) // 32 * 32
    head = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(fields)) + b"".join(field(k, v) for k, v in fields.items()) + info
    head += b"\0" * (-len(head) % 32)
    with open(path, "wb") as out:
        out.write(head)
        out.truncate(len(head) + at - cut)


DENSE = {"general.architecture": "newkind", "general.name": "New Kind 1B", "newkind.block_count": 2, "newkind.context_length": 8192,
         "newkind.embedding_length": 64, "newkind.attention.head_count": 4, "newkind.attention.head_count_kv": 2,
         "tokenizer.ggml.tokens": [f"t{i}" for i in range(3000)], "tokenizer.chat_template": "{{ messages }}"}


class ModelFiles(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "m.gguf"

    def tearDown(self):
        self.folder.cleanup()

    def test_hollow_file_is_not_a_model(self):
        """A download that reserved its space but was never filled has the right length and zeros inside."""
        build(self.path, DENSE, [("blk.0.a.weight", 1000), ("blk.1.a.weight", 1000), ("output.weight", 500)])
        whole = self.path.read_bytes()
        cut = whole.index(b"blk.1.a.weight") - 8
        self.path.write_bytes(whole[:cut] + b"\0" * (len(whole) - cut))
        self.assertIn("not complete", gguf.is_complete(self.path))

    def test_layers_that_do_not_remember_words(self):
        tensors = [("blk.0.a.weight", 1000)]
        fields = {**DENSE, "newkind.block_count": 8}
        build(self.path, fields, tensors)
        every = gguf.read(self.path).conversation_bytes(1000)
        build(self.path, {**fields, "newkind.full_attention_interval": 4}, tensors)
        self.assertEqual(gguf.read(self.path).conversation_bytes(1000), every // 4)
        build(self.path, {**fields, "newkind.attention.recurrent_layers": [True, False] * 4}, tensors)
        self.assertEqual(gguf.read(self.path).conversation_bytes(1000), every // 2)

    def test_look_up_tables_are_not_read_whole(self):
        tensors = [("token_embd.weight", 3200), ("blk.0.a.weight", 6400), ("per_layer_token_embd.weight", 64000)]
        build(self.path, DENSE, tensors)
        model = gguf.read(self.path)
        self.assertEqual((model.disk_weights, model.active_bytes), (64000, 9600))
        build(self.path, DENSE, tensors + [("output.weight", 3200)])
        self.assertEqual(gguf.read(self.path).active_bytes, 9600)

    def test_dense_model(self):
        build(self.path, DENSE, [("token_embd.weight", 3200), ("blk.0.a.weight", 6400), ("blk.1.a.weight", 6400), ("output.weight", 3200)])
        m = gguf.read(self.path)
        self.assertEqual((m.name, m.family, m.layers, m.context, m.vocabulary), ("New Kind 1B", "newkind", 2, 8192, 3000))
        self.assertEqual(m.weights, 19200)
        self.assertEqual(m.active_bytes, 16000)                    # the input table is not read as a whole
        self.assertEqual(m.conversation_bytes(1000), 2 * 2 * (16 + 16) * 1000 * 2)
        self.assertEqual(m.chat_template, "{{ messages }}")

    def test_shared_table_is_read(self):
        build(self.path, DENSE, [("token_embd.weight", 3200), ("blk.0.a.weight", 6400)])
        self.assertEqual(gguf.read(self.path).active_bytes, 9600)

    def test_experts(self):
        fields = {**DENSE, "newkind.expert_count": 8, "newkind.expert_used_count": 2}
        build(self.path, fields, [("blk.0.attn.weight", 3200), ("blk.0.ffn_up_exps.weight", 32000), ("output.weight", 320)])
        m = gguf.read(self.path)
        self.assertEqual(m.expert_weights, 32000)
        self.assertEqual(m.active_bytes, 3200 + 320 + 8000)

    def test_heads_per_layer(self):
        fields = {**DENSE, "newkind.attention.head_count_kv": [2, 0], "newkind.attention.key_length": 10, "newkind.attention.value_length": 10}
        build(self.path, fields, [("a", 64)])
        self.assertEqual(gguf.read(self.path).conversation_bytes(10, 1.0), 2 * 20 * 10)

    def test_model_in_parts(self):
        names = [Path(self.folder.name) / f"big-0000{i}-of-00002.gguf" for i in (1, 2)]
        build(names[0], DENSE, [("a", 640)])
        self.assertIn("missing", gguf.is_complete(names[0]))
        build(names[1], {"general.architecture": "newkind"}, [("b", 320)])
        self.assertEqual(gguf.read(names[0]).weights, 960)
        self.assertEqual(gguf.read(names[0]).layers, 2)

    def test_unfinished_download(self):
        build(self.path, DENSE, [("a", 6400), ("b", 6400)], cut=7000)
        self.assertIsNotNone(gguf.is_complete(self.path))

    def test_damaged_files_never_crash(self):
        build(self.path, DENSE, [("a", 640), ("b", 640)])
        good = self.path.read_bytes()
        self.assertIsNone(gguf.is_complete(self.path))
        luck = random.Random(7)
        for turn in range(400):
            raw = bytearray(good)
            if turn % 2:
                raw = raw[:luck.randrange(len(raw))]
            else:
                for _ in range(8):
                    raw[luck.randrange(min(len(raw), 400))] = luck.randrange(256)
            self.path.write_bytes(bytes(raw))
            gguf.is_complete(self.path)                              # must return, never raise
        self.path.write_bytes(b"")
        self.assertIsNotNone(gguf.is_complete(self.path))
        self.path.write_bytes(b"PK\x03\x04" + b"0" * 100)
        self.assertIn("not a GGUF", gguf.is_complete(self.path))


if __name__ == "__main__":
    unittest.main()
