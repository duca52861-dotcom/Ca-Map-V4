"""A traceable local replay, segregated from autonomous runs and the skill hold-out set."""
from __future__ import annotations

import json
from pathlib import Path

from .audit import schedule
from .common import Refused, sha
from .editor import voice_requests, voices_from
from .examples import tea, replay_order
from .timeline import assemble,preflight


def ensure_trial(b):
    row=b.one("SELECT * FROM project WHERE json_extract(brief,'$.mode')='replay' ORDER BY created DESC LIMIT 1")
    if not row:
        brief=tea()
        p=b.create(brief)
        voice_requests(b,p,brief,1)
        return p
    return row["id"]


def continue_trial(b,p):
    pr=b.project(p)
    rev=pr["rev"]
    brief=json.loads(pr["brief"])
    if brief.get("mode")!="replay" or pr["paused"]:
        return None
    rows=b.db.execute("SELECT * FROM task WHERE project=? AND rev=?",(p,rev)).fetchall()
    vt=[t for t in rows if t["op"]=="voice"]
    if not vt or any(t["state"]!="closed" for t in vt):
        return None
    voices=voices_from(vt)
    edl=assemble(brief,replay_order(),voices)
    issues=preflight(brief,edl)
    if issues:
        raise Refused("Không đủ bằng chứng cho bản nháp")
    key=b.enqueue(p,rev,"preview",dict(edl=edl),parents=[t["id"] for t in vt])
    t=b.task(key)
    if t["state"]!="closed":
        return None
    data=json.loads(t["outcome"])
    src=next(f["path"] for f in data["files"] if f["sha256"]==data["artifact"])
    if sha(src)!=data["artifact"]:
        raise Refused("Bản nháp đã thay đổi")
    b.enqueue(p,rev,"audit",dict(edl=edl,video=src,artifact=data["artifact"]),parents=[key])
    row=b.one("SELECT id FROM project WHERE json_extract(brief,'$.sha256')=? AND "
              "json_extract(brief,'$.mode')='shadow'",(data["artifact"],))
    if row:
        return row["id"]
    # Only the timing windows reach the visual workers. No script text is used by Whisper.
    cues=[]
    for c in edl["cuts"]:
        if c.get("line") in ("spread","name"):
            v=c["voice"]
            cues.append(dict(text=c["text"],start=v["at"]/30,end=(v["at"]+v["frames"])/30,
                             action=brief["shots"][c["shot"]]["action"]))
    return schedule(b,dict(name="Kiểm bản nháp V4",domain=brief["domain"],source=src,sha256=data["artifact"],
                           cues=cues,extra=[],mode="shadow",scope="replay",parent=p))
