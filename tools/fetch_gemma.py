"""Fetch a pinned, data-only MLX snapshot after checking storage. No media is sent."""
import json
import shutil
import subprocess as sp
from camap.common import STATE, GIB, Refused
from camap.gemma import MANIFEST,MODEL_DIR,identity,verified,ready
from camap.storage import inventory


def main():
    root=MODEL_DIR
    root.mkdir(parents=True,mode=0o700,exist_ok=True)
    if root.is_symlink() or not root.resolve().is_relative_to(STATE):
        raise Refused("Kho model không hợp lệ")
    if ready():
        print("Đã có bản xác minh")
        return
    files=MANIFEST["files"]
    base="https://huggingface.co/"+MANIFEST["repo"]+"/resolve/"+MANIFEST["revision"]+"/"
    for name,spec in sorted(files.items(),key=lambda item:item[1]["bytes"]):
        if "/" in name or name.startswith(".") or not name.endswith((".md",".json",".jinja",".safetensors")):
            raise Refused("Tên tệp ngoài danh mục")
        dest=root/name
        if verified(dest,spec):
            continue
        part=root/(name+".part")
        if dest.exists() or part.is_symlink():
            raise Refused("Cần kiểm tra tệp cũ "+name)
        remaining=spec["bytes"]-(part.stat().st_size if part.exists() else 0)
        if (remaining<0 or shutil.disk_usage(root).free-remaining<240*GIB or
                inventory(STATE,models=True)["models"]["remaining"]<remaining):
            raise Refused("Không đủ dự phòng")
        if remaining:
            sp.run(["/usr/bin/curl","-fsSL","--proto","=https","--connect-timeout","15",
                    "--max-time","1200","--speed-limit","8192","--speed-time","60",
                    "-C","-","--max-filesize",str(max(16384,spec["bytes"])),"-o",part,base+name],check=True)
        if not verified(part,spec):
            raise Refused("Sai dấu tệp "+name)
        part.rename(dest)
        print(name,spec["bytes"],flush=True)
    info={k:MANIFEST[k] for k in ("repo","revision","license")}
    tmp=root/"verified.tmp"
    tmp.write_text(json.dumps(dict(info,identity=identity(root))))
    tmp.replace(root/"verified.json")
    print("Đã kiểm tra",root,ready())


if __name__=="__main__":
    main()
