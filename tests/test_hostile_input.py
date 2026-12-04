"""Extract Workflow Lineage reads files it did not write, so treat them as hostile.

Covers the three layers behind the node: the PNG text-chunk reader (compressed
chunks must not inflate without limit), the lineage normaliser (odd JSON must
not raise), and the file read itself (size, file type, error text).
"""

import json
import math
import os
import random
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(__file__))
import _bootstrap  # noqa: F401
import fixtures
from wr import lineage, nodes, png_metadata

_SIG = b"\x89PNG\r\n\x1a\n"
_RESULT_KEYS = {
    "source", "recovered", "mode", "workflow_graph", "prompts", "models",
    "loras", "custom_nodes", "seed", "sampler", "warnings",
}


def _png(*chunks):
    return _SIG + fixtures._chunk(b"IHDR", b"\x00" * 13) + b"".join(chunks) + fixtures._chunk(b"IEND", b"")


def _ztxt(keyword, text):
    return fixtures._chunk(b"zTXt", keyword.encode() + b"\x00\x00" + zlib.compress(text.encode()))


def _itxt_compressed(keyword, text):
    body = keyword.encode() + b"\x00" + b"\x01\x00" + b"\x00" + b"\x00" + zlib.compress(text.encode())
    return fixtures._chunk(b"iTXt", body)


class _SmallLimits(unittest.TestCase):
    """Shrink the inflate limits so the tests need kilobytes, not gigabytes."""

    CHUNK = 1000
    TOTAL = 2500

    def setUp(self):
        saved = (png_metadata._MAX_INFLATED_CHUNK, png_metadata._MAX_INFLATED_TOTAL)
        png_metadata._MAX_INFLATED_CHUNK, png_metadata._MAX_INFLATED_TOTAL = self.CHUNK, self.TOTAL
        self.addCleanup(
            lambda: (
                setattr(png_metadata, "_MAX_INFLATED_CHUNK", saved[0]),
                setattr(png_metadata, "_MAX_INFLATED_TOTAL", saved[1]),
            )
        )


class DecompressionLimitTests(_SmallLimits):
    def test_real_limits_are_modest(self):
        # Restored copies of the shipped values: enough for any real workflow,
        # far too small to exhaust memory.
        self.doCleanups()
        self.assertLessEqual(png_metadata._MAX_INFLATED_CHUNK, 64 * 1024 * 1024)
        self.assertLessEqual(png_metadata._MAX_INFLATED_TOTAL, 128 * 1024 * 1024)
        self.assertGreaterEqual(png_metadata._MAX_INFLATED_CHUNK, 4 * 1024 * 1024)

    def test_oversized_ztxt_chunk_is_dropped_not_inflated(self):
        data = _png(_ztxt("workflow", "A" * (self.CHUNK * 50)))
        self.assertNotIn("workflow", png_metadata.extract_comfy_chunks(data))

    def test_oversized_compressed_itxt_chunk_is_dropped(self):
        data = _png(_itxt_compressed("prompt", "A" * (self.CHUNK * 50)))
        self.assertNotIn("prompt", png_metadata.extract_comfy_chunks(data))

    def test_compressed_itxt_within_limit_is_read(self):
        data = _png(_itxt_compressed("prompt", '{"1": {"class_type": "KSampler"}}'))
        self.assertIn("prompt", png_metadata.extract_comfy_chunks(data))

    def test_chunk_exactly_at_limit_is_read(self):
        data = _png(_ztxt("workflow", "A" * self.CHUNK))
        self.assertEqual(len(png_metadata.extract_comfy_chunks(data)["workflow"]), self.CHUNK)

    def test_total_budget_spans_many_small_chunks(self):
        # Each chunk is under the per-chunk cap; together they exceed the total.
        chunks = [_ztxt("k%d" % i, "A" * 900) for i in range(20)]
        kept = png_metadata.all_text_chunks(_png(*chunks))
        self.assertLessEqual(sum(len(v) for v in kept.values()), self.TOTAL)
        self.assertGreaterEqual(len(kept), 2)

    def test_repeated_keyword_is_inflated_once(self):
        calls = []
        real = png_metadata._inflate

        def counting(compressed, limit):
            calls.append(1)
            return real(compressed, limit)

        png_metadata._inflate = counting
        self.addCleanup(lambda: setattr(png_metadata, "_inflate", real))
        data = _png(*[_ztxt("workflow", "{}") for _ in range(25)])
        self.assertEqual(png_metadata.extract_comfy_chunks(data), {"workflow": "{}"})
        self.assertEqual(len(calls), 1)

    def test_gives_up_after_repeated_oversized_chunks(self):
        calls = []
        real = png_metadata._inflate

        def counting(compressed, limit):
            calls.append(1)
            return real(compressed, limit)

        png_metadata._inflate = counting
        self.addCleanup(lambda: setattr(png_metadata, "_inflate", real))
        bombs = [_ztxt("k%d" % i, "A" * (self.CHUNK * 50)) for i in range(200)]
        self.assertEqual(png_metadata.all_text_chunks(_png(*bombs)), {})
        self.assertEqual(len(calls), png_metadata._MAX_INFLATE_FAILURES)

    def test_one_bad_chunk_does_not_hide_a_good_one(self):
        data = _png(_ztxt("junk", "A" * (self.CHUNK * 50)), _ztxt("workflow", '{"nodes": []}'))
        self.assertEqual(png_metadata.extract_comfy_chunks(data), {"workflow": '{"nodes": []}'})

    def test_truncated_zlib_stream_is_dropped(self):
        whole = zlib.compress(b'{"a": 1}' * 20)
        body = b"workflow\x00\x00" + whole[: len(whole) // 2]
        data = _png(fixtures._chunk(b"zTXt", body))
        self.assertEqual(png_metadata.extract_comfy_chunks(data).get("workflow", ""), "")


class PngReaderFuzzTests(unittest.TestCase):
    def test_mutated_png_never_raises_unexpectedly(self):
        rng = random.Random(3376)
        base = bytearray(fixtures.comfy_png_compressed())
        for _ in range(400):
            data = bytearray(base)
            for _ in range(rng.randint(1, 8)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            if rng.random() < 0.3:
                data = data[: rng.randrange(len(data))]
            try:
                chunks = png_metadata.extract_comfy_chunks(bytes(data))
            except png_metadata.NotAPngError:
                continue
            nodes._local_recover(bytes(data))  # and the layer above it
            self.assertTrue(all(isinstance(v, str) for v in chunks.values()))


def _prompt(inputs=None, **node):
    node.setdefault("class_type", "KSampler")
    node["inputs"] = inputs if inputs is not None else {}
    return {"1": node}


class HostileStructureTests(unittest.TestCase):
    def _assert_shape(self, result):
        self.assertEqual(set(result) - {"raw"}, _RESULT_KEYS)
        self.assertIsInstance(result["recovered"], bool)
        self.assertTrue(result["seed"] is None or isinstance(result["seed"], int))
        self.assertTrue(result["sampler"] is None or isinstance(result["sampler"], str))
        for key in ("models", "loras", "custom_nodes", "warnings"):
            self.assertTrue(all(isinstance(x, str) for x in result[key]), key)
        self.assertIsInstance(result["prompts"]["positive"], str)
        self.assertIsInstance(result["prompts"]["negative"], str)
        self.assertTrue(result["workflow_graph"] is None or isinstance(result["workflow_graph"], dict))

    def test_odd_but_valid_json_does_not_raise(self):
        text_node = {"class_type": "CLIPTextEncode", "inputs": {"text": "hi"}}
        cases = {
            "seed is infinity": (None, '{"1":{"class_type":"KSampler","inputs":{"seed":1e999}}}'),
            "seed is NaN": (None, '{"1":{"class_type":"KSampler","inputs":{"seed":NaN}}}'),
            "seed has 5000 digits": (None, '{"1":{"class_type":"KSampler","inputs":{"seed":%s}}}' % ("9" * 5000)),
            "_meta is a string": (None, json.dumps({"1": dict(text_node, _meta="x")})),
            "_meta is a list": (None, json.dumps({"1": dict(text_node, _meta=[1])})),
            "title is a dict": (None, json.dumps({"1": dict(text_node, _meta={"title": {"a": 1}})})),
            "workflow nodes is a number": ('{"nodes": 5}', json.dumps(_prompt())),
            "subgraphs is a number": ('{"definitions": {"subgraphs": 7}}', json.dumps(_prompt())),
            "subgraph nodes is a number": ('{"definitions": {"subgraphs": [{"nodes": 3}]}}', json.dumps(_prompt())),
            "properties is a list": ('{"nodes": [{"type": "X", "properties": [1]}]}', json.dumps(_prompt())),
            "class_type is a dict": (None, json.dumps({"1": {"class_type": {"a": 1}, "inputs": {}}})),
            "inputs is a list": (None, json.dumps({"1": {"class_type": "X", "inputs": [1, 2]}})),
            "prompt is a list": (None, "[1, 2, 3]"),
            "prompt is a string": (None, '"hello"'),
            "workflow is a number": ("5", None),
            "workflow is a list": ("[1]", None),
            "deeply nested workflow": ("[" * 100000 + "]" * 100000, json.dumps(_prompt())),
            "deeply nested prompt": (None, '{"a":' * 100000 + "1" + "}" * 100000),
            "not JSON": ("{{{{", "nope"),
        }
        for name, (workflow, prompt) in cases.items():
            with self.subTest(name):
                self._assert_shape(lineage.normalize_embedded_metadata(workflow, prompt))

    def test_non_finite_seed_is_not_reported(self):
        for raw in ("1e999", "-1e999", "NaN"):
            prompt = '{"1":{"class_type":"KSampler","inputs":{"seed":%s}}}' % raw
            self.assertIsNone(lineage.normalize_embedded_metadata(None, prompt)["seed"])

    def test_non_object_metadata_is_not_a_recovery(self):
        result = lineage.normalize_embedded_metadata("5", '"hello"')
        self.assertFalse(result["recovered"])
        self.assertIsNone(result["workflow_graph"])

    def test_coerce_contract_drops_non_finite_seed(self):
        for seed in (math.inf, -math.inf, math.nan):
            self.assertIsNone(lineage.coerce_contract({"seed": seed}, "local")["seed"])

    def test_random_structures_never_raise(self):
        rng = random.Random(341)
        keys = [
            "class_type", "inputs", "_meta", "title", "nodes", "definitions",
            "subgraphs", "properties", "cnr_id", "type", "seed", "noise_seed",
            "sampler_name", "text", "ckpt_name", "lora_name", "model", "1", "2",
        ]
        leaves = [
            None, True, False, 0, -1, 7, 2 ** 70, 1.5, math.inf, -math.inf, math.nan,
            "", "x", "positive", "negative prompt", "CLIPTextEncode", "KSampler",
            "comfy-core", "a.safetensors",
        ]

        def value(depth):
            roll = rng.random()
            if depth <= 0 or roll < 0.35:
                return rng.choice(leaves)
            if roll < 0.55:
                return [value(depth - 1) for _ in range(rng.randint(0, 3))]
            return {rng.choice(keys): value(depth - 1) for _ in range(rng.randint(0, 4))}

        for i in range(600):
            workflow, prompt = value(4), value(4)
            if i % 2:  # exercise the JSON-text entry point as well
                workflow, prompt = json.dumps(workflow), json.dumps(prompt)
            result = lineage.normalize_embedded_metadata(workflow, prompt)
            self._assert_shape(result)
            nodes._lineage_json(result)  # must always serialise


class FileReadTests(unittest.TestCase):
    def setUp(self):
        saved = nodes.folder_paths
        nodes.folder_paths = None  # these call recover_from_file directly
        self.addCleanup(lambda: setattr(nodes, "folder_paths", saved))
        self.dir = tempfile.mkdtemp()

    def test_missing_file_warning_does_not_reveal_the_path(self):
        path = os.path.join(self.dir, "private-folder-name", "x.png")
        result = nodes.recover_from_file(path)
        self.assertFalse(result["recovered"])
        self.assertTrue(result["warnings"])
        self.assertNotIn("private-folder-name", " ".join(result["warnings"]))

    def test_directory_is_refused_gracefully(self):
        result = nodes.recover_from_file(self.dir)
        self.assertFalse(result["recovered"])
        self.assertTrue(result["warnings"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_named_pipe_is_refused_without_blocking(self):
        fifo = os.path.join(self.dir, "pipe.png")
        os.mkfifo(fifo)
        result = nodes.recover_from_file(fifo)  # would hang forever if opened
        self.assertFalse(result["recovered"])

    def test_oversized_file_is_skipped(self):
        path = os.path.join(self.dir, "big.png")
        with open(path, "wb") as fh:
            fh.write(fixtures.comfy_png())
        saved = nodes._MAX_IMAGE_BYTES
        nodes._MAX_IMAGE_BYTES = 64
        self.addCleanup(lambda: setattr(nodes, "_MAX_IMAGE_BYTES", saved))
        result = nodes.recover_from_file(path)
        self.assertFalse(result["recovered"])
        self.assertTrue(any("large" in w.lower() for w in result["warnings"]))

    def test_lineage_json_survives_a_graph_too_deep_to_serialise(self):
        deep = {}
        cursor = deep
        for _ in range(20000):  # built in a loop; json.dumps recurses and fails
            cursor["n"] = {}
            cursor = cursor["n"]
        result = lineage.empty_result("local")
        result["workflow_graph"] = deep
        parsed = json.loads(nodes._lineage_json(result))
        self.assertIsNone(parsed["workflow_graph"])
        self.assertTrue(parsed["warnings"])


if __name__ == "__main__":
    unittest.main()
