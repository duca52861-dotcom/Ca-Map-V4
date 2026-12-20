"""A separate assisted-edit control. This store cannot issue production approvals.

Source intervals were annotated by Codex after viewing both source strips. Two
different opens are intentionally storyboarded. The real local 35B chooses a
storyboard before rendering. No answer or verdict is injected into production.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time

from camap import audit, library, pipeline, planning, timeline
from camap.board import Board
from camap.common import ROOT, STATE, Refused, Wait, digest, dumps, read, sha, MIB
from camap.control import supervise
from camap.decisions import file_ref, output, payload
from camap.governor import Load
from camap.worker import Worker, Job

GOLD="4dae953ebe57cd9e99226f10d7413bf9af0da725c5599304a00ce3477fecd555"
DEMO="e50505a84d3f96b727047c1a89be07dbda7fda5c369e50dc47ccabca372cb821"
# Source, first millisecond, exact frame budget, observation, line.
STORIES={
    "A":[(DEMO,100,65,"C","hook"),(GOLD,7840,45,"E",None),
         (DEMO,20800,97,"B","drop"),(DEMO,24470,87,"A","spread"),
         (DEMO,27940,65,"F","name"),(GOLD,12920,31,"E",None),(DEMO,30760,60,"D","cta")],
    "B":[(GOLD,1960,60,"E","hook"),(DEMO,13930,96,"C",None),
         (DEMO,20800,96,"B","drop"),(DEMO,24500,85,"A","spread"),
         (DEMO,28040,53,"F","name"),(DEMO,30760,60,"D","cta")]
}


def options():
    path=ROOT/"examples/teashell-san-pham.json"
    spec=read(path)
    spec["lines"][-2]["actions"]=["F"]
    spec["lines"][-1]["actions"]=["D"]
    spec["sequence"]["compare_last"]=False
    cfg=library.intake(spec,path.parent)
    if set(cfg["assets"])!={GOLD,DEMO}:
        raise Refused("Các cảnh được chú thích thuộc bản gốc khác")
    cfg.update(scope="development",mode="guided_reference",origin="Codex annotated intervals",
               engine=digest([sha(ROOT/"camap"/f) for f in ("titles.py","render.py","mix.py","framing.py")]))
    picks={}
    for name,rows in STORIES.items():
        picks[name]=[]
        for asset,start,n,code,line in rows:
            end=start+math.ceil(n*1000/30)
            key=digest([asset,start,end])[:16]
            cfg["shots"][key]=dict(asset=asset,start_ms=start,end_ms=end,action=code,
                basis="Codex assisted reference only",description=cfg["classes"][code],
                confidence="verified",min_frames=n)
            picks[name].append((key,line))
    results={k:timeline.assemble(cfg,v) for k,v in picks.items()}
    for x in results.values():
        issues=timeline.preflight(cfg,x)
        if issues:
            raise Refused(str(issues))
    return cfg,results


def main(seconds):
    cfg,edls=options()
    choices={k:planning.describe(cfg,x) for k,x in edls.items()}
    b=Board(STATE/"reference-cut")
    deadline=time.monotonic()+seconds
    prior=b.one("SELECT id FROM project WHERE brief=?",(dumps(cfg),))
    p=prior[0] if prior else b.create(cfg)
    worker=Worker(b,foreground=True)
    common=pipeline.handlers(b)

    def handler(t,brief,q,tmp):
        if t["op"]!="preview":
            return common(t,brief,q,tmp)
        if brief["mode"]!="guided_reference" or brief["scope"]!="development":
            raise Refused("Sai kho thử")
        director=b.task(q["director"])
        selected=planning.selected(output(director),choices)
        if director["state"]!="closed" or q["edl"]!=edls[selected] or timeline.preflight(cfg,q["edl"]):
            raise Refused("Không khớp lựa chọn của Director")
        req=dict(edl=q["edl"],brief=cfg,final=False,reference=True,target=str(tmp))
        return Job([sys.executable,"-B","-m","camap.render"],Load(1.25,"deep",write=96*MIB),
                   stdin=dumps(req).encode(),cwd=ROOT),json.loads

    def run(op,q,parents=()):
        while time.monotonic()<deadline:
            t=pipeline.ensure(b,p,1,op,q,parents=parents)
            if t["state"]=="closed":
                return t
            if t["state"]=="blocked" or (t["state"].startswith("wait_") and not t["wake"]):
                raise Refused(t["reason"])
            worker.sample()
            try:
                r=worker.tick(handler)
                if r:
                    print(dumps(r),flush=True)
                    continue
            except Wait as e:
                if e.state!="wait_turn":
                    raise
            time.sleep(.67)
        raise Refused("Hết thời gian dành cho bản tham chiếu. Có thể chạy tiếp.")

    with supervise(b.root) as stop:
        worker.external_stop=stop
        try:
            direct=run("direct",dict(context=planning.prompts(cfg),options=choices))
            selected=planning.selected(output(direct),choices)
            x=edls[selected]
            preview=run("preview",dict(director=direct["id"],edl=x),[direct["id"]])
            media=output(preview)
            h=media["artifact"]
            src=file_ref(media,h)
            ref=dict(source=src,sha256=h,ranges=[list(timeline_range(c)) for c in x["cuts"]])
            decoded=output(run("measure",ref,[preview["id"]]))
            sync=output(run("audit",dict(artifact=h,edl=x,video=src),[preview["id"]]))
            if not decoded["decoded"] or decoded["artifact"]!=h or sync["artifact"]!=h:
                raise Refused("Không xác minh được tệp")
            result=dict(kind="assisted_reference",production=False,owner_approval=False,
              director=output(direct),media=decoded["media"],sha256=h,timeline=x,ocr=sync["ocr"],
              issues=sync["issues"],strips=decoded["strips"],project=p)
            (b.root/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
            print(dumps(dict(path=src,issues=sync["issues"],choice=selected)),flush=True)
        finally:
            b.close()


def timeline_range(c):
    return c["at"]/30,(c["at"]+c["frames"])/30


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--seconds",type=int,default=480)
    main(cli.parse_args().seconds)
