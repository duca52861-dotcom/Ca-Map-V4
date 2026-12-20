#!/usr/bin/env python3
"""Download only requested model files, pinned to upstream revisions and SHA-256."""
from pathlib import Path
from urllib.parse import quote
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RUNTIME = Path.home() / "Library/Application Support/SubVox/Runtime"
DIRECTOR = Path.home() / "Library/Application Support/SubVox-Bench/HebrusModels.noindex"
FILES = json.loads((HERE / "sources.json").read_text())
GROUPS = sorted({r["group"] for r in FILES})


def matches(path, row):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != row["bytes"]:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == row["sha256"]


def fetch(row, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.exists():
        raise SystemExit(f"Khác SHA-256 hoặc là liên kết. Đã giữ nguyên {target}")
    partial = target.with_name(target.name + ".part")
    if partial.is_symlink() or (partial.exists() and not partial.is_file()):
        raise SystemExit(f"Cần tệp tạm thông thường tại {partial}")
    if partial.exists() and partial.stat().st_size >= row["bytes"] and not matches(partial, row):
        raise SystemExit(f"Tệp tạm sai. Kiểm tra rồi di chuyển {partial} trước khi tải lại.")
    if not matches(partial, row):
        needed = row["bytes"] - (partial.stat().st_size if partial.exists() else 0)
        if shutil.disk_usage(target.parent).free < needed + 512 * 1024 ** 2:
            raise SystemExit("Thiếu dung lượng trống.")
        url = "https://huggingface.co/{}/resolve/{}/{}".format(
            row["repo"], row["revision"], quote(row["remote"], safe="/"))
        subprocess.run(["/usr/bin/curl", "-q", "-fL", "--proto", "=https", "--proto-redir", "=https",
                        "--retry", "3", "--connect-timeout", "25", "--continue-at", "-",
                        "--max-filesize", str(row["bytes"]), "-o", str(partial), url], check=True)
    if not matches(partial, row):
        raise SystemExit(f"SHA-256 không khớp. Kiểm tra {partial} rồi thử lại.")
    os.link(partial, target)
    partial.unlink()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["list", "check", "fetch"])
    p.add_argument("groups", nargs="*", metavar="GROUP")
    p.add_argument("--runtime", type=Path, default=RUNTIME)
    p.add_argument("--director-dir", type=Path, default=DIRECTOR)
    args = p.parse_args()
    if not args.groups and args.action != "list":
        p.error("Chọn nhóm cần kiểm tra hoặc tải. Dùng list để xem danh sách.")
    if set(args.groups) - set(GROUPS):
        p.error("Nhóm hợp lệ gồm " + ", ".join(GROUPS))
    errors = []
    for group in dict.fromkeys(args.groups or GROUPS):
        rows = [r for r in FILES if r["group"] == group]
        print(f"{group:10} {len(rows):2} files   {sum(r['bytes'] for r in rows)/1e9:6.2f} GB", flush=True)
        if args.action == "list":
            continue
        root = (args.director_dir if group == "director" else args.runtime).expanduser().resolve()
        for row in rows:
            target = root / row["path"]
            if (not target.resolve().is_relative_to(root) or ".." in Path(row["path"]).parts
                    or not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", row["repo"])
                    or not re.fullmatch("[0-9a-f]{40}", row["revision"])):
                raise SystemExit("Tên tệp hoặc nguồn tải không hợp lệ.")
            print(" ", target.name, flush=True)
            if not matches(target, row):
                if args.action == "check":
                    errors.append(str(target))
                else:
                    fetch(row, target)
        if group in ("voice", "vlm4", "vlm2", "siglip"):
            dst = (root / "models/vietnamese/model-manifest.json" if group == "voice"
                   else root / "models" / group / "verified.json")
            content = (HERE / "metadata" / (group + ".json")).read_bytes()
            if dst.is_symlink() or not dst.resolve().is_relative_to(root):
                raise SystemExit("Đường dẫn kiểm tra không an toàn.")
            if args.action == "fetch" and not dst.exists():
                with dst.open("xb") as file:
                    file.write(content)
            if not dst.is_file() or dst.read_bytes() != content:
                errors.append(str(dst))
    if errors:
        raise SystemExit("Thiếu hoặc không khớp phiên bản\n" + "\n".join(errors))
    if args.action != "list":
        print("Đã xác minh toàn bộ tệp được chọn.")


if __name__ == "__main__":
    os.umask(0o077)
    main()
