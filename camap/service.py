"""Explicit service operations shared by CLI and the local dashboard."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import time

from . import audit, library, pipeline, regression, research
from .board import Board
from .common import ROOT, STATE, Refused, Wait, dumps, read, sha
from .decisions import deliverable, output, payload, owner_checkable, digest
from .worker import Worker


def create(b,path,*,repeat=False):
    path=Path(path).expanduser().resolve(strict=True)
    brief=library.intake(read(path),path.parent)
    research.init(b)
    current=research.current(b,brief["brand"])
    if current:
        brief["skill"]=current["id"]
        brief.update(json.loads(current["change"]))
    p=b.create(brief,reuse=not repeat)
    if not b.one("SELECT 1 FROM task WHERE project=?",(p,)):
        pipeline.advance_production(b,p)
    return p


def update(b,p,rev,path):
    path=Path(path).expanduser().resolve(strict=True)
    cfg=library.intake(read(path),path.parent)
    return apply_revision(b,p,rev,cfg)


def apply_revision(b,p,rev,cfg):
    old=json.loads(b.project(p)["brief"])
    if old.get("mode")!="production" or old.get("study") or old.get("evaluation"):
        raise Refused("Không sửa dự án đối chứng")
    research.init(b)
    active=research.current(b,cfg["brand"])
    if active:
        cfg.update(json.loads(active["change"]),skill=active["id"])
    if old==cfg:
        raise Refused("Chưa có thay đổi cần dựng lại")
    b.revise(p,rev,cfg)
    pipeline.advance_production(b,p)


def revise_copy(b,p,rev,edits):
    """Only existing confirmed lines, voice and goal may be edited through Studio."""
    old=json.loads(b.project(p)["brief"])
    if old["mode"]!="production" or old.get("study") or old.get("evaluation"):
        raise Refused("Không thể chỉnh bài kiểm thử")
    if not isinstance(edits,dict) or set(edits)!={"goal","lines","voice"} or not isinstance(edits["lines"],dict):
        raise Refused("Thiếu thông tin chỉnh sửa")
    if set(edits["lines"])!=set(old["lines"]):
        raise Refused("Không được thay danh sách câu qua phiếu sửa lời")
    original=dict(sources=[v["path"] for v in old["assets"].values()],product=old["name"],
                  seconds=old["frames"]//30,goal=edits["goal"],voice=edits["voice"],
                  lines=[dict(old["lines"][k],text=edits["lines"][k],id=k) for k in old["required"]],
                  **{k:old[k] for k in ("style","music","classes","ordered","domain","brand")})
    for key in ("sequence","picture_check"):
        if key in old:
            original[key]=old[key]
    cfg=library.intake(original,ROOT)
    if set(cfg["assets"])!=set(old["assets"]):
        raise Refused("Nguồn gốc đã thay đổi. Cần giao lại tư liệu")
    apply_revision(b,p,rev,cfg)


def shadow(b,name):
    src=audit.fixture(name)
    row=b.one("SELECT id FROM project WHERE brief=?",(dumps(src),))
    return row["id"] if row else audit.schedule(b,src)


def short(b,p):
    if len(p)<6:
        raise Refused("Cần ít nhất 6 ký tự mã dự án")
    ids=[r[0] for r in b.db.execute("SELECT id FROM project WHERE substr(id,1,?)=?",(len(p),p))]
    if len(ids)!=1:
        raise Refused("Mã dự án không tồn tại hoặc bị trùng")
    return ids[0]


def snapshot(b,p,*,verify=False):
    pr=b.project(p)
    brief=json.loads(pr["brief"])
    rows=b.db.execute("SELECT * FROM task WHERE project=? AND rev=? ORDER BY created,rowid",(p,pr["rev"])).fetchall()
    history=b.db.execute("SELECT * FROM event WHERE project=? AND rev=? AND role!='Researcher' ORDER BY seq DESC LIMIT 1",(p,pr["rev"])).fetchone()
    media=[]
    warnings=[]
    roles={}
    replaced={json.loads(t["payload"])["prior"] for t in rows
              if t["op"] in ("brief","direct","choose") and json.loads(t["payload"]).get("format_retry")}
    active=[t for t in rows if t["id"] not in replaced]
    scoped={}
    verdicts={}
    for t in active:
        roles[t["role"]]=t["state"]
        o=output(t)
        if t["op"]=="preview" and t["state"]=="closed":
            for file in o.get("files",[]):
                if file["sha256"]==o["artifact"]:
                    media.append({"id":t["id"],"hash":file["sha256"],"path":file["path"],"branch":t["branch"]})
        if t["op"]=="audit":
            scoped[json.loads(t["payload"])["artifact"]]=o.get("issues",[])
        if t["state"]=="blocked" and t["role"]!="Researcher":
            warnings.append(dict(code="blocked",detail=t["reason"]))
    if history and history["kind"]=="held":
        warnings.append(dict(code="held",detail=json.loads(history["data"])["reason"]))
    checks={}
    for row in b.db.execute("SELECT * FROM decision WHERE project=? AND rev=?",(p,pr["rev"])):
        details=json.loads(row["details"])
        scoped[row["artifact"]]=details["findings"]
        verdicts[row["task"]]=row["verdict"]
        if row["verdict"]=="unknown" and owner_checkable(details):
            checks[row["task"]]=digest(details)
    for m in media:
        m["issues"]=scoped.get(m["hash"],[])
        m["check"]=checks.get(m["id"])
        m["verdict"]=verdicts.get(m["id"],"pending")
    for t in active:
        if t["op"]=="export" and t["state"]=="closed":
            warnings.extend(scoped.get(output(t)["artifact"],[]))
    status="await_review" if media else "pending"
    if brief["mode"]=="shadow":
        summary=audit.audit_report(b,p)
        status=summary["status"]
        warnings.extend(summary["issues"])
    active=[t for t in active if t["role"]!="Researcher"]
    if any(t["state"] in ("wait_ram","wait_idle","wait_disk","wait_model") for t in active):
        status=next(t["state"] for t in active if t["state"].startswith("wait_"))
    if any(t["state"] in ("running","claimed") for t in active):
        status="running"
    if any(t["state"]=="blocked" for t in active) or history and history["kind"]=="held":
        status="blocked"
    # A later diagnostic or Researcher receipt cannot turn a rejected draft
    # into a request for owner approval. Keep status while a repair is active.
    if (brief["mode"]=="production" and media and all(m["verdict"]=="blocked" for m in media)
            and not any(t["state"] not in ("closed","blocked","revoked")
                        and payload(t).get("purpose")!="compare" for t in active)):
        status="blocked"
    if brief["mode"]=="shadow" and summary["status"]=="blocked":
        status="blocked"
    if pr["paused"]:
        status="paused"
    approved=deliverable(b,p) if verify else None
    if approved:
        status="accepted" if b.one("SELECT 1 FROM event WHERE project=? AND rev=? AND kind='accepted' "
                                  "AND json_extract(data,'$.artifact')=?",(p,pr["rev"],sha(approved))) else "owner_review"
    return dict(id=p,rev=pr["rev"],name=brief["name"],mode=brief["mode"],status=status,roles=roles,
                preview=media,issues=warnings,aux=pr["aux"],kept=pr["kept"],observed=pr["observed"],
                master=approved,tasks=[dict({k:t[k] for k in ("id","op","branch","role","reviewer","state","reason","attempt","wake")},superseded=t["id"] in replaced) for t in rows])


def loop(b,*,foreground=False,background=False,seconds=300,observe=False,notify=None,stop=None):
    """Finite non-daemon run. Do not turn a timed-out wait into a failed model run."""
    from .control import supervise
    with supervise(b.root,stop) as control:
        return _run(b,foreground,background,seconds,observe,notify,control,stop is None)


def _run(b,foreground,background,seconds,observe,notify,stop,signals):
    worker=Worker(b,foreground=foreground,background=background)
    handler=pipeline.handlers(b)
    start=time.monotonic()
    old={}
    def halt(*args):
        worker.stop=True
    worker.external_stop=stop
    if signals:
        for key in (signal.SIGTERM,signal.SIGINT):
            old[key]=signal.signal(key,halt)
    report=[]
    changed=None
    stamp=None
    try:
        while time.monotonic()-start<=seconds and not worker.stop and not (stop and stop.is_set()):
            worker.sample()
            version=b.one("PRAGMA data_version")[0]
            if changed or version!=stamp:
                scope=changed if version==stamp else None
                stamp=version
                pipeline.reconcile(b,observe_shadow=observe,project=scope)
                changed=None
            try:
                row=worker.tick(handler)
            except Wait as e:
                if e.state!="wait_turn":
                    raise
                time.sleep(.8)
                continue
            if row:
                if row["state"] not in ("wait_ram","wait_idle","wait_disk","wait_model"):
                    changed=b.task(row["id"])["project"]
                if notify:
                    notify(row)
                report.append(row)
                if row.get("metrics",{}).get("wall_s"):
                    # Outside production, leave one machine-lock polling period to the
                    # other runners. A batch of 60 trials must not starve calibration.
                    if b.root!=STATE or b.task(row["id"])["priority"]>=8:
                        time.sleep(.95)
            else:
                active=b.one("""SELECT min(t.wake) FROM task t JOIN project p ON p.id=t.project
                   AND p.rev=t.rev WHERE p.paused=0 AND t.state IN ('wait_ram','wait_idle','wait_disk')
                   AND t.wake>0""")[0]
                if active is None and not b.one("SELECT 1 FROM task WHERE state IN ('claimed','running')"):
                    break
                time.sleep(.9)
    finally:
        for key,previous in old.items():
            signal.signal(key,previous)
    return report
