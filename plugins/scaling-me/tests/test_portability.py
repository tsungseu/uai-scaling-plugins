"""Exercise the portable resource and model-binding contracts without weights."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scaling_me.backend import bind
from scaling_me.common import sha
from scaling_me.inputs import RESOURCES, m18_calibration
from scaling_me.recipes import validate_model_sources
from scaling_me.sensors.geometry import P
from scaling_me.sensors.nav import enum_value


class PortableDeployment(unittest.TestCase):
    def test_model_directory_binding(self):
        with TemporaryDirectory() as tmp:
            cfg = bind(None, None, None, tmp)
            self.assertEqual(set(cfg), {"manifest", "manifest_sha256", "models_dir"})
            self.assertEqual(cfg["models_dir"], str(Path(tmp).resolve()))
            self.assertEqual(cfg["manifest_sha256"], sha(cfg["manifest"]))
            models = json.loads(Path(cfg["manifest"]).read_bytes())["models"]
            validate_model_sources(models)
            for m in models:
                self.assertEqual(m["path"], m["name"] + ".onnx")
                self.assertEqual(m["backend"], "onnx")

    def test_sensor_resources(self):
        _, hashes = m18_calibration(RESOURCES)
        self.assertEqual(len(hashes), 9)
        self.assertEqual(P.shape, (4, 4))
        self.assertEqual(enum_value("NovatelInertialSolutionStatus", "INS_SOLUTION_GOOD"), 3)
