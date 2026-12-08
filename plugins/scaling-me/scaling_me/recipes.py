import base64
import zlib
import numpy as np
from PIL import Image


SHAPES = {
    "weather": {"logits": (1, 7)},
    "scenario": {"logits": (1, 7)},
    "det": {"logits": (1, 300, 80), "pred_boxes": (1, 300, 4)},
    "lamp": {"output": (1, 11)},
    "lanes": {"output": (1, 3, 80, 160)},
    "domain": {"output": (1, 1, 320, 640)},
}


def resized(image, key):
    method = getattr(Image, "Resampling", Image)
    if key in ("lanes", "domain"):
        return np.asarray(image.resize((640, 320), method.BICUBIC))
    size = 640 if key == "det" else 224
    return np.asarray(image.resize((size, size), method.BILINEAR))


def tensor(pixels, key):
    arr = np.asarray(pixels, dtype=np.float32)
    if key == "lamp":
        arr = (arr - np.float32([123.675, 116.28, 103.53])) / np.float32([58.395, 57.12, 57.375])
    else:
        arr *= np.float32(1 / 255)
        if key != "det":
            arr = (arr - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
    return np.ascontiguousarray(arr.transpose(2, 0, 1)[None])


def decode(key, raw, labels, wh, publish_outputs=False):
    if {n: v.shape for n, v in raw.items()} != SHAPES[key] or not all(
        np.isfinite(v).all() for v in raw.values()
    ):
        raise ValueError(f"{key} invalid output")
    if key == "det":
        logits = raw["logits"][0]
        scores = 1 / (1 + np.exp(-np.clip(logits.ravel(), -80, 80)))
        detections = []
        w, h = wh
        for i in np.argsort(-scores, kind="stable")[:300]:
            if scores[i] <= 0.5:
                break
            q, cls = divmod(int(i), logits.shape[1])
            # RT-DETR returns normalized centers relative to the top-left image edge.
            u, v, bw, bh = map(float, raw["pred_boxes"][0, q])
            x1, x2 = np.clip([(u - bw / 2) * w, (u + bw / 2) * w], 0, w)
            y1, y2 = np.clip([(v - bh / 2) * h, (v + bh / 2) * h], 0, h)
            if x1 >= x2 or y1 >= y2:
                continue
            detections.append(
                dict(
                    label=labels[str(cls)],
                    score=float(scores[i]),
                    xyxy=[x1, y1, x2, y2],
                )
            )
        return dict(detections=detections)
    if key in ("lanes", "domain"):
        masks = raw["output"][0] > 0
        result = dict(foreground=masks.sum((1, 2)).tolist())
        if publish_outputs:
            bits = np.packbits(masks, bitorder="big").tobytes()
            result["mask"] = dict(shape=list(masks.shape), encoding="packbits-big+zlib+base64",
                                  data=base64.b64encode(zlib.compress(bits, 1)).decode("ascii"))
        if key == "lanes":
            # Retain image-space evidence for each row, independently for left and right.
            result["boundaries"] = [
                [float(np.median(np.flatnonzero(row))) if row.any() else None for row in mask]
                for mask in masks[:2]
            ]
        return result
    score = next(iter(raw.values()))[0].astype(np.float64)
    if key != "lamp":
        score = np.exp(score - score.max())
        score /= score.sum()
    i = int(score.argmax())
    result = dict(label=labels[i], score=float(score[i]))
    if publish_outputs:
        result["scores"] = dict(zip(labels, score.tolist()))
    return result


def validate_model_sources(specs):
    from pathlib import Path
    import json

    approved = json.loads(Path(__file__).with_name("a1_model_sources.json").read_bytes())
    if len(specs) != len(approved) or {s["name"] for s in specs} != set(approved):
        raise ValueError("six approved A1 models required")
    for spec in specs:
        if any(spec["parameters"].get(k) != v for k, v in approved[spec["name"]].items()):
            raise ValueError("unapproved A1 model inputs: " + spec["name"])
        suffix = {"tensorrt": ".engine", "onnx": ".onnx"}.get(spec["backend"])
        if suffix != Path(spec["path"]).suffix or (spec["backend"] == "onnx"
                and spec["sha256"] != spec["parameters"]["source_onnx_sha256"]):
            raise ValueError("model artifact differs from its approved backend or graph")
    if len({s["backend"] for s in specs}) != 1:
        raise ValueError("use a single approved backend per deployment")
