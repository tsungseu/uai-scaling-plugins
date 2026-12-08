"""Build an indexed two-second Foxglove sample from a verified seven-camera run."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from zipfile import ZIP_STORED, ZipFile

from mcap.reader import make_reader
from mcap.writer import CompressionType, Writer

from scaling_me.preview import layout


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def sampling_windows(manifest):
    cameras = list(manifest["frames"])
    front = manifest["front"]
    require(len(cameras) == 7 and front in cameras, "expected seven cameras including the front view")
    anchors = [int(key) for key, percentages in manifest["checkpoints"].items() if 50 in percentages]
    require(len(anchors) == 1, "expected one midpoint checkpoint")
    center = anchors[0]
    pairs = manifest["pairs"]
    require(pairs, "missing LiDAR pairings")
    windows = []
    for step in range(-2, 3):
        target = center + step * 500_000_000
        pair = min(pairs, key=lambda row: (abs(row["scan_ns"] - target), row["scan_ns"]))
        scan = pair["scan_ns"]
        require(type(scan) is int and abs(scan - target) <= 50_000_000, "missing sampling instant")
        times = pair["cameras"]
        require(set(times) == set(cameras), "incomplete camera pairing")
        entries = {(scan, "/lidar/points"), (scan, "/lidar/boxes")}
        for camera, ns in times.items():
            require(type(ns) is int and abs(ns - scan) <= 8_000_000, "invalid camera pairing time")
            entries.update((ns, f"/camera/{camera}/{kind}") for kind in ("image", "annotations"))
        if step == 0:
            require(times[front] == center, "front frame does not match midpoint mask")
            entries.add((center, f"/camera/{front}/masks"))
        windows.append(entries)
    return windows


def fingerprint(schema, channel, message):
    return (schema.name, schema.encoding, schema.data, channel.message_encoding,
            sorted(channel.metadata.items()), message.publish_time, message.sequence,
            hashlib.sha256(message.data).digest())


def extract_messages(source, output, windows):
    schemas, channels, expected = {}, {}, {}
    with source.open("rb") as src, output.open("xb") as dst:
        reader = make_reader(src, validate_crcs=True)
        summary = reader.get_summary()
        require(summary is not None and summary.chunk_indexes, "input requires a chunk index")
        writer = Writer(dst, compression=CompressionType.LZ4, enable_crcs=True)
        writer.start()
        for entries in windows:
            times = [ns for ns, topic in entries]
            stream = reader.iter_messages(topics={topic for ns, topic in entries},
                                          start_time=min(times), end_time=max(times) + 1)
            found = set()
            for schema, channel, msg in stream:
                key = (msg.log_time, channel.topic)
                if key not in entries:
                    continue
                require(key not in expected, f"duplicate source message {key}")
                require(schema is not None, f"missing schema on {channel.topic}")
                if schema.id not in schemas:
                    schemas[schema.id] = writer.register_schema(schema.name, schema.encoding, schema.data)
                if channel.id not in channels:
                    channels[channel.id] = writer.register_channel(channel.topic, channel.message_encoding,
                                                                    schemas[schema.id], channel.metadata)
                writer.add_message(channels[channel.id], msg.log_time, msg.data, msg.publish_time, msg.sequence)
                found.add(key)
                expected[key] = fingerprint(schema, channel, msg)
            require(found == entries, f"missing source messages {sorted(entries - found)}")
        writer.finish()
    with output.open("rb") as stream:
        reader = make_reader(stream, validate_crcs=True)
        require(reader.get_summary().chunk_indexes, "sample requires a chunk index")
        for schema, channel, msg in reader.iter_messages():
            key = (msg.log_time, channel.topic)
            require(expected.pop(key, None) == fingerprint(schema, channel, msg), f"sample differs at {key}")
    require(not expected, "sample lost messages")


def build(result, destination):
    result, destination = result.resolve(strict=True), destination.absolute()
    require(not destination.exists(), f"output already exists: {destination}")
    require(not destination.resolve().is_relative_to(result), "choose an output outside the input result")
    receipt = json.loads((result / "verification.json").read_bytes())
    require(receipt["status"] == "Verified", "expected a verified result")
    files = [result / name for name in ("verification.json", "manifest.json", "preview.mcap", "layout.json")]
    def source_snapshot():
        stats = [path.stat() for path in files]
        return [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) for s in stats]
    initial = source_snapshot()
    for filename, key in (("manifest.json", "manifest_sha256"), ("layout.json", "layout_sha256"),
                          ("preview.mcap", "preview_sha256")):
        require(digest_file(result / filename) == receipt[key], f"source digest mismatch: {filename}")
    manifest = json.loads((result / "manifest.json").read_bytes())
    windows = sampling_windows(manifest)
    layout_bytes = (result / "layout.json").read_bytes()
    require(hashlib.sha256(layout_bytes).hexdigest() == receipt["layout_sha256"], "source layout changed")
    require(json.loads(layout_bytes) == layout(manifest["frames"], manifest["front"], True, True),
            "layout does not match the seven-camera LiDAR profile")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        sample = root / "preview.mcap"
        extract_messages(result / "preview.mcap", sample, windows)
        sums = f"{digest_file(sample)}  preview.mcap\n{receipt['layout_sha256']}  layout.json\n"
        archive = root / "demo.zip"
        with ZipFile(archive, "x", ZIP_STORED) as z:
            z.write(sample, "preview.mcap")
            z.writestr("layout.json", layout_bytes)
            z.writestr("SHA256SUMS.txt", sums)
        with ZipFile(archive) as z:
            require(z.testzip() is None, "ZIP integrity check failed")
        require(source_snapshot() == initial, "source changed during sample creation")
        try:
            os.link(archive, destination)
        except OSError:
            with archive.open("rb") as src, destination.open("xb") as dst:
                shutil.copyfileobj(src, dst, 4 * 1024 * 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_dir", type=Path)
    parser.add_argument("output_zip", type=Path)
    args = parser.parse_args()
    try:
        build(args.result_dir, args.output_zip)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"make_preview: {exc}\n")
    print(args.output_zip)


if __name__ == "__main__":
    main()
