"""Two real widescreen sources. Fixed timing for encoder QA only. Isolated from agent approvals."""
import json
import sys
import time
from camap.board import Board
from camap.common import ROOT, STATE, MIB, Wait, Refused, read, dumps
from camap.governor import Load
from camap.library import intake
from camap.worker import Worker,Job
from camap.timeline import assemble


def test_input():
    cfg=intake(read(ROOT/"examples/latte.json"),ROOT/"examples")
    cfg.update(mode="encoder_test",scope="technical",cut_count=[4,4],frames=450,
               lines={},required=[],hook=None,cta=None,ordered=[],shots={})
    keys=list(cfg["assets"])
    for i,(start,n) in enumerate([(500,120),(1000,120),(7500,105),(13500,105)]):
        cfg["shots"][str(i)]=dict(asset=keys[i%2],start_ms=start,end_ms=start+n*1000//30,
                                  action="geometry",confidence="verified",basis="encoder fixture only")
        cfg["lines"][str(i)]=dict(text="Kiểm tra khung hình "+str(i+1),actions=["geometry"])
    return cfg,assemble(cfg,[(k,k) for k in cfg["shots"]])


def build(t,b,q,tmp):
    spec=dict(brief=b,edl=q["edl"],target=str(tmp),final=q["large"])
    if not q["large"]:
        spec["segments"]={}
    return Job([sys.executable,"-s","-B","-m","camap.render"],Load(1.25,"deep",write=96*MIB),
               timeout=300,stdin=dumps(spec).encode(),cwd=ROOT),json.loads


def main():
    cfg,edl=test_input()
    board=Board(STATE/"geometry")
    worker=Worker(board,foreground=True)
    p=board.create(cfg)
    ids=[board.enqueue(p,1,"preview",dict(edl=edl,large=large)) for large in (False,True)]
    deadline=time.monotonic()+240
    try:
        while time.monotonic()<deadline:
            worker.sample()
            if worker.guard.normal_since and time.monotonic()-worker.guard.normal_since>60:
                try:
                    row=worker.tick(build)
                except Wait:
                    row=None
                if row:
                    print(dumps(row),flush=True)
                if any(board.task(x)["state"]=="blocked" for x in ids):
                    raise Refused("Lỗi kiểm tra bộ mã hóa")
                if all(board.task(x)["state"]=="closed" for x in ids):
                    reports=[json.loads(board.task(x)["outcome"]) for x in ids]
                    (board.root/"result.json").write_text(dumps(reports))
                    print([r["media"] for r in reports],flush=True)
                    return
            time.sleep(.75)
        raise Refused("Chưa đủ tài nguyên để chạy thử")
    finally:
        board.pause(p)
        board.close()


if __name__=="__main__":
    main()
