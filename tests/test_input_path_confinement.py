"""ExtractWorkflowLineage must only read files inside ComfyUI-managed folders.

When the input directory is empty the image widget is a free STRING, so the
submitted prompt chooses the path. The old code fell back to the raw value
whenever ComfyUI refused it, and older ComfyUI did not check the path at all.
"""

import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _bootstrap  # noqa: F401
import fixtures
from wr import nodes

_KINDS = ("input", "output", "temp")


def _fake_folder_paths(root, raise_outside=False):
    """Stand-in for ComfyUI's folder_paths. raise_outside=False mimics ComfyUI
    before v0.28.0 (no check); True mimics newer ComfyUI (raises)."""
    dirs = {k: os.path.join(root, k) for k in _KINDS}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)

    def get_annotated_filepath(name):
        base = dirs["input"]
        for kind in _KINDS:
            suffix = " [%s]" % kind
            if name.endswith(suffix):
                name, base = name[: -len(suffix)], dirs[kind]
        full = os.path.join(base, name)
        if raise_outside:
            rb = os.path.realpath(base)
            if os.path.commonpath([rb, os.path.realpath(full)]) != rb:
                raise ValueError("path outside folder")
        return full

    return types.SimpleNamespace(
        get_input_directory=lambda: dirs["input"],
        get_output_directory=lambda: dirs["output"],
        get_temp_directory=lambda: dirs["temp"],
        get_annotated_filepath=get_annotated_filepath,
    )


class InputPathConfinementTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        outside = tempfile.mkdtemp()
        self.secret = os.path.join(outside, "secret.png")
        with open(self.secret, "wb") as fh:
            fh.write(fixtures.comfy_png())
        saved = nodes.folder_paths
        self.addCleanup(lambda: setattr(nodes, "folder_paths", saved))

    def _use(self, raise_outside=False):
        nodes.folder_paths = _fake_folder_paths(self.root, raise_outside)
        return nodes.folder_paths

    def _put(self, folder, name):
        with open(os.path.join(folder, name), "wb") as fh:
            fh.write(fixtures.comfy_png())

    def test_file_in_input_dir_is_recovered(self):
        fp = self._use()
        self._put(fp.get_input_directory(), "cat.png")
        out = nodes.ExtractWorkflowLineage().recover("cat.png")
        self.assertEqual(out[0], "a photograph of a cat")

    def test_annotated_output_file_is_allowed(self):
        fp = self._use()
        self._put(fp.get_output_directory(), "made.png")
        out = nodes.ExtractWorkflowLineage().recover("made.png [output]")
        self.assertEqual(out[0], "a photograph of a cat")

    def test_relative_traversal_refused_on_unchecking_comfyui(self):
        fp = self._use(raise_outside=False)
        rel = os.path.relpath(self.secret, fp.get_input_directory())
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover(rel)

    def test_absolute_path_refused(self):
        self._use(raise_outside=False)
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover(self.secret)

    def test_no_fallback_to_raw_value_when_comfyui_refuses(self):
        self._use(raise_outside=True)
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover(self.secret)

    def test_symlink_out_of_input_dir_refused(self):
        fp = self._use()
        os.symlink(self.secret, os.path.join(fp.get_input_directory(), "x.png"))
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover("x.png")

    def test_sibling_folder_sharing_the_name_prefix_is_refused(self):
        # <root>/input_private must not count as inside <root>/input.
        fp = self._use()
        sibling = fp.get_input_directory() + "_private"
        os.makedirs(sibling)
        self._put(sibling, "s.png")
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover("../input_private/s.png")

    def test_annotation_cannot_be_combined_with_traversal(self):
        self._use()
        rel = os.path.relpath(self.secret, nodes.folder_paths.get_output_directory())
        with self.assertRaises(ValueError):
            nodes.ExtractWorkflowLineage().recover(rel + " [output]")

    def test_odd_values_are_refused_cleanly(self):
        self._use()
        cls = nodes.ExtractWorkflowLineage
        for bad in ("a\x00b.png", 5, None, ["x.png"], {"a": 1}):
            with self.subTest(repr(bad)):
                self.assertIsInstance(cls.VALIDATE_INPUTS(image=bad), str)
                with self.assertRaises(ValueError):
                    cls().recover(bad)

    def test_empty_value_reads_nothing(self):
        self._use()
        cls = nodes.ExtractWorkflowLineage
        self.assertIsInstance(cls.VALIDATE_INPUTS(image=""), str)
        self.assertEqual(json.loads(cls().recover("")[5])["recovered"], False)

    def test_validate_inputs(self):
        fp = self._use()
        self._put(fp.get_input_directory(), "cat.png")
        cls = nodes.ExtractWorkflowLineage
        self.assertIs(cls.VALIDATE_INPUTS(image="cat.png"), True)
        self.assertIsInstance(cls.VALIDATE_INPUTS(image=self.secret), str)
        self.assertIsInstance(cls.VALIDATE_INPUTS(image="nope.png"), str)


if __name__ == "__main__":
    unittest.main()
