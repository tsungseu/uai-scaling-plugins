"""Unit tests for sensor timing/SLERP, OEM7 guards, recipes decoding, and UTF-8 save."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from scaling_me.common import read, save
from scaling_me.recipes import decode, resized, tensor
from scaling_me.sensors.common import ReplayError
from scaling_me.sensors.geometry import rigid
from scaling_me.sensors.nav import ascii_record, corrimus, oem_crc
from scaling_me.sensors.timing import Poses, nearest, quat_from_matrix, quat_matrices, to_world


class SensorAndRecipeContracts(unittest.TestCase):
    def test_quaternion_slerp_and_to_world_deskew(self):
        theta = np.pi / 2
        r0 = np.eye(3)
        r1 = np.array([[np.cos(theta), -np.sin(theta), 0.0],
                       [np.sin(theta), np.cos(theta), 0.0],
                       [0.0, 0.0, 1.0]])
        q0 = quat_from_matrix(r0)
        q1 = quat_from_matrix(r1)
        poses = Poses([100_000_000, 120_000_000], [[0, 0, 0], [2, 0, 0]], [q0, q1])
        rs, ts, valid = poses.query([100_000_000, 110_000_000, 120_000_000, 200_000_000])
        self.assertEqual(valid.tolist(), [True, True, True, False])
        np.testing.assert_allclose(rs[0], r0, atol=1e-6)
        np.testing.assert_allclose(rs[2], r1, atol=1e-6)
        np.testing.assert_allclose(ts[1], [1.0, 0.0, 0.0], atol=1e-6)
        # Halfway SLERP should rotate +x to (cos(pi/4), sin(pi/4), 0)
        mid_vec = rs[1] @ np.array([1.0, 0.0, 0.0])
        np.testing.assert_allclose(mid_vec, [np.sqrt(0.5), np.sqrt(0.5), 0.0], atol=1e-6)

        pts = np.array([[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)
        world, covered = to_world(pts, np.array([100_000_000, 110_000_000], np.int64), poses, np.eye(4))
        self.assertTrue(covered.all())
        np.testing.assert_allclose(world[0], [1.0, 0.0, 0.0], atol=1e-6)
        np.testing.assert_allclose(world[1], [1.0 + np.sqrt(0.5), np.sqrt(0.5), 0.0], atol=1e-6)

    def test_nearest_enforces_8ms_threshold(self):
        stamps = [100_000_000, 110_000_000, 120_000_000]
        self.assertEqual(nearest(stamps, 113_000_000), 1)
        with self.assertRaisesRegex(ReplayError, "8 ms"):
            nearest(stamps, 130_000_000)

    def test_rigid_rejects_reflection(self):
        ref = np.eye(4)
        ref[0, 0] = -1.0
        with self.assertRaises(ReplayError):
            rigid(ref)

    def test_truncated_nav_records_raise_replay_error(self):
        with self.assertRaises(ReplayError):
            corrimus(b"<CORRIMUS 2000 100.0\n", 125)
        body = b"RAWIMUA,COM1,0"
        crc = f"{oem_crc(body):08x}".encode("ascii")
        with self.assertRaises(ReplayError):
            ascii_record(b"#" + body + b"*" + crc)

    def test_recipes_det_clips_and_filters_degenerate_boxes(self):
        logits = np.full((1, 300, 80), -20.0, np.float32)
        boxes = np.zeros((1, 300, 4), np.float32)
        logits[0, 0, 2] = 4.0
        boxes[0, 0] = [0.05, 0.5, 0.2, 0.4]  # extends past left edge -> clipped to x1=0
        logits[0, 1, 2] = 3.0
        boxes[0, 1] = [1.5, 0.5, 0.1, 0.1]  # entirely outside -> x1==x2==w -> dropped
        labels = {str(i): f"cls{i}" for i in range(80)}
        out = decode("det", {"logits": logits, "pred_boxes": boxes}, labels, (100, 100))
        self.assertEqual(len(out["detections"]), 1)
        self.assertEqual(out["detections"][0]["xyxy"][0], 0.0)
        self.assertAlmostEqual(out["detections"][0]["xyxy"][2], 15.0, places=4)

        img = Image.new("RGB", (64, 48), (128, 64, 32))
        arr = tensor(resized(img, "weather"), "weather")
        self.assertEqual(arr.shape, (1, 3, 224, 224))
        self.assertEqual(arr.dtype, np.float32)

    def test_common_save_utf8_and_error_cleanup(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "unicode.json"
            payload = {"note": "中文路径与标注测试", "ok": True}
            save(target, payload)
            self.assertEqual(read(target), payload)
            bad = Path(tmp) / "bad.json"
            with self.assertRaises(ValueError):
                save(bad, {"nan": float("nan")})
            self.assertFalse(bad.exists())
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["nested"])


if __name__ == "__main__":
    unittest.main()
