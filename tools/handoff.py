"""Copy verified local review material, preserving approval and refusal boundaries."""
from pathlib import Path
import argparse
import json
import re
import subprocess as sp

from camap.board import Board
from camap.common import ROOT, STATE, Refused, read, sha
from camap.decisions import deliverable, output, payload, file_ref
from camap.inspect_media import probe
from camap.service import short


def clone(src,sign,dst):
    if sha(src)!=sign:
        raise Refused("Dấu nguồn không khớp")
    if dst.is_symlink() or dst.exists() and sha(dst)!=sign:
        raise Refused("Tên đã có nội dung khác")
    if not dst.exists():
        sp.run(["/bin/cp","-c","-n",src,dst],check=True)
    if sha(dst)!=sign:
        raise Refused("Không xác minh được bản xem")


def package(b,project,stem,folder,reference=False):
    if not re.fullmatch(r"[a-zA-Z0-9-]+",stem) or folder.is_symlink():
        raise Refused("Tên lưu không hợp lệ")
    if reference:
        r=read(b.root/"report.json")
        p=r["project"]
        if r.get("kind")!="assisted_reference" or r.get("production") is not False:
            raise Refused("Thiếu danh tính mẫu đối chiếu")
        sign=r["sha256"]
        t=b.one("SELECT * FROM task WHERE project=? AND op='preview' AND state='closed' AND "
                "json_extract(outcome,'$.artifact')=?",(p,sign))
        if not t or json.loads(b.project(p)["brief"]).get("mode")!="guided_reference":
            raise Refused("Thiếu bản đối chiếu")
        src=Path(file_ref(output(t),sign))
        if src.name!="reference.mp4":
            raise Refused("Không phải video tham chiếu")
        status="assisted_reference"
        issues=r["issues"]
    else:
        p=short(b,project)
        cfg=json.loads(b.project(p)["brief"])
        if cfg.get("study") or cfg.get("evaluation") or cfg["mode"]!="production":
            raise Refused("Không lấy phim từ kho chấm mù")
        valid=deliverable(b,p)
        if not valid:
            raise Refused("Chưa có bản giao hợp lệ")
        src=Path(valid)
        sign=sha(src)
        t=b.one("SELECT * FROM task WHERE project=? AND rev=? AND op='export' AND state='closed' AND "
                "json_extract(outcome,'$.artifact')=?",(p,b.project(p)["rev"],sign))
        status="verified_for_owner_review"
        issues=[]
    info=probe(src)
    if (info["video"]!="h264" or info["audio"]!="aac" or (info["width"],info["height"])!=(1080,1920)
            or info["fps"]!="30/1" or info["frames"]!=json.loads(b.project(p)["brief"])["frames"]
            or abs(info["audio_seconds"]-info["seconds"])>.05):
        raise Refused("Sai định dạng phim")
    data=output(t)
    package=next(f for f in data["files"] if Path(f["path"]).name=="edit.json")
    edit=read(file_ref(data,package["sha256"]))
    if edit["artifact"]!=sign or edit["timeline"]!=payload(t)["edl"]:
        raise Refused("Không đúng tệp dựng")
    director=b.task(payload(t)["director"])
    if director["state"]!="closed" or director["op"]!=("direct" if reference else "choose"):
        raise Refused("Không có căn cứ chọn")
    why=output(director)
    record=dict(kind=status,project=p,revision=t["rev"],branch=t["branch"],owner_approval_granted_by_copy=False,
                sha256=sign,media=info,source_count=len({c["source_hash"] for c in edit["timeline"]["cuts"]}),
                director={k:why[k] for k in ("model","reason","selected","weights_sha256")},
                issues=issues,timeline=edit["timeline"])
    folder.mkdir(exist_ok=True)
    clone(src,sign,folder/(stem+".mp4"))
    dest=folder/(stem+".json")
    if not dest.exists():
        with dest.open("x") as f:
            json.dump(record,f,ensure_ascii=False,indent=2)
            f.write("\n")
    if read(dest)!=record:
        raise Refused("Biên bản cũ đã thay đổi")
    print(status,info["seconds"],record["source_count"],sign,folder/(stem+".mp4"))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("project")
    cli.add_argument("stem")
    args=cli.parse_args()
    assisted=args.project=="reference"
    board=Board(STATE/"reference-cut" if assisted else STATE)
    try:
        package(board,args.project,args.stem,ROOT.parent/"Ban-dung-V4",assisted)
    finally:
        board.close()
