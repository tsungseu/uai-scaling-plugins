import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(str(message))


def _regular_file(path):
    p = Path(path)
    st = p.stat()
    require(stat.S_ISREG(st.st_mode), f"expected a regular file: {p}")
    return p


def read(path):
    return json.loads(_regular_file(path).read_bytes())


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as f:
            tmp_name = f.name
            json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise


def sha(path):
    h = hashlib.sha256()
    with _regular_file(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def state_path():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "scaling-me" / "local.json"
