"""Diagnostic-only process entry. Mark the first real inference, without touching model inputs."""
from pathlib import Path
import runpy
import sys

marker=Path(sys.argv[1])
mode=sys.argv[2]
target=sys.argv[3]
sys.argv=[target]
fn,prefix=("infer","vieneu") if mode=="voice" else ("generate","mlx_vlm")


def phase(frame,event,arg):
    if (event=="call" and frame.f_code.co_name==fn and
            frame.f_globals.get("__name__","").startswith(prefix)):
        sys.setprofile(None)
        marker.touch()


if mode=="voice":
    sys.path.insert(0,str(Path(target).parent))
else:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.setprofile(phase)
if mode=="voice":
    runpy.run_path(target,run_name="__main__")
else:
    runpy.run_module(target,run_name="__main__")
