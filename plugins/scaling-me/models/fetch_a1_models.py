"""Fetch or verify the pinned A1 models. Python 3.9+."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

# Entries are (HF repository, full commit, [(relative file, bytes, SHA-256), ...]).
MODELS = {
    "weather": (
        "dronefreak/bdd100k-weather-mobilenetv4_conv_small", "e32f64b5406ea9559478e2d341a8065624bf1e8b", [
            ("model.safetensors", 10134876, "f5881e82664543c838616294b0771e2d43e98971b32a5ca38866b7c92a34ef72"),
            ("config.json", 911, "90f1cc0e581cc91e1408929af596d27cafdcfe851e1779cecb1721dadfbd986c"),
            ("README.md", 9520, "ef5a216076521dbe32574f7bb9eddb9265096d64859b9e7cce56ad4dd8a25930"),
            ("metrics.json", 2027, "67176913e2868e49fd7ae97d3aa981bc1faf003e97fd7469927829dcf17a3345"),
        ],
    ),
    "det": (
        "PekingU/rtdetr_v2_r18vd", "5650961749fa93567c0d46fc7f43ea4f9e914107", [
            ("model.safetensors", 80904640, "d18309d0d7ea57048138885c4c6ecfcb1e24506fc6153b94ad484f8ab62c7115"),
            ("config.json", 5437, "ed051ec77cb41c5d9d5e3af21a979b1e890599dfd68434d7636ff82ded4c1527"),
            ("preprocessor_config.json", 444, "cd38cd59999e7a95d68e487fbe5132df3d4e5c32a0836add57e6126ba0c4eaf1"),
            ("README.md", 3542, "4a26a3a6de73500f181e4edbc75b3f3f19ca6dde0fdaceeeb78167f223973305"),
        ],
    ),
    "lamp": (
        "AutowareFoundation/traffic_light_classifier", "527c4905afd8f1bfcc03253529a105f7fa5a6d36", [
            ("traffic_light_classifier_mobilenetv2_batch_1.onnx", 8926508, "455b71b3b20d3a96aa0e49f32714ba50421f668a2f9b9907c30b1346ac8a3703"),
            ("lamp_labels.txt", 118, "1a5a49eeec5593963eab8d70f48b8a01bfb07e753e9688eb1510ad26e803579d"),
            ("README.md", 9236, "e41763226dfce2d03c33f1efa28657e10ad8278d778fc6b71edf1d7a3c3dece1"),
        ],
    ),
    "lanes": (
        "AutowareFoundation/ego_lanes", "6208ede64d6928210effbe309f6d706e6ddd5f61", [
            ("models/egolanes_fp32.onnx", 207681464, "f49dd37279594d683639e1fa74fd66596a503e04aaa65c8370741861f7cde28e"),
            ("README.md", 4855, "ac1ca440b650c6edf522ee8ad1ed9acd214155f1a3c828352f2585149fdd05ec"),
        ],
    ),
    "scenario": (
        "dronefreak/bdd100k-scenario-mobilenetv4_conv_small", "2617917ac3777a0063e8cd4e425066dfee15cb4d", [
            ("model.safetensors", 10134876, "8ae864766955786d512a5b3345cd1cfb9ee42c2290df3bef88d47b70ec57df3b"),
            ("config.json", 928, "cacdd1576b15f466f8933e80874d88e7643ffb15664a6985b5ca6c80c3e747db"),
            ("README.md", 9411, "bc08bca60b0dd9bcbdc8940835125b5ee655843d489fee1ff8003a7ce35d3873"),
            ("metrics.json", 1978, "43a3de8e380da62dd7463a80bce83da73bbf8c9ffd886d33b1e7d8363027ba59"),
        ],
    ),
    "domain": (
        "AutowareFoundation/domain_seg", "15c00afaeb620c7b946027470a5dee599c07abd2", [
            ("models/domainseg_fp32.onnx", 193499297, "21898a96e8a217016003595e6f9c5ecf3f61451ad7433268fcdd723e464ebc91"),
            ("README.md", 5209, "220f839c9f67c961d20a98457f1bdd1f5dbe7f7a06f6b872334569283b9fd127"),
        ],
    ),
}
PROFILES = {
    "core": ("weather", "det", "lamp", "lanes"),
    "full": ("weather", "det", "lamp", "lanes", "scenario", "domain"),
    "vehicle-lanes": ("weather", "det", "lamp"),
    "vehicle-perception": ("weather",),
}


def valid(path, size, expected_hash):
    if not path.is_file() or path.stat().st_size != size:
        return False
    actual = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            actual.update(block)
    return actual.hexdigest() == expected_hash


def fetch_file(target, repo, revision, name, size, expected_hash, cache):
    from huggingface_hub import hf_hub_download

    target.parent.mkdir(parents=True, exist_ok=True)
    for refresh_cache in (False, True):
        cached = hf_hub_download(repo_id=repo, revision=revision, filename=name,
                                 cache_dir=cache, force_download=refresh_cache)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name + ".",
                                         suffix=".part", delete=False) as dest:
            partial = Path(dest.name)
        try:
            with Path(cached).open("rb") as src, partial.open("wb") as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
                dest.flush()
                os.fsync(dest.fileno())
            if valid(partial, size, expected_hash):
                os.replace(partial, target)
                return
        finally:
            partial.unlink(missing_ok=True)
    raise ValueError(f"File failed its pinned SHA-256 or size check: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "verify"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1] / "prepared" / "source")
    parser.add_argument("--cache", type=Path, help="optional Hugging Face cache on the preparation machine")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--profile", choices=PROFILES, default="full")
    selection.add_argument("--models", nargs="+", choices=MODELS)
    args = parser.parse_args()

    failed = []
    count = 0
    root = args.root.resolve()
    for key in dict.fromkeys(args.models or PROFILES[args.profile]):
        repo, revision, files = MODELS[key]
        for name, size, checksum in files:
            target = (root / key / name).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"File would be outside the model directory: {name}")
            if not valid(target, size, checksum):
                if args.action == "verify":
                    failed.append(str(target))
                    continue
                fetch_file(target, repo, revision, name, size, checksum, args.cache)
            count += 1
    if failed:
        for name in failed:
            print("Missing or invalid:", name, file=sys.stderr)
        return 1
    print(f"Verified {count} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
