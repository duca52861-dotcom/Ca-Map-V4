"""Optional shadow observer. The pinned model is never a production dependency."""
import hashlib
from .common import ROOT,STATE,Refused,Wait,read,sha

MANIFEST=read(ROOT/"camap/gemma.json")
MODEL_DIR=STATE/"models"/("gemma-"+MANIFEST["revision"][:12])


def verified(path,spec):
    if path.is_symlink() or not path.is_file() or path.stat().st_size!=spec["bytes"]:
        return False
    if "sha256" in spec:
        return sha(path)==spec["sha256"]
    return hashlib.sha1(b"blob "+str(spec["bytes"]).encode()+b"\0"+path.read_bytes()).hexdigest()==spec["git_blob"]


def identity(root):
    return {k:[s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
            for k in MANIFEST["files"] for s in [(root/k).stat()]}


def ready(root=MODEL_DIR):
    marker=root/"verified.json"
    if not marker.is_file():
        return False
    try:
        info=read(marker)
        return (info["revision"]==MANIFEST["revision"] and info["repo"]==MANIFEST["repo"]
                and all(not (root/k).is_symlink() for k in MANIFEST["files"])
                and info["identity"]==identity(root))
    except (OSError,KeyError,TypeError,ValueError):
        return False


def shadow_job(t,brief,q):
    import json
    from .governor import Load
    from .worker import Job
    from .common import RUNTIME,dumps
    if (brief.get("mode")!="shadow_gemma" or t["op"]!="observe" or t["role"]!="Critic"
            or set(q)!={"images","prompt"} or len(q["images"])!=1):
        raise Refused("Chỉ cho phép Gemma quan sát một dải hình trong kho thử")
    if not ready():
        raise Wait("Chưa xác minh được Gemma ở kho thử", "wait_model")
    python=RUNTIME/".vlm/bin/python"
    if not python.is_file():
        raise Wait("Chưa có MLX", "wait_model")
    def decode(raw):
        data=json.loads(raw)
        seen=data["seen"]
        if set(seen)!={q["images"][0]["sha256"]} or any(
                x["model"]!=MANIFEST["repo"] or x["revision"]!=MANIFEST["revision"] for x in seen.values()):
            raise Refused("Nhận xét không thuộc model được kiểm")
        return data
    return Job([python,"-B","-m","camap.vision","--gemma"],Load(5.7,"edit"),
               cwd=ROOT,stdin=dumps(q).encode()),decode
