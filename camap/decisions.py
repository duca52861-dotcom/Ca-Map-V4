"""Proof-bound review and release. A model response never authorizes an export on its own."""
from __future__ import annotations
from pathlib import Path
import json
import re
from .common import Refused, sha, digest, dumps
from .planning import selected
from .timeline import preflight


def output(t):
    return json.loads(t["outcome"] or "{}")


def payload(t):
    return json.loads(t["payload"])


def valid_task(b,p,rev,key,op):
    t=b.task(key)
    if (not t or t["project"]!=p or t["rev"]!=rev or t["op"]!=op or t["state"]!="closed"
        or b.project(p)["rev"]!=rev):
        raise Refused(f"Thiếu phiếu hợp lệ của {op}")
    return t


def file_ref(d,sign):
    ref=next((f for f in d.get("files",[]) if f["sha256"]==sign),None)
    if not ref or not Path(ref["path"]).is_file() or sha(ref["path"])!=sign:
        raise Refused("Thiếu tệp hoặc dấu kiểm không khớp")
    return ref["path"]


def require_review(b,p,rev,record):
    row=b.one("SELECT * FROM decision WHERE project=? AND rev=? AND task=? AND artifact=?",
              (p,rev,record["render"],record["artifact"]))
    if not row or row["verdict"]!="eligible":
        raise Refused("Critic chưa cho phép chọn")
    if not Path(row["path"]).is_file() or sha(row["path"])!=row["artifact"]:
        raise Refused("Bản đã kiểm không còn khớp")
    return json.loads(row["details"])


def authorize_export(b,t,q):
    p,rev=t["project"],t["rev"]
    if t["op"]!="export" or t["role"]!="Editor":
        raise Refused("Sai bên xuất")
    choice=valid_task(b,p,rev,q["director"],"choose")
    request=payload(choice)
    letter=selected(output(choice),request["options"])
    ref=request["refs"][letter]
    details=require_review(b,p,rev,ref)
    preview=valid_task(b,p,rev,ref["render"],"preview")
    if (preview["branch"]!=t["branch"] or output(preview)["artifact"]!=ref["artifact"]
            or details["edl"]!=digest(q["edl"]) or payload(preview)["edl"]!=q["edl"]
            or payload(preview)["brief"]!=q["brief"] or request["options"][letter]["timeline"]!=details["edl"]):
        raise Refused("Mất liên kết quyết định với timeline")
    if q["brief"]["mode"]!="production" or q["brief"]["scope"]!="local":
        raise Refused("Bản đối chứng không được xuất chính thức")
    if {k:v for k,v in q["brief"].items() if k!="shots"}!={k:v for k,v in json.loads(b.project(p)["brief"]).items() if k!="shots"}:
        raise Refused("Yêu cầu thay đổi")
    if preflight(q["brief"],q["edl"]):
        raise Refused("Nguồn hoặc khóa không còn hiệu lực")
    return details


def assess(brief,edl,artifact,measure,sync,seen,asr,final=False):
    """Unknown and hard errors both prevent release. Keep uncertainties separate."""
    findings=preflight(brief,edl)
    def add(code,at=0,detail="",level="unknown"):
        findings.append(dict(code=code,frame=at,severity=level,detail=detail))
    if any(r.get("artifact")!=artifact for r in [measure,sync]+([asr] if brief.get("voice") else [])):
        add("evidence_changed",level="block")
    meta=measure.get("media",{})
    dims=(1080,1920) if final else (540,960)
    bad_clock=brief.get("picture_check") and (
        meta.get("fps")!="30/1" or meta.get("video")!="h264" or
        not isinstance(meta.get("seconds"),(int,float)) or not abs(meta["seconds"]-brief["frames"]/30)<.02)
    if bad_clock or not measure.get("decoded") or meta.get("frames")!=brief["frames"] or (meta.get("width"),meta.get("height"))!=dims:
        add("invalid_media",level="block")
    if (brief.get("voice") or brief.get("music")) and (not meta.get("audio") or abs(meta.get("audio_seconds",0)-brief["frames"]/30)>.05):
        add("missing_audio",level="block")
    for issue in sync.get("issues",[]):
        add(issue["code"],detail=issue.get("line",""),level="block" if issue["code"]=="shifted_voice" else "unknown")
    words=[c for c in edl["cuts"] if c["text"]]
    if len(sync.get("ocr",[]))!=len(words):
        add("missing_caption_check")
    if brief.get("voice"):
        if len(sync.get("heard",[]))!=len(words) or not asr.get("heard"):
            add("missing_audio_check")
        # Match decoded speech as well as the generated references. Whisper disagreement
        # goes to human review. Word similarity can never authorize a price or a claim.
        from .sync import normalize
        transcript=normalize(" ".join(r["text"] for r in asr.get("heard",[])))
        script=normalize(" ".join(c["text"] for c in words))
        if transcript!=script:
            add("transcript_uncertain",detail="Whisper chưa xác nhận đúng nguyên văn giọng")
    rows=measure.get("strips",[])
    if len(rows)!=len(edl["cuts"]):
        add("missing_visual_check")
    for c,row in zip(edl["cuts"],rows):
        start,end=window(c)
        if (row["start"],row["end"])!=(start,end):
            add("unexpected_window",c["at"],level="block")
        if brief.get("picture_check"):
            from .inspect_media import foreground_box
            from .framing import display_size
            expected=foreground_box(*dims,display_size(brief["assets"][c["source_hash"]]["media"]))
            if expected!=row.get("box") or bool(expected)!=bool(row.get("picture")):
                add("invalid_picture_check",c["at"],level="block")
                continue
        obs=seen.get(row.get("picture",row["sha256"]))
        exp=brief["shots"][c["shot"]]["action"]
        if not obs or obs["code"] not in brief["classes"]:
            add("uncertain_action",c["at"],exp)
        elif obs["code"]!=exp:
            add("word_action",c["at"],f'{exp} / {obs["code"]}',"block")
    return findings


def window(c):
    frame=c.get("voice",{})
    start=frame.get("at",c["at"])
    end=start+frame.get("frames",c["frames"])
    return start/30,end/30


def record_review(b,render,details):
    p,rev=render["project"],render["rev"]
    data=output(render)
    src=file_ref(data,data["artifact"])
    if data["edl_hash"]!=details["edl"]:
        raise Refused("Sai phiên bản bản dựng")
    verdict="eligible" if not details["findings"] else (
        "blocked" if any(f["severity"]=="block" for f in details["findings"]) else "unknown")
    with b.transaction():
        if b.project(p)["rev"]!=rev or b.project(p)["paused"]:
            raise Refused("Đã thu hồi")
        r=b.db.execute("INSERT OR IGNORE INTO decision VALUES(?,?,?,?,?,?,?)",
                        (p,rev,data["artifact"],render["id"],src,verdict,dumps(details)))
        if r.rowcount:
            b.event(p,rev,"review_"+verdict,details,render["id"],"Critic")
    return verdict


def deliverable(b,p):
    """Resolve by current revision each time. Never return a draft as an approved master."""
    pr=b.project(p)
    if pr["paused"]:
        return None
    rows=b.db.execute("""SELECT t.* FROM task t JOIN decision d ON t.id=d.task AND d.project=t.project
       AND d.rev=t.rev WHERE t.project=? AND t.rev=? AND t.op='export' AND t.state='closed'
       AND d.verdict='eligible' ORDER BY t.created DESC""",(p,pr["rev"]))
    for t in rows:
        try:
            d=output(t)
            authorize_export(b,t,payload(t))
            require_review(b,p,pr["rev"],{"render":t["id"],"artifact":d["artifact"]})
            return file_ref(d,d["artifact"])
        except (Refused,OSError):
            continue
    return None


RECHECKABLE={"transcript_uncertain","caption_uncertain","uncertain_action"}


def owner_checkable(details):
    issues=details.get("findings",[])
    return bool(issues) and all(x.get("severity")=="unknown" and x["code"] in RECHECKABLE for x in issues)


def confirm_observations(b,p,rev,task,artifact,receipt,note):
    """Record an explicit human fact check. Blockers and missing inspections stay closed."""
    with b.transaction():
        pr=b.project(p)
        if pr["rev"]!=rev or pr["paused"] or json.loads(pr["brief"]).get("mode")!="production" or any(json.loads(pr["brief"]).get(k) for k in ("study","evaluation")):
            raise Refused("Bản này đã cũ, đang dừng hoặc chỉ dùng đối chứng")
        row=b.one("SELECT * FROM decision WHERE project=? AND rev=? AND task=? AND artifact=?",
                  (p,rev,task,artifact))
        if not row or row["verdict"]!="unknown":
            raise Refused("Không thể xác nhận thay cho một lỗi chặn")
        details=json.loads(row["details"])
        if digest(details)!=receipt or not owner_checkable(details):
            raise Refused("Đã đổi phiếu hoặc đang thiếu bước kiểm")
        if not isinstance(note,str) or not 6<=len(note.strip())<=400:
            raise Refused("Cần ghi ngắn gọn điều đã nghe hoặc thấy")
        t=b.task(task)
        if not t or t["state"]!="closed" or t["op"] not in ("preview","export"):
            raise Refused("Thiếu bản dựng")
        file_ref(output(t),artifact)
        req=payload(t)
        if details["edl"]!=digest(req["edl"]) or preflight(req["brief"],req["edl"]):
            raise Refused("Tệp gốc, lời hoặc mốc dựng đã đổi")
        approved=dict(details,human_check=dict(original=receipt,note=note.strip(),at=b.clock(),
                      artifact=artifact,reviewed_findings=details["findings"]),findings=[])
        b.db.execute("UPDATE decision SET verdict='eligible',details=? WHERE task=? AND artifact=?",
                     (dumps(approved),task,artifact))
        b.event(p,rev,"human_evidence",approved["human_check"],task,"Owner")


def accept_master(b,p,rev,artifact):
    """Owner acceptance is a local receipt only. It grants no publishing permissions."""
    with b.transaction():
        path=deliverable(b,p)
        if not path or b.project(p)["rev"]!=rev or sha(path)!=artifact or any(json.loads(b.project(p)["brief"]).get(k) for k in ("study","evaluation")):
            raise Refused("Không có bản đã kiểm đúng dấu")
        if not b.one("SELECT 1 FROM event WHERE project=? AND rev=? AND kind='accepted' "
                     "AND json_extract(data,'$.artifact')=?",(p,rev,artifact)):
            b.event(p,rev,"accepted",dict(artifact=artifact),role="Owner")
