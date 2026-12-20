"""Run the complete logic suite with synthetic fixtures in a temporary checkout.

No real client media, inference, model downloads or production queue are used.
The short solid-color FFmpeg inputs test probing and timing only.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import os
import shutil
import subprocess
import sys
from PIL import Image

SOURCE = Path(__file__).resolve().parents[1]


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build(home):
    root = home / "Ca-Map-V4"
    # Only take versioned source directories. Exclude user footage and workspace state.
    for name in ("camap", "tests", "tools", "examples"):
        shutil.copytree(SOURCE / name, root / name,
                        ignore=shutil.ignore_patterns("__pycache__", "media", "*.pyc", "*.mp4", "*.mov"))
    model = home / "runtime"
    for src, dest in (("scripts/vi_voice_worker.py", "scripts/vi_voice_worker.py"),
                      ("metadata/voice.json", "models/vietnamese/model-manifest.json")):
        out = model / dest
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / "setup" / src, out)
    # The Gemma isolation test inspects a job command without starting it.
    python = model / ".vlm/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    baseline = root / "baseline"
    media = baseline / "work/v31/projects/fixture"
    media.mkdir(parents=True)
    assets = []
    for key, color, frames in (("a", "navy", 820), ("b", "teal", 751)):
        clip = media / (key + ".mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
                        "-i", f"color=c={color}:s=90x160:r=25", "-frames:v", str(frames),
                        "-an", "-threads", "1", "-c:v", "mpeg4", str(clip)], check=True)
        assets.append(dict(key=clip.name, digest=sha(clip)))
    # Bind only the disposable test copy to the two generated video hashes.
    # Production acceptance still rejects changes to either source.
    ref = root / "tools/reference_cut.py"
    text = ref.read_text()
    import re
    for key, asset in (("DEMO", assets[0]), ("GOLD", assets[1])):
        text, count = re.subn(rf'^{key}="[a-f0-9]{{64}}"$', f'{key}="{asset["digest"]}"',
                              text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"Unexpected storyboard constant {key}")
    ref.write_text(text)
    ab = home / "TeaShell-AB-20261219"
    save(ab / "proof/job.json", dict(id="fixture", assets=assets, adSettings=dict(
        hook="Hình mẫu thay đổi ra sao?", facts=["", "", "Nhìn vào giữa khung"],
        product="Serum Mẫu", cta="Chọn màu bạn thích", voice="Adam")))
    # Preserve the durations and source boundaries exercised by the timeline suite.
    catalog = [("K17","a",.2,2), ("K05","a",3.4,1), ("K13","a",5,1.5), ("K09","a",8.9,2.5),
               ("K16","a",12.2,1.5), ("K10","a",13.8,2.5), ("K04","a",16.4,3),
               ("K19","a",20.7,3), ("K07","a",24.5,3), ("K15","a",28.1,2),
               ("K03","a",31,1.5), ("K14","b",1.68,2.5), ("K11","b",13.16,1),
               ("K12","b",24.52,2.5), ("K20","b",28,2)]
    save(ab / "input/catalog.json", [[*row, "Test " + row[0]] for row in catalog])
    (ab / "blind").mkdir()
    (ab / "blind/T6B.txt").write_text("K10 K19 K07 K15 K09 K14 K17 K12\n")
    legacy = baseline / "research/Ca-Map-Agent-V4/kiem-tra/ban-xuat"
    legacy.mkdir(parents=True)
    rows = []
    for code, color in (("A", "navy"), ("B", "teal"), ("X", "black")):
        frame = legacy / (code + ".jpg")
        Image.new("RGB", (32, 32), color).save(frame)
        rows.append(dict(raw=code, key=code, sha256=sha(frame)))
    # Negative control for stale hashes.
    rows.append(dict(raw="A", key="B", sha256="changed"))
    result = legacy / "vlm4.json"
    save(result, dict(model="mlx-community/Qwen3.5-4B-4bit", revision="fixture",
                      prompt="synthetic test only", rows=rows))
    (baseline / "CHECKPOINT.sha256").write_text(f"{sha(result)}  {result.relative_to(baseline)}\n")
    return root, model


def main():
    for exe in ("ffmpeg", "ffprobe"):
        if not shutil.which(exe):
            raise SystemExit(f"Thiếu {exe}. Xem CAI-DAT.md.")
    with TemporaryDirectory(prefix="ca-map-check-") as tmp:
        home = Path(tmp).resolve()
        root, model = build(home)
        env = dict(os.environ, HOME=str(home), CAMAP_RUNTIME=str(model),
                   CAMAP_STATE=str(root / "var"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        env.pop("PYTHONPATH", None)
        return subprocess.call([sys.executable, "-Bs", "-m", "unittest", "discover", "-s", "tests",
                                *sys.argv[1:]], cwd=root, env=env)


if __name__ == "__main__":
    sys.exit(main())
