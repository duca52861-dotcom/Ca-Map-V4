"""Compare a held-out observer on exactly the same signed contact sheets as Qwen."""
import time
from . import bench, gemma, service
from .audit import DOMAINS,evidence_prompt
from .board import Board
from .common import STATE, Refused, digest
from .decisions import output, payload, file_ref


def samples(board,reference,cases):
    labels={c["id"]:c for c in cases}
    result={}
    for t in board.db.execute("SELECT * FROM task WHERE project=? AND state='closed' AND op='inspect'",
                              (reference,)):
        data=output(t)
        for row in data.get("samples",[]):
            w=row["window"]
            c=labels[w["id"]]
            if [w["asset"],w["start_ms"],w["end_ms"]]!=[c["hash"],c["start"],c["end"]]:
                raise Refused("Khoảng nguồn của bài thử đã đổi")
            result[c["id"]]=dict(path=file_ref(data,row["image"]),sha256=row["image"])
    return result


def agreement(cases,primary,secondary):
    """Report overlap and abstention cost on the identical subset. Never a release policy."""
    first={r["id"]:r["critic"] for r in primary["rows"]}
    subset=[c for c in cases if c["id"] in first and c["id"] in secondary]
    # Keep an explicit abstention instead of giving credit for one model disagreeing.
    consensus={}
    n=0
    for c in subset:
        key=c["id"]
        a,b=first[key],secondary[key]["observe"]
        agreed=a==b and a in DOMAINS[c["domain"]]
        n+=int(agreed)
        consensus[key]=dict(observe=a if agreed else "X")
    left={c["id"]:dict(observe=first[c["id"]]) for c in subset}
    def summary(obs):
        result=bench.score(subset,obs)
        return {k:result[k] for k in ("counts","rates")}
    return dict(compared=len(subset),agreed_known=n,deferred=len(subset)-n,
                primary=summary(left),secondary=summary(secondary),both_required=summary(consensus),
                shadow_only=True,can_promote=False)


def execute(seconds=0,foreground=False):
    if seconds<0:
        raise Refused("Thời lượng không thể âm")
    cases=bench.dataset()
    identity=digest([cases,DOMAINS])
    base=Board(STATE/"visual-suite")
    try:
        row=base.one("SELECT id FROM project WHERE json_extract(brief,'$.suite')=?",(identity,))
        if not row:
            raise Refused("Cần trích dải hình của bộ 60 đoạn trước")
        refs=samples(base,row[0],cases)
        paired=bench.assess_suite(base,row[0])
    finally:
        base.close()
    if len(refs)!=len(cases):
        raise Refused("Chờ trích đủ 60 dải hình")
    prompts={k:evidence_prompt(v) for k,v in DOMAINS.items()}
    signature=digest([identity,prompts,gemma.MANIFEST["revision"],{k:v["sha256"] for k,v in refs.items()}])
    cfg=dict(mode="shadow_gemma",name="Quan sát độc lập",suite=signature)
    b=Board(STATE/"gemma-suite")
    try:
        row=b.one("SELECT id FROM project WHERE json_extract(brief,'$.suite')=?",(signature,))
        project=row[0] if row else None
        if seconds:
            if not gemma.ready():
                raise Refused("Cần bản Gemma đã kiểm tra trước khi chạy")
            project=project or b.create(cfg)
            # No label, requested action or Qwen result enters the VLM process.
            deadline=time.monotonic()+seconds
            # A local incompatibility should stop with one receipt. Do not re-load
            # weights for every item after the first failed probe.
            for i,(key,image) in enumerate(refs.items()):
                domain=next(c["domain"] for c in cases if c["id"]==key)
                task=b.enqueue(project,1,"observe",dict(images=[image],prompt=prompts[domain]))
                if not i and b.task(task)["state"]!="closed":
                    service.loop(b,seconds=seconds,foreground=foreground,background=not foreground)
                    if b.task(task)["state"]!="closed":
                        break
            else:
                left=deadline-time.monotonic()
                if left>0:
                    service.loop(b,seconds=left,foreground=foreground,background=not foreground)
        seen={}
        for t in b.db.execute("SELECT * FROM task WHERE project=? AND state='closed'",(project,)):
            h=payload(t)["images"][0]["sha256"]
            obs=output(t)["seen"][h]
            if obs["revision"]==gemma.MANIFEST["revision"] and obs["model"]==gemma.MANIFEST["repo"]:
                seen[h]=obs["code"]
        editor={r["id"]:r["editor"] for r in paired["rows"] if r["editor"] is not None}
        results={k:dict(observe=seen[r["sha256"]],inspect=editor.get(k)) for k,r in refs.items()
                 if r["sha256"] in seen}
        states={r[0]:r[1] for r in b.db.execute("SELECT state,count(*) FROM task WHERE project=? GROUP BY state",(project,))}
        return dict(bench.score(cases,results),by_domain=bench.breakdown(cases,results),
                    overlap=agreement(cases,paired,results),
                    model=gemma.MANIFEST["repo"],ready=gemma.ready(),
                    revision=gemma.MANIFEST["revision"],suite=signature,states=states,
                    shadow_only=True,strips=len(refs))
    finally:
        b.close()
