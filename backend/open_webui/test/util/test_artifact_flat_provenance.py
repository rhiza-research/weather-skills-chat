"""Flat provenance histories: each step has an id and each input names the step that made it."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from open_webui.utils.artifacts import artifact_provenance, list_artifacts


def _step(id_, skill, *inputs):
    refs = [{"basename": f"{n}.zarr", "hash": "h", "node": n} for n in inputs]
    return {
        "id": id_,
        "skill": skill,
        "version": "1",
        "args": {},
        "input": refs if len(refs) > 1 else (refs[0] if refs else None),
    }


# difference(deaccumulate(ecmwf-fetch), reduce(rfe-fetch)) -> plot
FLAT = [
    _step("r", "rfe-fetch"),
    _step("m", "reduce", "r"),
    _step("e", "ecmwf-fetch"),
    _step("a", "deaccumulate", "e"),
    _step("d", "difference", "a", "m"),
    _step("p", "plot", "d"),
]


class FlatProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.artifacts = Path(self.tmp.name) / "artifacts"
        self.root = self.artifacts / "chat-f"
        self.root.mkdir(parents=True)
        self.patch = patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.artifacts)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def _png(self, chain, name="map.png"):
        info = PngInfo()
        info.add_text("weather_skills_history", json.dumps(chain))
        Image.new("RGB", (4, 4)).save(self.root / name, pnginfo=info)

    def test_crumbs_follow_first_inputs_back_from_the_last_step(self):
        self._png(FLAT)
        item = {i["path"]: i for i in list_artifacts("chat-f", provenance_depth=1)}["map.png"]
        self.assertEqual(item["provenance"], ["ecmwf-fetch", "deaccumulate", "difference", "plot"])

    def test_steps_keep_their_id_and_inputs_their_node(self):
        self._png(FLAT)
        steps = artifact_provenance("chat-f", "map.png")["branches"][0]["steps"]
        self.assertEqual([s["id"] for s in steps], ["r", "m", "e", "a", "d", "p"])
        self.assertEqual([i["node"] for i in steps[4]["input"]], ["a", "m"])
        self.assertIsNone(steps[0]["input"])

    def test_a_node_loop_does_not_hang(self):
        self._png([_step("p", "plot", "p")])
        self.assertEqual(artifact_provenance("chat-f", "map.png")["crumbs"], ["plot"])


if __name__ == "__main__":
    unittest.main()
