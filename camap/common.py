from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path(os.environ.get("CAMAP_RUNTIME", Path.home() / "Library/Application Support/SubVox/Runtime"))
STATE = Path(os.environ.get("CAMAP_STATE", ROOT / "var")).resolve()
BASELINE = ROOT / "baseline"
HEBRUS = Path(os.environ.get("CAMAP_HEBRUS", ROOT.parent / "Bench-Hebrus-20261218/hebrus/hebrus"))
WEIGHTS = Path(os.environ.get("CAMAP_35B", Path.home() / "Library/Application Support/SubVox-Bench/HebrusModels.noindex/Qwen3.6-35B-A3B-Hebrus-ExpertMajor-v2-MLX-Affine4-G64.gguf"))
FFMPEG = shutil.which("ffmpeg", path="/opt/homebrew/opt/ffmpeg-full/bin") or shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
GIB = 1 << 30
MIB = 1 << 20


def dumps(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(obj):
    return hashlib.sha256(dumps(obj).encode()).hexdigest()


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Refused(Exception):
    """A decision or operation with missing or conflicting evidence."""


class Wait(Exception):
    """A resumable interruption that never consumes an edit attempt."""
    def __init__(self, reason, state="wait_ram", *, retry=0):
        super().__init__(reason)
        self.state = state
        self.retry = retry
