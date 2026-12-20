"""Prospective three-run acceptance trials. All attempts remain in the denominator."""
import json
from pathlib import Path
import random
import secrets
import statistics
import uuid

from . import library, research, study, ledger
from .common import Refused, digest, dumps, read, sha
from .decisions import deliverable


def init(b):
    study.init(b)
    b.db.executescript("""
    CREATE TABLE IF NOT EXISTS challenge(
      product TEXT, run INTEGER, project TEXT UNIQUE REFERENCES project(id), seed INTEGER,
      signature TEXT UNIQUE, token TEXT UNIQUE, artifact TEXT, status TEXT,
      PRIMARY KEY(product,run));
    CREATE TABLE IF NOT EXISTS human_rating(
      token TEXT REFERENCES challenge(token), reviewer TEXT, scores TEXT, violation INTEGER,
      PRIMARY KEY(token,reviewer));
    """)


def register(b,path):
    init(b)
    src=Path(path).expanduser().resolve(strict=True)
    cfg=library.intake(read(src),src.parent)
    product=study.label(cfg["name"])
    if len(cfg["assets"])<2:
        raise Refused("Mỗi đề cần ít nhất hai nguồn độc lập")
    current=research.current(b,cfg["brand"])
    if current:
        cfg.update(json.loads(current["change"]),skill=current["id"])
    with b.transaction():
        if b.one("SELECT COUNT(*) FROM challenge")[0]>=60:
            raise Refused("Đã khóa đủ 20 đề")
        for item in b.db.execute("SELECT brief FROM project"):
            prior=json.loads(item[0])
            if prior.get("mode")!="production":
                continue
            if study.label(prior["name"])==product or set(cfg["assets"])&set(prior["assets"]):
                raise Refused("Đề đã dùng hoặc trùng tư liệu cũ")
        last=[]
        for i,seed in enumerate((17,41,73),1):
            order=list(sorted(cfg["assets"]))
            random.Random(seed).shuffle(order)
            if order==last:
                order=order[1:]+order[:1]
            last=order
            req=dict(cfg,evaluation=True,seed=seed,source_order=order)
            p=uuid.uuid4().hex
            b.db.execute("INSERT INTO project(id,rev,brief,created) VALUES(?,1,?,?)",(p,dumps(req),b.clock()))
            b.db.execute("INSERT INTO challenge VALUES(?,?,?,?,?,?,NULL,'pending')",
                         (product,i,p,seed,digest(req),secrets.token_hex(18)))
            b.event(p,1,"trial_enrolled",dict(seed=seed,run=i),role="Board")
    return dict(product=product,attempts=3)


def outcome(b,r):
    p=r["project"]
    pr=b.project(p)
    if pr["rev"]!=1 or digest(json.loads(pr["brief"]))!=r["signature"] or b.one(
            "SELECT 1 FROM event WHERE project=? AND kind IN ('human_evidence','revised','accepted','retry_tool')",(p,)):
        return "intervened",None
    if pr["paused"]:
        return "paused",None
    path=deliverable(b,p)
    if path:
        if r["artifact"] and r["artifact"]!=sha(path):
            return "changed",None
        return "voting",path
    if r["artifact"]:
        return "changed",None
    if b.one("SELECT 1 FROM task WHERE project=? AND state NOT IN ('closed','blocked','revoked')",(p,)):
        return "pending",None
    if b.one("SELECT 1 FROM event WHERE project=? AND kind='held'",(p,)) or b.one(
            "SELECT 1 FROM task WHERE project=? AND state='blocked'",(p,)):
        return "failed",None
    return "pending",None


def freeze_ready(b):
    init(b)
    for r in b.db.execute("SELECT * FROM challenge WHERE status='pending'").fetchall():
        state,path=outcome(b,r)
        if state not in ("paused","pending"):
            b.db.execute("UPDATE challenge SET status=?,artifact=? WHERE project=? AND status='pending'",
                         (state,sha(path) if path else None,r["project"]))


def locked(b,token):
    r=b.one("SELECT * FROM challenge WHERE token=? AND status='voting'",(token,))
    if r:
        state,path=outcome(b,r)
        if state=="voting" and r["artifact"] and sha(path)==r["artifact"]:
            return path
    raise Refused("Chưa có bản khóa hợp lệ")


def rate(b,token,judge,scores,violation):
    person=study.label(judge)
    if (not person or len(person)>80 or person in ("critic","agent","editor","director","researcher")
            or type(violation)!=bool or not isinstance(scores,list) or len(scores)!=5
            or any(type(x)!=int or not 1<=x<=5 for x in scores)):
        raise Refused("Cần mã người xem, năm điểm 1–5 và kết luận lỗi bắt buộc")
    with b.transaction():
        locked(b,token)
        cur=b.db.execute("INSERT OR IGNORE INTO human_rating VALUES(?,?,?,?)",
                         (token,digest([token,person]),dumps(scores),int(violation)))
        if not cur.rowcount:
            raise Refused("Người xem này đã chấm bản hiện tại")


def report(b):
    freeze_ready(b)
    results={}
    for r in b.db.execute("SELECT * FROM challenge ORDER BY product,run").fetchall():
        state=r["status"]
        if state in ("pending","voting"):
            state,_=outcome(b,r)
        votes=b.db.execute("SELECT * FROM human_rating WHERE token=?",(r["token"],)).fetchall()
        scores=[json.loads(v["scores"]) for v in votes]
        medians=[statistics.median(col) for col in zip(*scores)] if len(votes)>=3 else []
        failed=any(v["violation"] for v in votes)
        if state=="voting" and medians:
            state="pass" if not failed and min(medians)>=4 else "failed"
        use=ledger.usage(b,r["project"])
        # A missing independent review cannot be reported as zero escaped blockers.
        escaped=failed if len(votes)>=3 and state in ("pass","failed") else None
        results.setdefault(r["product"],[]).append(dict(run=r["run"],state=state,seed=r["seed"],
            voters=len(votes),medians=medians,blocker=failed,escaped_blocker=escaped,artifact=r["artifact"],
            metrics={k:use[k] for k in ("aux_charged","peak_group","peak_swap_growth","wall_sampled_s")}))
    passed=sum(sum(r["state"]=="pass" for r in arr)>=2 for arr in results.values())
    flat=[r for arr in results.values() for r in arr]
    adjudicated=[r for r in flat if r["escaped_blocker"] is not None]
    return dict(registered=len(results),required=20,attempts=len(flat),required_attempts=60,
                independently_reviewed=len(adjudicated),
                reported_blockers=sum(r["escaped_blocker"] for r in adjudicated) if adjudicated else None,
                intervened=sum(r["state"]=="intervened" for r in flat),
                passes=sum(r["state"]=="pass" for r in flat),products_passed=passed,
                candidate_for_review=passed==20 and all(r["state"] in ("pass","failed") and not r["blocker"]
                                                      for r in flat),results=results)
