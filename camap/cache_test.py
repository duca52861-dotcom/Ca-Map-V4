"""Three real pairs in an isolated store. The new line is test copy, never a sales approval."""
import copy
import json
import time
from pathlib import Path
from .board import Board
from .common import STATE, ROOT, Refused, Wait, digest, dumps, sha
from .decisions import payload, output, file_ref
from .editor import voice_key, voices_from, render_job
from .pipeline import handlers
from .timeline import preflight
from .worker import Worker, Job
from .governor import Load
import sys
import subprocess as sp


def run(project,seconds=420):
    source=Board()
    origin=source.project(project)
    original=[dict(t) for t in source.db.execute(
        "SELECT * FROM task WHERE project=? AND rev=? AND op='preview' AND state='closed' ORDER BY created LIMIT 3",
        (project,origin["rev"]))]
    source.close()
    if len(original)<3:
        raise Refused("Cần ba timeline đã dựng")
    b=Board(STATE/"cache-test")
    worker=Worker(b,foreground=True)
    common=handlers(b)
    deadline=time.monotonic()+seconds
    results=[]
    def handler(t,brief,q,tmp):
        if t["op"]=="measure" and "compare" in q:
            return Job([sys.executable,"-B","-m","camap.compare"],Load(.55,"light"),
                       cwd=ROOT,stdin=dumps(q).encode()),json.loads
        if t["op"]=="preview" and q["case"] in ("full","warm"):
            job,parse=render_job(t,brief,q,tmp,board=b)
            req=json.loads(job.stdin)
            req["segments"]={}
            if q["case"]=="warm":
                # Equal starting point even when the cold control ran first.
                frozen=output(b.one("SELECT * FROM task WHERE project=? AND op='preview' AND state='closed' "
                                    "AND json_extract(payload,'$.case')='cold'",(t["project"],)))
                req["segments"]={Path(f["path"]).stem[2:]:f for f in frozen["files"]
                                 if Path(f["path"]).name.startswith("v-")}
            job.stdin=dumps(req).encode()
            return job,parse
        return common(t,brief,q,tmp)
    def do(p,op,q):
        key=b.enqueue(p,1,op,q)
        while time.monotonic()<deadline:
            t=b.task(key)
            if t["state"]=="closed":
                return output(t)
            if t["state"]=="blocked" or (t["state"].startswith("wait_") and not t["wake"]):
                raise Refused(t["reason"])
            worker.sample()
            try:
                row=worker.tick(handler)
                if row:
                    print(dumps(row),flush=True)
                    continue
            except Wait as e:
                if e.state!="wait_turn":
                    raise
            time.sleep(.85)
        raise Refused("Hết cửa sổ thử. Có thể tiếp tục bằng cùng lệnh.")
    try:
        for i,t in enumerate(original):
            q=payload(t)
            base=copy.deepcopy(q["brief"])
            base.update(mode="cache_test",scope="development",test=t["id"],revision="cache-3")
            a=copy.deepcopy(q["edl"])
            a["brief"]=digest(base)
            changed=copy.deepcopy(base)
            changed["lines"]["cta"]["text"]="Nhắn tin để hỏi thêm"
            row=b.one("SELECT id FROM project WHERE brief=?",(dumps(changed),))
            p=row[0] if row else b.create(changed)
            cold=do(p,"preview",dict(brief=base,edl=a,case="cold"))
            k=voice_key(changed,changed["lines"]["cta"]["text"])
            speech=do(p,"voice",dict(line="cta",key=k))
            x=copy.deepcopy(a)
            x["brief"]=digest(changed)
            c=x["cuts"][-1]
            c["text"]=changed["lines"]["cta"]["text"]
            c["voice"]=dict(key=k,sha256=speech["sha256"],path=file_ref(speech,speech["sha256"]),
                            at=c["at"],frames=speech["frames"])
            if preflight(changed,x):
                raise Refused("Câu thử không vừa timeline")
            pair={"cold":cold}
            for mode in (("warm","full") if i%2==0 else ("full","warm")):
                pair[mode]=do(p,"preview",dict(brief=changed,edl=x,case=mode))
            def summary(d):
                return dict(bytes=sum(f["bytes"] for f in d["files"]),hash=d["artifact"],
                            created=len(d["segments"]["created"]),reused=len(d["segments"]["reused"]),
                            frames=d["media"]["frames"],metrics=d["metrics"])
            row={k:summary(d) for k,d in pair.items()}
            row.update(project=p,source=t["id"],same_output=pair["warm"]["artifact"]==pair["full"]["artifact"],
                       voice_bytes=sum(f["bytes"] for f in speech["files"]))
            # Fully decode and inspect the edited file, including speech and visible captions.
            ref=pair["warm"]
            src=file_ref(ref,ref["artifact"])
            audit=do(p,"audit",dict(video=src,artifact=ref["artifact"],edl=x))
            measure=do(p,"measure",dict(source=src,sha256=ref["artifact"],ranges=[]))
            checks=do(p,"measure",dict(compare=[dict(path=file_ref(pair[k],pair[k]["artifact"]),
                         sha256=pair[k]["artifact"]) for k in ("warm","full")]))
            row.update(decoded=measure["decoded"],issues=audit["issues"],media=measure["media"],streams=checks,
                       savings=row["full"]["bytes"]-row["warm"]["bytes"])
            results.append(row)
            (b.root/"result-v3.json").write_text(json.dumps(results,ensure_ascii=False,indent=2))
    finally:
        b.close()
    return results


if __name__=="__main__":
    import sys
    print(dumps(run(sys.argv[1])))
