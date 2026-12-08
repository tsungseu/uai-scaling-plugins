"""Release-specific path, timestamp, and publication regressions."""
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from mcap.writer import Writer
from scaling_me.preview import layout


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("make_preview", ROOT / "foxglove/make_preview.py")
preview = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preview)


class ReleaseContracts(unittest.TestCase):
    def test_preparation_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "scaling-me"
            shutil.copytree(ROOT / "models", root / "models")
            for script, default, profile in (
                ("fetch_a1_models.py", "source", "full"),
                ("lidar/scripts/fetch_hf_models.py", "lidar-source", "all"),
            ):
                for args, expected in (([], root / "prepared" / default),
                                       (["--root", tmp], Path(tmp))):
                    p = subprocess.run([sys.executable, "-B", str(root / "models" / script),
                                        "verify", "--profile", profile, *args], cwd=tmp,
                                       capture_output=True, text=True)
                    self.assertEqual(p.returncode, 1)
                    self.assertIn(str(expected) + os.sep, p.stderr)
            self.assertFalse((root / "prepared").exists())

    def test_sample_publication(self):
        # Deliberately use integer times above the JSON/JavaScript float precision limit.
        center = 1790065581034284000
        cameras = [f"cam{n}" for n in range(7)]
        times = [center + step * 500_000_000 for step in range(-2, 3)]
        manifest = dict(front=cameras[0], frames=dict.fromkeys(cameras, []),
                        checkpoints={str(center): [50]}, pairs=[
                            dict(scan_ns=t, cameras={c: t+i for i,c in enumerate(cameras)}) for t in times])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            root.mkdir()
            (root / "manifest.json").write_text(json.dumps(manifest))
            (root / "layout.json").write_text(json.dumps(layout(cameras, cameras[0], True, True)))
            entries = sorted(set.union(*preview.sampling_windows(manifest)))
            for mode in ("missing", "duplicate", "ok"):
                records = entries[:-1] if mode == "missing" else entries.copy()
                if mode == "duplicate":
                    records.insert(0, entries[0])
                with (root / "preview.mcap").open("wb") as stream:
                    writer = Writer(stream)
                    writer.start()
                    schema = writer.register_schema("record", "jsonschema", b"{}")
                    channels = {k: writer.register_channel(k, "json", schema) for _,k in entries}
                    for i,(ns,topic) in enumerate(records):
                        writer.add_message(channels[topic], ns, b"{}", ns, i)
                    writer.finish()
                receipt = dict(status="Verified")
                for f, key in (("manifest.json", "manifest"), ("layout.json", "layout"), ("preview.mcap", "preview")):
                    receipt[key + "_sha256"] = sha256((root/f).read_bytes()).hexdigest()
                (root / "verification.json").write_text(json.dumps(receipt))
                out = Path(tmp) / (mode + ".zip")
                if mode == "ok":
                    preview.build(root, out)
                    with ZipFile(out) as z:
                        self.assertEqual(set(z.namelist()), {"preview.mcap", "layout.json", "SHA256SUMS.txt"})
                    with self.assertRaisesRegex(ValueError, "already exists"):
                        preview.build(root, out)
                else:
                    with self.assertRaisesRegex(ValueError, mode):
                        preview.build(root, out)
                    self.assertFalse(out.exists())
            (root / "layout.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                preview.build(root, Path(tmp) / "tampered.zip")
