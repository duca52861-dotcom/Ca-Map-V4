"""Pair two stored observations with the actual interval used for review."""
import json
from pathlib import Path

from .common import Refused, digest, MIB
from .decisions import file_ref, output, payload, valid_task, window


def alignment(cfg,cut):
    """A stable source-time request shared by every draft using the same spoken interval."""
    source=cut["source_hash"]
    a,z=window(cut)
    start=cut["in_ms"]+round((a-cut["at"]/30)*1000)
    end=cut["in_ms"]+round((z-cut["at"]/30)*1000)
    shot=cfg["shots"][cut["shot"]]
    if (shot["asset"]!=source or not shot["start_ms"]<=start<end<=shot["end_ms"]):
        raise Refused("Khoảng đối chiếu vượt cảnh")
    w=dict(id=digest([source,start,end,"aligned"])[:16],asset=source,start_ms=start,end_ms=end)
    return dict(paths={source:cfg["assets"][source]["path"]},windows=[w],purpose="compare")


def request(b,p,rev,render,details):
    """This optional diagnostic can never supply a semantic decision or change a vote."""
    q=payload(render)
    cfg=q.get("brief",{})
    if (cfg.get("mode")!="production" or cfg.get("study") or cfg.get("evaluation") or
            b.project(p)["aux"]+MIB>=768*MIB):
        return
    frames={x["frame"] for x in details["findings"] if x.get("code") in ("word_action","uncertain_action")}
    for cut in q["edl"]["cuts"]:
        if cut["at"] in frames and "observer" in cfg["shots"][cut["shot"]]:
            b.enqueue(p,rev,"inspect",alignment(cfg,cut))


def pair(b, project, key, index):
    rev=b.project(project)["rev"]
    task=b.task(key)
    if not task or task["op"] not in ("preview","export"):
        raise Refused("Chỉ đối chiếu video đã dựng")
    render=valid_task(b,project,rev,key,task["op"])
    q=payload(render)
    cfg=q.get("brief",{})
    edl=q["edl"]
    if cfg.get("mode")!="production" or cfg.get("study") or cfg.get("evaluation"):
        raise Refused("Chỉ đối chiếu video của dự án sản xuất")
    if not 0<=index<len(edl["cuts"]):
        raise Refused("Không tìm thấy cảnh")
    data=output(render)
    receipt=b.one("SELECT details FROM decision WHERE task=? AND project=? AND rev=? AND artifact=?",
                  (key,project,rev,data["artifact"]))
    if not receipt:
        raise Refused("Chưa có phiếu kiểm cho bản này")
    detail=json.loads(receipt["details"])
    if detail["edl"]!=digest(edl) or data["edl_hash"]!=detail["edl"]:
        raise Refused("Timeline đã thay đổi")
    file_ref(data,data["artifact"])
    cut=edl["cuts"][index]
    shot=cfg["shots"][cut["shot"]]
    observer=valid_task(b,project,rev,shot["observer"],"inspect")
    basis=shot["basis"]
    if (shot["asset"]!=cut["source_hash"] or
            output(observer)["seen"][basis]["code"]!=shot["action"]):
        raise Refused("Sai liên kết quan sát của Editor")
    original=None
    for parent in b.db.execute("SELECT parent FROM dependency WHERE task=?",(observer["id"],)):
        task=b.task(parent[0])
        if task["op"]!="inspect":
            continue
        sample=output(valid_task(b,project,rev,task["id"],"inspect"))
        for item in sample["samples"]:
            w=item["window"]
            if (item["image"]==basis and w["id"]==cut["shot"] and
                    all(w[k]==shot[k] for k in ("asset","start_ms","end_ms"))):
                original=file_ref(sample,basis)
    if not original:
        raise Refused("Thiếu dải hình gốc đúng dấu kiểm")
    measure=next((k for k in detail["receipts"] if b.task(k)["op"]=="measure"),None)
    md=output(valid_task(b,project,rev,measure,"measure"))
    if md["artifact"]!=data["artifact"] or len(md["strips"])!=len(edl["cuts"]):
        raise Refused("Phiếu giải mã không khớp")
    strip=md["strips"][index]
    a,z=window(cut)
    if (strip["start"],strip["end"])!=(a,z):
        raise Refused("Mốc giải mã không khớp")
    actual=strip.get("picture",strip["sha256"])
    rendered=file_ref(md,actual)
    start=cut["in_ms"]/1000+a-cut["at"]/30
    end=start+z-a
    if start<shot["start_ms"]/1000-.001 or end>shot["end_ms"]/1000+.001:
        raise Refused("Mốc kiểm vượt phạm vi cảnh")
    query=alignment(cfg,cut)
    side=b.task(digest([project,rev,"main","inspect",query,[]]))
    files=(original,rendered)
    if side and side["state"]=="closed" and payload(side)==query:
        extra=output(side)
        if len(extra["samples"])!=1 or extra["samples"][0]["window"]!=query["windows"][0]:
            raise Refused("Sai dải hình so sánh")
        files+=(file_ref(extra,extra["samples"][0]["image"]),)
    for path in files:
        if Path(path).suffix.lower()!=".jpg" or not Path(path).resolve().is_relative_to(b.root):
            raise Refused("Tệp không thuộc kho dải hình")
    return dict(matched=len(files)==3,shot=cut["shot"],asset=shot["asset"][:12],line=cut["text"],
                source=[shot["start_ms"]/1000,shot["end_ms"]/1000],aligned=[start,end],
                preview=[a,z],editor=shot["action"],
                box=strip.get("box"),critic=detail["observations"].get(actual,{}).get("code","X")), files
