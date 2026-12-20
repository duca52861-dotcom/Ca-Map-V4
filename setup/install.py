#!/usr/bin/env python3
"""Prepare a fresh per-user Apple Silicon runtime. No model or media downloads."""
from pathlib import Path
import argparse
import os
import platform
import shutil
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
DEFAULT = Path.home() / "Library/Application Support/SubVox/Runtime"
LAYOUT = {
    "base": (".venv", "import cv2, numpy, flask, PIL, onnxruntime, sentencepiece"),
    "context": (".context", "from tokenizers import Tokenizer"),
    "voice": ("models/vietnamese/runtime", "import soundfile, numpy; from vieneu import Vieneu; from vieneu._v3_turbo_engine import onnx_runtime_lite"),
    "vlm": (".vlm", "from mlx_lm import load; from mlx_vlm import generate, apply_chat_template; import mlx.core"),
}


def run(*args):
    sp.run(args, check=True, env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                                  "HF_HUB_DISABLE_TELEMETRY": "1", "PYTHONNOUSERSITE": "1"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["base", "full", "check"])
    parser.add_argument("--runtime", type=Path, default=DEFAULT)
    opts = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Cần Mac Apple Silicon và Python 3.12 chạy ở chế độ arm64.")
    root = opts.runtime.expanduser().resolve()
    marker = root / ".ca-studio-setup-v1"
    if opts.mode != "check":
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()) and (marker.is_symlink() or not marker.is_file()):
            raise SystemExit(f"Giữ nguyên môi trường đã có tại {root}. Dùng check hoặc --runtime với thư mục mới.")
        if not marker.exists():
            marker.write_text("Ca Studio • Python 3.12 • Apple Silicon\n")
    for group, (rel, probe) in LAYOUT.items():
        if opts.mode == "base" and group != "base":
            continue
        env = root / rel
        python = env / "bin/python"
        print(f"[{group}] {env}", flush=True)
        if opts.mode != "check":
            if not env.resolve().is_relative_to(root) or env.is_symlink():
                raise SystemExit("Không ghi vào đường dẫn liên kết.")
            if not python.exists():
                run(sys.executable, "-m", "venv", str(env))
            flags = ["--no-deps"] if group in ("vlm", "voice") else []
            run(str(python), "-s", "-m", "pip", "install", "--only-binary=:all:", "--no-cache-dir",
                "--disable-pip-version-check", *flags, "-r", str(HERE / "env" / f"{group}.txt"))
        if not python.is_file():
            raise SystemExit(f"Thiếu {python}")
        run(str(python), "-Bs", "-c", probe)
    if opts.mode == "base":
        return
    for src in (HERE / "scripts").glob("*.py"):
        dest = root / "scripts" / src.name
        if dest.is_symlink() or not dest.resolve().is_relative_to(root):
            raise SystemExit(f"Đường dẫn không an toàn {dest}")
        if opts.mode == "full" and not dest.exists():
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, dest)
        if not dest.is_file() or dest.read_bytes() != src.read_bytes():
            raise SystemExit(f"Thiếu hoặc khác phiên bản {dest}")
    vision = root / "bin/vision"
    if opts.mode == "full" and not vision.exists():
        if vision.is_symlink() or not vision.resolve().is_relative_to(root):
            raise SystemExit("Đường dẫn Vision không an toàn.")
        vision.parent.mkdir(exist_ok=True)
        run("swiftc", "-O", "-swift-version", "5", str(HERE / "native/vision.swift"), "-o", str(vision))
    if not os.access(vision, os.X_OK):
        raise SystemExit(f"Thiếu công cụ {vision}")
    missing = [t for t in ("ffmpeg", "ffprobe", "whisper-cli", "sandbox-exec") if not shutil.which(t)]
    if missing:
        raise SystemExit("Thiếu công cụ " + ", ".join(missing))
    print("Đã kiểm tra môi trường. Dùng setup/models.py để kiểm tra riêng các trọng số.")


if __name__ == "__main__":
    os.umask(0o077)
    main()
