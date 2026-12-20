"""Local experiments using production receipts. Never assign human votes or activate from a worker."""
from __future__ import annotations
import json
from pathlib import Path
import secrets
import unicodedata

from . import library,research
from .common import Refused, GIB, dumps, digest, read, sha
from .decisions import deliverable, output


def init(b):
    research.init(b)
    b.db.executescript("""
    CREATE TABLE IF NOT EXISTS experiment(
      skill TEXT, product TEXT, base TEXT, candidate TEXT, assets TEXT, side TEXT, stage TEXT,
      PRIMARY KEY(skill,product), UNIQUE(base), UNIQUE(candidate));
    CREATE TABLE IF NOT EXISTS origins(
      skill TEXT PRIMARY KEY, proposal TEXT, sources TEXT);
    """)


def label(s):
    return " ".join(unicodedata.normalize("NFKC",s).strip().casefold().split())


def freeze_proposal(b,p,weight):
    init(b)
    pr=b.project(p)
    cfg=json.loads(pr["brief"])
    task=b.one("SELECT * FROM task WHERE op='research' AND state='closed' AND project=? AND rev=? "
               "ORDER BY created DESC LIMIT 1",(p,pr["rev"]))
    if not task or cfg.get("mode")!="production" or pr["paused"] or cfg.get("study") or cfg.get("evaluation"):
        raise Refused("Cần đề xuất từ một dự án thật đã chạy")
    if output(task).get("stage")=="rejected":
        raise Refused("Researcher chưa tìm thấy giả thuyết khả thi")
    hypothesis=output(task)["hypothesis"]
    key=research.freeze(b,cfg["brand"],hypothesis,[label(cfg["name"])],{"proof_weight":weight})
    b.db.execute("INSERT INTO origins VALUES(?,?,?)",(key,task["id"],dumps(sorted(cfg["assets"]))))
    return key


def start(b,key,path):
    """Allocate both arms with the exact same brief, clips, voice settings and budget."""
    init(b)
    path=Path(path).expanduser().resolve(strict=True)
    cfg=library.intake(read(path),path.parent)
    product=label(cfg["name"])
    old=research.current(b,cfg["brand"])
    skill=b.one("SELECT * FROM skill WHERE id=? AND stage='frozen'",(key,))
    origin=b.one("SELECT * FROM origins WHERE skill=?",(key,))
    if (not skill or not origin or skill["brand"]!=cfg["brand"] or
        (old["id"] if old else "builtin")!=skill["base"]):
        raise Refused("Sai phạm vi, thiếu đề xuất hoặc phiên nền đã thay đổi")
    if product in json.loads(skill["training"]) or set(cfg["assets"])&set(json.loads(origin["sources"])):
        raise Refused("Trùng sản phẩm hoặc nguồn đã dùng để học")
    experiments=b.db.execute("SELECT * FROM experiment WHERE skill=?",(key,)).fetchall()
    if len(experiments)>=20 or any(product==r["product"] or set(cfg["assets"])&set(json.loads(r["assets"])) for r in experiments):
        raise Refused("Trùng tập kiểm hoặc đã đủ 20 cặp")
    base=dict(cfg,study=key)
    if old:
        base.update(json.loads(old["change"]),skill=old["id"])
    test=dict(cfg,study=key,skill=key,**json.loads(skill["change"]))
    # One atomic registration. A half-written pair cannot enter the production queue.
    import uuid
    with b.transaction():
        for existing in b.db.execute("SELECT brief FROM project"):
            old_cfg=json.loads(existing[0])
            if old_cfg.get("mode")=="production" and (product==label(old_cfg["name"])
                     or set(cfg["assets"])&set(old_cfg["assets"])):
                raise Refused("Tập giữ riêng đã xuất hiện trong dự án khác")
        ids=[uuid.uuid4().hex for _ in range(2)]
        side=secrets.choice(("A","B"))
        for idx in ([0,1] if side=="B" else [1,0]):
            brief=[base,test][idx]
            b.db.execute("INSERT INTO project(id,rev,brief,created) VALUES(?,1,?,?)",(ids[idx],dumps(brief),b.clock()))
            b.event(ids[idx],1,"study_enrolled",dict(study=key),role="Researcher")
        b.db.execute("INSERT INTO experiment VALUES(?,?,?,?,?,?,?)",
                     (key,product,*ids,dumps(sorted(cfg["assets"])),side,"running"))
    return dict(product=product,stage="running")


def collect(b,key,product):
    """Freeze only a matched, independently deliverable pair. No manual correction accepted."""
    init(b)
    r=b.one("SELECT * FROM experiment WHERE skill=? AND product=?",(key,label(product)))
    if not r:
        raise Refused("Chưa có cặp này")
    if not b.one("SELECT 1 FROM skill WHERE id=? AND stage='frozen'",(key,)):
        raise Refused("Thí nghiệm đã đóng")
    paths=[]
    caps=[]
    blocked=[]
    for p in (r["base"],r["candidate"]):
        pr=b.project(p)
        if pr["rev"]!=1 or b.one("SELECT 1 FROM event WHERE project=? AND kind IN ('human_evidence','revised')",(p,)):
            raise Refused("Cặp đã có can thiệp bằng tay")
        src=deliverable(b,p)
        if not src:
            raise Refused("Cặp còn thiếu bản qua kiểm định")
        paths.append(src)
        caps.append(pr["aux"]>GIB)
        blocked.append({issue["code"] for row in b.db.execute(
                "SELECT details FROM decision WHERE project=? AND verdict='blocked'",(p,))
            for issue in json.loads(row[0])["findings"] if issue["severity"]=="block"})
    if r["side"]=="A":
        paths.reverse()
    if r["stage"]=="running":
        existing=b.one("SELECT 1 FROM trial WHERE skill=? AND product=?",(key,r["product"]))
        if not existing:
            research.register_pair(b,key,r["product"],sha(paths[0]),sha(paths[1]),r["side"],
                                   not (blocked[1]-blocked[0]),any(caps))
        b.db.execute("UPDATE experiment SET stage='voting' WHERE skill=? AND product=?",(key,r["product"]))
    trial=b.one("SELECT * FROM trial WHERE skill=? AND product=?",(key,r["product"]))
    if (not trial or trial["candidate_side"]!=r["side"] or
            bool(trial["passed"])!=bool(not (blocked[1]-blocked[0])) or bool(trial["overrun"])!=any(caps)
            or [sha(x) for x in paths]!=[trial["first_hash"],trial["second_hash"]]):
        raise Refused("Một tệp đã đổi sau khi khóa cặp")
    return paths


def vote(b,key,product,judge,choice,scores):
    collect(b,key,product)
    person=label(judge)
    if not person or len(person)>80 or person in ("agent","researcher","critic","editor","director"):
        raise Refused("Cần mã người xem độc lập")
    research.ballot(b,key,label(product),digest([key,person]),choice,scores)


def verify_experiments(b,key):
    init(b)
    pairs=b.db.execute("SELECT product FROM experiment WHERE skill=? AND stage='voting'",(key,)).fetchall()
    if len(pairs)!=20:
        raise Refused("Thiếu phê duyệt hoặc chưa đủ 20 cặp được khóa")
    for r in pairs:
        collect(b,key,r["product"])


def activate(b,key,confirm):
    research.activate(b,key,owner=confirm)


def rollback_if_needed(b,p):
    pr=b.project(p)
    cfg=json.loads(pr["brief"])
    if not cfg.get("skill") or cfg.get("study") or cfg.get("evaluation"):
        return False
    init(b)
    active=research.current(b,cfg["brand"])
    if not active or active["id"]!=cfg["skill"]:
        return False
    bad=b.one("SELECT artifact FROM decision WHERE project=? AND rev=? AND verdict='blocked'",(p,pr["rev"]))
    if not bad:
        return False
    research.quarantine(b,active["id"],"Lỗi chặn ở dự án "+p+" / "+bad["artifact"])
    return True
