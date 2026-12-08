"""Regression tests for LiDAR geometry, object identity and replay."""
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from zipfile import ZipFile

import numpy as np
from scaling_me.centerpoint import CATEGORIES, bind_bundle, decode, pillars
from scaling_me.lidar_export import LidarExport
from scaling_me.lidar_verify import point_support, verify_scene


class LidarContracts(unittest.TestCase):
    def test_bundle_refuses_checksum_mismatch(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bad.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("SHA256SUMS.txt", "0" * 64 + "  hf_models.lock.json\n")
                archive.writestr("hf_models.lock.json", "{}")
            with self.assertRaisesRegex(ValueError, "archive checksum"):
                bind_bundle(path)

    def test_single_sweep_features(self):
        params = dict(point_cloud_range=[0, 0, 0, 2, 2, 2], voxel_size=[1, 1, 2], max_voxel_size=2)
        pts = np.array([[0.2, 0.3, 0.4, 171], [0.6, 0.7, 0.8, 128], [2, 1, 1, 255]], np.float32)
        features, keys, grid = pillars(pts, params)
        self.assertEqual(grid, (2, 2))
        self.assertEqual(keys.tolist(), [0])
        np.testing.assert_allclose(
            features[0, 0], [0.2, 0.3, 0.4, 0, -0.2, -0.2, -0.2, -0.3, -0.2], atol=1e-6
        )
        self.assertFalse(features[0, 2:].any())

    def test_decode_order_and_yaw(self):
        def tensor(values):
            return np.array(values, np.float32).reshape(1, -1, 1, 1)

        params = dict(
            class_names=["CAR"],
            detection_score_thresholds=dict(
                distance_bin_upper_limits=[50], min_confidence_scores={"CAR": [0.4]}
            ),
            yaw_norm_thresholds=[0.3],
            point_cloud_range=[0, 0, -4, 10, 10, 6],
            voxel_size=[0.32, 0.32, 10],
            downsample_factor=2,
        )
        outs = list(map(tensor, ([2], [0.5, 0.25], [1], np.log([2, 4, 1.5]), [1, 0], [0, 0])))
        remap = [np.zeros((len(CATEGORIES), len(CATEGORIES))) for _ in range(3)]
        ((name, _, box, _),) = decode(outs, params, remap)
        self.assertEqual(name, "CAR")
        np.testing.assert_allclose(box[:6], [0.32, 0.16, 1, 4, 2, 1.5], atol=1e-6)
        self.assertAlmostEqual(np.cos(box[6]), -1)

    def test_scene_identity_and_pose_gap(self):
        box = np.array([5, 0, 1, 4, 2, 2, np.pi / 2])

        class Detector:
            def detect(self, pts):
                return [("CAR", 0.7, box, None)]

        pts = np.array([[5, 1.8, 1, 0], [6.5, 0, 1, 0], [5, 0, 4, 0]])
        pose = np.array([0, 0, 0, 0, 0, 0, 1])
        with TemporaryDirectory() as name:
            path = Path(name)
            export = LidarExport(Detector(), path)
            for i, (p, ident) in enumerate(
                [(pose, "track-1"), (pose, "track-1"), (None, "frame-3000000000-0"), (pose, "track-2")],
                1,
            ):
                ns = i * 10**9
                expected = {ident: ("CAR", 0.7, box.tolist())}
                msg = export.emit(ns, str(i), pts, p)
                verify_scene(msg.SerializeToString(), ns, expected)
                self.assertEqual(point_support(pts, expected)["points_per_box"], [1])
                self.assertEqual(
                    (path / "lidar_trk_annos" / (str(i) + ".json")).exists(), p is not None
                )
                msg.entities[0].cubes[0].size.x += 1
                with self.assertRaisesRegex(ValueError, "Foxglove"):
                    verify_scene(msg.SerializeToString(), ns, expected)

    def test_decode_prevents_ghost_suppression(self):
        # Box A (x=0, score=0.95) suppresses Box B (x=2.0, score=0.85, iou(A,B) > 0.1).
        # Box C (x=4.2, score=0.75) has iou(A,C) == 0 and iou(B,C) > 0.1 and must NOT be
        # suppressed by already-rejected ghost Box B.
        h, w = 1, 10
        heat = np.full((1, 1, h, w), -20.0, np.float32)
        reg = np.zeros((1, 2, h, w), np.float32)
        height = np.full((1, 1, h, w), 1.0, np.float32)
        dim = np.zeros((1, 3, h, w), np.float32)
        rot = np.zeros((1, 2, h, w), np.float32)
        vel = np.zeros((1, 2, h, w), np.float32)
        # Voxel pitch 1.0 * downsample 1 -> x == grid_x
        specs = [(0, 3.0, 0.0), (2, 1.7, 0.0), (4, 1.1, 0.2)]
        for gx, logit, dx in specs:
            heat[0, 0, 0, gx] = logit
            reg[0, 0, 0, gx] = dx
            dim[0, :, 0, gx] = np.log([2.0, 3.2, 1.5])
            rot[0, :, 0, gx] = [1.0, 0.0]
        params = dict(
            class_names=["CAR"],
            detection_score_thresholds=dict(
                distance_bin_upper_limits=[50], min_confidence_scores={"CAR": [0.4]}
            ),
            yaw_norm_thresholds=[0.3],
            point_cloud_range=[0, -5, -4, 10, 5, 6],
            voxel_size=[1.0, 1.0, 10],
            downsample_factor=1,
        )
        remap = [np.zeros((len(CATEGORIES), len(CATEGORIES))) for _ in range(3)]
        kept = decode([heat, reg, height, dim, rot, vel], params, remap)
        xs = sorted(round(float(box[0]), 2) for _, _, box, _ in kept)
        self.assertEqual(xs, [0.0, 4.2])

    def test_bundle_rejects_oversized_member(self):
        from hashlib import sha256
        import json

        with TemporaryDirectory() as directory:
            path = Path(directory) / "oversized.zip"
            payload = b"x" * 100
            lock = {
                "models": {
                    "centerpoint_tiny": {
                        "revision": "rev1",
                        "files": [
                            {
                                "repo_path": "tiny/a.onnx",
                                "local_path": "models/a.onnx",
                                "bytes": 10,
                                "sha256": sha256(payload).hexdigest(),
                                "kind": "weight",
                            }
                        ],
                    }
                }
            }
            lock_bytes = json.dumps(lock).encode("utf-8")
            sums = (
                f"{sha256(lock_bytes).hexdigest()}  hf_models.lock.json\n"
                f"{sha256(payload).hexdigest()}  models/a.onnx\n"
            )
            with ZipFile(path, "w") as archive:
                archive.writestr("SHA256SUMS.txt", sums)
                archive.writestr("hf_models.lock.json", lock_bytes)
                archive.writestr("models/a.onnx", payload)
            with self.assertRaisesRegex(ValueError, "size bound"):
                bind_bundle(path)
