"""Bind portable A1 models and expose the plugin inference interface."""
from pathlib import Path
import sys

import numpy as np

from . import recipes
from .common import read, require, sha, state_path


def bind(repo, manifest, runner, models_dir=None):
    if manifest is None:
        require(models_dir is not None, "supply --models-dir or --manifest")
        manifest = Path(__file__).parent / "resources/models.json"
    manifest = Path(manifest).resolve(strict=True)
    cfg = dict(manifest=str(manifest), manifest_sha256=sha(manifest))
    if runner is not None:
        cfg["runner"] = str(Path(runner).resolve(strict=True))
    if models_dir is not None:
        cfg["models_dir"] = str(Path(models_dir).resolve(strict=True))
    return cfg


class OnnxRunner:
    gpu_ms = None

    def __init__(self, path):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        # Avoid spinning across the other five idle inference sessions.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        require(len(inputs) == 1, "expected a single A1 image input")
        self.input_name = inputs[0].name
        self.outputs = [o.name for o in self.session.get_outputs()]

    def run(self, batch):
        values = self.session.run(self.outputs, {self.input_name: batch})
        return dict(zip(self.outputs, values))


class LocalModels:
    def __init__(self, cfg):
        manifest = Path(cfg["manifest"])
        require(sha(manifest) == cfg["manifest_sha256"], "deployment manifest changed; run prepare-models")
        specs = read(manifest)["models"]
        recipes.validate_model_sources(specs)
        self.specs = {m["name"]: m for m in specs}
        self.runners = {}
        try:
            for role, spec in self.specs.items():
                path = Path(spec["path"])
                if cfg.get("models_dir"):
                    path = Path(cfg["models_dir"]) / path.name
                elif not path.is_absolute():
                    path = manifest.parent / path
                require(sha(path) == spec["sha256"], f"{role}: deployment hash mismatch")
                if spec["backend"] == "onnx":
                    engine = OnnxRunner(str(path))
                else:
                    require(cfg.get("runner"), "TensorRT deployment requires --runner-dir")
                    if cfg["runner"] not in sys.path:
                        sys.path.insert(0, cfg["runner"])
                    import mdas_scene_native
                    engine = mdas_scene_native.Runner(role, spec["backend"], str(path), spec["sha256"])
                self.runners[role] = engine
                h, w = (320, 640) if role in ("lanes", "domain") else ((640, 640) if role == "det" else (224, 224))
                raw = engine.run(np.zeros((1, 3, h, w), np.float32))
                recipes.decode(role, raw, spec["parameters"].get("labels"), (w, h))
        except BaseException:
            self.close()
            raise

    def infer(self, role, image):
        spec = self.specs[role]
        runner = self.runners[role]
        raw = runner.run(recipes.tensor(recipes.resized(image, role), role))
        return dict(**recipes.decode(role, raw, spec["parameters"].get("labels"), image.size, True),
                    backend=spec["backend"], gpu_ms=runner.gpu_ms, sha256=spec["sha256"])

    def predict(self, batch):
        """Implement the graph adapter's boxes2d contract on original JPEG pixels."""
        from PIL import Image

        classes = {v: int(k) for k, v in self.specs["det"]["parameters"]["labels"].items()}
        predictions = []
        for frame in batch:
            views = {}
            for camera, view in frame.views.items():
                with Image.open(view.source_path) as original:
                    detections = self.infer("det", original.convert("RGB"))["detections"]
                rows = []
                for obj in detections:
                    box = [v * view.scale[i % 2] + view.pad[i % 2] for i, v in enumerate(obj["xyxy"])]
                    rows.append(dict(box=box, class_id=classes[obj["label"]], score=obj["score"]))
                views[camera] = dict(boxes2d=rows)
            predictions.append(dict(key=frame.key, views=views))
        return predictions

    def close(self):
        self.runners.clear()


def build_backend(options):
    """Load the deployment bound by prepare-models at the next Clip boundary."""
    require(not set(options) - {"binding"}, "unsupported A1 backend options")
    return LocalModels(read(options.get("binding", state_path())))


def select_roi(entry, detections, size):
    require(entry is None or isinstance(entry, dict), "ROI must be an object")
    if entry is None or entry.get("ego_lane") is not True or not entry.get("source"):
        return None, "missing_ego_lane_roi"
    box = entry["xyxy"]
    require(len(box) == 4 and all(type(v) is int for v in box), "ROI xyxy must use integer pixels")
    x, y, r, b = box
    require(0 <= x < r <= size[0] and 0 <= y < b <= size[1], "ROI outside original image")
    if entry.get("refine_with_detector"):
        import math

        matches = [
            d["xyxy"]
            for d in detections
            if d["label"] == "traffic light"
            and x <= d["xyxy"][0]
            and y <= d["xyxy"][1]
            and d["xyxy"][2] <= r
            and d["xyxy"][3] <= b
        ]
        if len(matches) != 1:
            return None, "missing_or_ambiguous_lamp_detection"
        a, c, e, f = matches[0]
        box = [math.floor(a), math.floor(c), math.ceil(e), math.ceil(f)]
    return box, None
