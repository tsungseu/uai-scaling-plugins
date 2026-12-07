"""Fetch or verify the locked public 3D detection weights."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import NamedTemporaryFile

PACKAGE = Path(__file__).resolve().parents[1]

def valid(path, entry):
    if not path.is_file() or path.stat().st_size != entry["bytes"]:
        return False
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == entry["sha256"]

def local_path(root, name):
    destination = (root / name).resolve()
    if root not in destination.parents:
        raise ValueError(f"File would be outside the model directory: {name}")
    return destination

def retrieve(model, entry, target, cache):
    from huggingface_hub import hf_hub_download
    params = dict(
        repo_id=model["repo"], revision=model["revision"],
        filename=entry["repo_path"], cache_dir=cache, token=False,
    )
    snapshot = Path(hf_hub_download(**params))
    if not valid(snapshot, entry):
        snapshot = Path(hf_hub_download(**params, force_download=True))
    if not valid(snapshot, entry):
        raise ValueError(f"Hub file does not match the lock: {entry['repo_path']}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        copyfile(snapshot, temporary)
        if not valid(temporary,entry):
            raise ValueError(f"Staged copy did not match the lock: {entry['local_path']}")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)

def main():
    config = json.loads((PACKAGE/"hf_models.lock.json").read_text("utf-8"))
    models, profiles = config["models"], config["profiles"]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("fetch","verify"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--profile", choices=profiles)
    group.add_argument("--models", nargs="+", choices=models)
    parser.add_argument("--root", type=Path, default=PACKAGE.parents[1] / "prepared" / "lidar-source", help="Installation root containing models/")
    args = parser.parse_args()
    root = args.root.resolve()
    selected = dict.fromkeys(args.models or profiles[args.profile or "all"])
    errors = []
    count = 0
    for key in selected:
        model = models[key]
        for entry in model["files"]:
            path = local_path(root, entry["local_path"])
            try:
                if valid(path,entry):
                    count += 1
                elif args.operation == "fetch":
                    retrieve(model, entry, path, root/".hf-cache")
                    count += 1
                else:
                    errors.append(f"Missing or checksum mismatch: {path}")
            except Exception as error:
                errors.append(f"{entry['local_path']}: {error}")
    for error in errors:
        print(error,file=sys.stderr)
    print(f"Verified {count} files for {len(selected)} model variants.")
    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
