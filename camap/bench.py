"""Fixed, non-production visual calibration suite. Labels never enter a vision subprocess."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import json
import random

from .audit import DOMAINS, evidence_prompt
from .board import Board
from .common import BASELINE, ROOT, STATE, digest, dumps, read, sha, Refused
from .decisions import file_ref, output, payload
from .pipeline import ensure, complete

CASES=ROOT/"examples/visual-60.json"


def dataset():
    cards=read(CASES)
    counts=Counter(c["kind"] for c in cards)
    if counts!={"match":30,"conflict":20,"unknown":10} or len({c["id"] for c in cards})!=60:
        raise Refused("Sai cơ cấu bộ 60 đoạn")
    if len({(c["source"],c["start"],c["end"]) for c in cards})!=len(cards):
        raise Refused("Trùng khoảng kiểm tra")
    for c in cards:
        labels=DOMAINS[c["domain"]]
        if c["ask"] not in labels or c["seen"] not in {*labels,"X"}:
            raise Refused("Mã hành động ngoài bộ kiểm")
        if c["kind"]!=("unknown" if c["seen"]=="X" else "match" if c["ask"]==c["seen"] else "conflict"):
            raise Refused("Nhãn mâu thuẫn")
    return cards


def queue(b):
    cases=dataset()
    identity=digest([cases,DOMAINS])
    row=b.one("SELECT id FROM project WHERE json_extract(brief,'$.suite')=?",(identity,))
    p=row[0] if row else b.create(dict(name="Bộ 60 đoạn",mode="bench",suite=identity))
    for domain in ("skin","auto"):
        subset=[c for c in cases if c["domain"]==domain]
        random.Random(37).shuffle(subset)
        for i in range(0,len(subset),4):
            group=subset[i:i+4]
            windows=[]
            paths={}
            for case in group:
                src=BASELINE/case["source"]
                h=case["hash"]
                paths[h]=str(src)
                windows.append(dict(id=case["id"],start_ms=case["start"],end_ms=case["end"],asset=h))
            strips=ensure(b,p,1,"inspect",dict(paths=paths,windows=windows))
            if not complete(strips):
                continue
            data=output(strips)
            refs=[dict(path=file_ref(data,m["image"]),sha256=m["image"]) for m in data["samples"]]
            # Same images, distinct clean processes. No expected answer is passed in either role.
            for op in ("observe","inspect"):
                q=dict(images=refs,prompt=evidence_prompt(DOMAINS[domain]))
                ensure(b,p,1,op,q,parents=[strips["id"]])
    return p


def score(cases,observations):
    counts=Counter()
    rows=[]
    for c in cases:
        response=observations.get(c["id"],{})
        editor=response.get("inspect")
        critic=response.get("observe")
        if critic is None:
            counts["pending"]+=1
            continue
        unknown=critic not in DOMAINS[c["domain"]]
        verdict="unknown" if unknown else "match" if critic==c["ask"] else "conflict"
        counts["reviewed"]+=1
        counts["on_"+c["kind"]]+=1
        counts["uncertain"]+=int(unknown)
        counts["false_accept"]+=int(verdict=="match" and c["kind"]!="match")
        counts["false_reject"]+=int(verdict=="conflict" and c["kind"]=="match")
        counts["correct"]+=int(verdict==c["kind"])
        if editor is not None:
            counts["paired"]+=1
            counts["both_wrong"]+=int(critic!=c["seen"] and editor!=c["seen"])
            counts["same_error"]+=int(critic==editor and critic!=c["seen"])
        rows.append(dict(id=c["id"],target=c["kind"],answer=verdict,critic=critic,editor=editor))
    def fraction(num,den):
        return num/den if den else None
    rates={"false_accept":fraction(counts["false_accept"],counts["on_conflict"]+counts["on_unknown"]),
           "false_reject":fraction(counts["false_reject"],counts["on_match"]),
           "uncertain":fraction(counts["uncertain"],counts["reviewed"]),
           "both_wrong":fraction(counts["both_wrong"],counts["paired"]),
           "identical_error":fraction(counts["same_error"],counts["paired"])}
    return dict(total=len(cases),counts=dict(counts),rows=rows,rates=rates,
                both_wrong_rate=rates["both_wrong"],can_promote=False)


def breakdown(cases,observations):
    grouped={}
    for domain in sorted({c["domain"] for c in cases}):
        result=score([c for c in cases if c["domain"]==domain],observations)
        grouped[domain]={k:result[k] for k in ("total","counts","rates")}
    return grouped


def assess_suite(b,p):
    cases=dataset()
    if json.loads(b.project(p)["brief"])["suite"]!=digest([cases,DOMAINS]):
        raise Refused("Bộ kiểm đã đổi phiên bản")
    images={}
    tasks=b.db.execute("SELECT * FROM task WHERE project=? AND state='closed' ORDER BY created",(p,)).fetchall()
    observations={}
    for t in tasks:
        for item in output(t).get("samples",[]):
            images.setdefault(item["image"],[]).append(item["window"]["id"])
    allowed={digest(evidence_prompt(values)) for values in DOMAINS.values()}
    for t in tasks:
        if digest(payload(t).get("prompt")) not in allowed:
            continue
        for h,entry in output(t).get("seen",{}).items():
            for key in images[h]:
                observations.setdefault(key,{})[t["op"]]=entry["code"]
    return dict(score(cases,observations),strips=sum(map(len,images.values())),suite=digest([cases,DOMAINS]),
                by_domain=breakdown(cases,observations),paired_pending=len(cases)-sum(
                all(k in obs for k in ("inspect","observe")) for obs in observations.values()))


def execute(seconds=0,foreground=False):
    """Resume only the isolated test corpus. No test result enters production."""
    import time
    from . import service
    if seconds<0:
        raise Refused("Thời lượng không thể âm")
    b=Board(STATE/"visual-suite")
    try:
        row=b.one("SELECT id FROM project WHERE json_extract(brief,'$.suite')=?",
                  (digest([dataset(),DOMAINS]),))
        if seconds:
            deadline=time.monotonic()+seconds
            for _ in range(2):
                p=queue(b)
                left=deadline-time.monotonic()
                if left<=0:
                    break
                service.loop(b,foreground=foreground,background=not foreground,seconds=left)
                # A second pass is only for the initial extraction-only stage.
                # A stop during scoring cannot silently re-arm the benchmark.
                if b.one("SELECT 1 FROM task WHERE project=? AND op='observe'",(p,)):
                    break
                if not all(t["state"]=="closed" for t in b.db.execute("SELECT state FROM task WHERE project=?",(p,))):
                    break
        elif row:
            p=row[0]
        else:
            return {"total":60,"counts":{"pending":60},"can_promote":False}
        result=assess_suite(b,p)
        result["states"]={t[0]:t[1] for t in b.db.execute(
            "SELECT state,count(*) FROM task WHERE project=? GROUP BY state",(p,))}
        return result
    finally:
        b.close()
