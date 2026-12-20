"""Resume guarded indexing of a licensed stress corpus. No mixed-brand ad is ever made."""
from collections import Counter
import json
from pathlib import Path
import sys

from camap import library, service
from camap.board import Board
from camap.common import sha, STATE, Refused, dumps
from camap.decisions import output, payload
from camap.ledger import usage
from tools.commons import ROOT

LABELS={"A":"close up of a product","B":"hands using a product","C":"the result of a demonstration"}


def run(seconds,search=False):
    b=Board(STATE/"public-queue")
    try:
        records=json.loads((ROOT/"manifest.json").read_text())
        if len({r["sha256"] for r in records})!=len(records):
            raise Refused("Trùng clip")
        row=b.one("SELECT id FROM project WHERE json_extract(brief,'$.mode')='inventory'")
        p=row[0] if row else b.create(dict(mode="inventory",name="Kho thử công khai",scope="diagnostics"))
        for r in records:
            f=ROOT/r["path"]
            folder="computational-only" if r.get("purpose")=="computational_only" else "originals"
            if not f.resolve().is_relative_to(ROOT/folder) or sha(f)!=r["sha256"]:
                raise Refused("Kho đối chứng đã đổi")
            data=dict(assets={r["sha256"]:dict(path=str(f),duration_ms=round(r["media"]["seconds"]*1000))},
                      classes=LABELS,catalog_revision="siglip2-q8/4")
            if seconds:
                for q in library.parts(data):
                    b.enqueue(p,1,"index",q)
        if seconds:
            service.loop(b,background=True,seconds=seconds,notify=lambda x: print(dumps(x),flush=True))
        jobs=b.db.execute("SELECT * FROM task WHERE project=? AND op='index' AND json_extract(payload,'$.version')='siglip2-q8/4'",(p,)).fetchall()
        if seconds and search:
            for t in jobs:
                if t["state"]=="closed" and output(t)["windows"]:
                    q=dict(payload(t),windows=output(t)["windows"])
                    b.enqueue(p,1,"search",q,parents=[t["id"]])
            service.loop(b,foreground=True,seconds=seconds,notify=lambda x:print(dumps(x),flush=True))
        rank_jobs=b.db.execute("SELECT * FROM task WHERE project=? AND op='search'",(p,)).fetchall()
        ranked=[r for t in rank_jobs if t["state"]=="closed" for r in output(t)["rows"]]
        pool=library.select_pool(ranked,LABELS)
        sources=Counter()
        zones=[]
        errors=[]
        for t in jobs:
            r=output(t)
            h=payload(t)["sha256"]
            if t["state"]=="closed":
                sources[h]+=len(r["windows"])
                zones.extend([[h,*pos] for pos in r["uncovered"]])
            else:
                errors.append(dict(hash=h,state=t["state"],reason=t["reason"]))
        excluded={e["hash"] for e in errors}
        summary=dict(distinct=len(records),bytes=sum(r["bytes"] for r in records),
                     seconds=round(sum(r["media"]["seconds"] for r in records),3),
                     sizes=dict(Counter(f'{r["media"]["width"]}x{r["media"]["height"]}' for r in records)),
                     groups=dict(Counter(r["group"] for r in records)),
                     indexed=sum(n>0 and h not in excluded for h,n in sources.items()),windows=sum(sources.values()),uncovered=zones,
                     errors=errors,resources=usage(b,p),test="computational indexing and retrieval",
                     searched=len(set(r["asset"] for r in ranked)),scored_windows=len(ranked),
                     shortlist_size=len(pool),search_states=dict(Counter(t["state"] for t in rank_jobs)),
                     search_errors=[dict(state=t["state"],reason=t["reason"]) for t in rank_jobs if t["state"]!="closed"])
        (ROOT/"index-report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        print(dumps({k:v for k,v in summary.items() if k not in ("resources","uncovered","errors")}))
    finally:
        b.close()


if __name__=="__main__":
    run(int(sys.argv[1]) if len(sys.argv)>1 else 0,"--search" in sys.argv)
