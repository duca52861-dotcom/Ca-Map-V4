"""Brand-scoped skill proposals, frozen trials, independent ballots and rollback."""
import json
import statistics
from collections import Counter

from .common import Refused, digest, dumps
from .decisions import output


def init(b):
    b.db.executescript("""
    CREATE TABLE IF NOT EXISTS skill(
       id TEXT PRIMARY KEY,brand TEXT,base TEXT,change TEXT,hypothesis TEXT,training TEXT,
       created REAL,stage TEXT,previous TEXT);
    CREATE TABLE IF NOT EXISTS trial(
       skill TEXT REFERENCES skill(id),product TEXT,first_hash TEXT,second_hash TEXT,
       candidate_side TEXT,passed INTEGER,overrun INTEGER,PRIMARY KEY(skill,product));
    CREATE TABLE IF NOT EXISTS vote(
       skill TEXT,product TEXT,judge TEXT,preference TEXT,scores TEXT,
       PRIMARY KEY(skill,product,judge), FOREIGN KEY(skill,product) REFERENCES trial(skill,product));
    CREATE UNIQUE INDEX IF NOT EXISTS active_skill ON skill(brand) WHERE stage='active';
    """)


def counts(b,p):
    pr=b.project(p)
    out=Counter()
    for row in b.db.execute("SELECT details FROM decision WHERE project=? AND rev=?",(p,pr["rev"])):
        for f in json.loads(row[0])["findings"]:
            out[f["code"]]+=1
    for t in b.db.execute("SELECT * FROM task WHERE project=? AND rev=? AND op='audit' AND state='closed'",
                          (p,pr["rev"])):
        for issue in output(t).get("issues",[]):
            out["observed_"+issue["code"]]+=1
    return dict(sorted(out.items()))


def propose(b,p,request):
    init(b)
    pr=b.project(p)
    brief=json.loads(pr["brief"])
    if pr["paused"] or not brief.get("brand") or brief.get("study") or brief.get("evaluation"):
        raise Refused("Thiếu phạm vi thương hiệu")
    if b.one("SELECT 1 FROM task WHERE project=? AND rev=? AND state NOT IN ('blocked','closed','revoked')",
             (p,pr["rev"])):
        raise Refused("Cần hoàn tất dự án trước khi nghiên cứu")
    freq=counts(b,p)
    if not freq:
        raise Refused("Chưa có lỗi được xác nhận để đề xuất")
    return b.enqueue(p,pr["rev"],"research",dict(counts=freq,feedback=request))


def current(b,brand):
    row=b.one("SELECT * FROM skill WHERE brand=? AND stage='active'",(brand,))
    return dict(row) if row else None


def freeze(b,brand,hypothesis,training,change):
    """The only executable skill is a bounded numeric preference, never model code."""
    if (set(change)!={"proof_weight"} or type(change["proof_weight"]) not in (float,int)
            or not .1<=change["proof_weight"]<=.8 or not training or not hypothesis.strip()):
        raise Refused("Cần một giả thuyết, mẫu phát triển và đúng một biến đã hỗ trợ")
    if not all(isinstance(x,str) and x.strip() for x in training):
        raise Refused("Thiếu định danh sản phẩm phát triển")
    with b.transaction():
        parent=current(b,brand)
        base=parent["id"] if parent else "builtin"
        if change==({"proof_weight":.22} if not parent else json.loads(parent["change"])):
            raise Refused("Thí nghiệm chưa thay đổi biến")
        key=digest([brand,base,hypothesis,sorted(set(training)),change])
        b.db.execute("INSERT INTO skill VALUES(?,?,?,?,?,?,?,?,?)",
            (key,brand,base,dumps(change),hypothesis,dumps(sorted(set(training))),b.clock(),"frozen",None))
        b.event(None,None,"skill_frozen",{"skill":key,"base":base},role="Researcher")
    return key


def register_pair(b,key,product,first,second,candidate,passed,overrun):
    import re
    if not product.strip() or candidate not in ("A","B") or any(
            not re.fullmatch("[a-f0-9]{64}",item) for item in (first,second)):
        raise Refused("Cặp chưa khóa đủ hai tệp")
    with b.transaction():
        skill=b.one("SELECT * FROM skill WHERE id=?",(key,))
        if not skill or skill["stage"]!="frozen" or product in json.loads(skill["training"]):
            raise Refused("Sai tập giữ riêng hoặc phiên đã đóng")
        if b.one("SELECT COUNT(*) FROM trial WHERE skill=?",(key,))[0]>=20:
            raise Refused("Đã khóa 20 cặp")
        if b.one("""SELECT 1 FROM trial WHERE skill=? AND
                    (first_hash IN (?,?) OR second_hash IN (?,?))""",(key,first,second,first,second)):
            raise Refused("Trùng tệp đối chứng")
        b.db.execute("INSERT INTO trial VALUES(?,?,?,?,?,?,?)",(key,product,first,second,candidate,int(passed),int(overrun)))


def ballot(b,key,product,judge,pref,scores):
    if (pref not in ("A","B","draw") or not judge.strip() or len(scores)!=2 or
            any(len(a)!=5 or any(type(s)!=int or s<1 or s>5 for s in a) for a in scores)):
        raise Refused("Phiếu xem cần hai bộ năm điểm 1–5")
    with b.transaction():
        row=b.one("SELECT stage FROM skill WHERE id=?",(key,))
        if not row or row[0]!="frozen":
            raise Refused("Đã khóa kết quả")
        if b.one("SELECT 1 FROM vote WHERE skill=? AND product=? AND judge=?",(key,product,judge)):
            raise Refused("Đã nhận phiếu của người này cho cặp hiện tại")
        b.db.execute("INSERT INTO vote VALUES(?,?,?,?,?)",(key,product,judge,pref,dumps(scores)))


def report(b,key):
    rows=b.db.execute("SELECT * FROM trial WHERE skill=?",(key,)).fetchall()
    wins=ties=reviewed=0
    issues=[]
    for r in rows:
        votes=b.db.execute("SELECT * FROM vote WHERE skill=? AND product=?",(key,r["product"])).fetchall()
        if not r["passed"] or r["overrun"]:
            issues.append(r["product"])
        if len(votes)<3:
            continue
        reviewed+=1
        i="AB".index(r["candidate_side"])
        if any(statistics.median(json.loads(v["scores"])[i][j] for v in votes)<4 for j in range(5)):
            issues.append(r["product"])
        prefs=Counter(v["preference"] for v in votes)
        if r["first_hash"]==r["second_hash"]:
            ties+=1
        elif prefs[r["candidate_side"]]>len(votes)/2:
            wins+=1
        elif prefs["AB"[1-i]]<=len(votes)/2:
            ties+=1
    return dict(pairs=len(rows),reviewed=reviewed,wins=wins,draws=ties,issues=sorted(set(issues)),
                eligible=reviewed==20 and wins>=15 and not issues)


def activate(b,key,*,owner=False):
    from .study import verify_experiments
    if not owner:
        raise Refused("Cần chủ dự án phê duyệt")
    verify_experiments(b,key)
    with b.transaction():
        r=b.one("SELECT * FROM skill WHERE id=?",(key,))
        if not owner or not r or r["stage"]!="frozen" or not report(b,key)["eligible"]:
            raise Refused("Chưa qua kiểm thử độc lập hoặc thiếu duyệt của chủ dự án")
        parent=current(b,r["brand"])
        if (parent["id"] if parent else "builtin")!=r["base"]:
            raise Refused("Phiên nền đã thay đổi")
        b.db.execute("UPDATE skill SET stage='archived' WHERE brand=? AND stage='active'",(r["brand"],))
        b.db.execute("UPDATE skill SET stage='active',previous=base WHERE id=?",(key,))
        b.event(None,None,"skill_approved",{"skill":key},role="Owner")


def quarantine(b,key,reason):
    with b.transaction():
        row=b.one("SELECT * FROM skill WHERE id=? AND stage='active'",(key,))
        if not row or not reason.strip():
            raise Refused("Không có kỹ năng đang dùng hoặc thiếu lý do")
        b.db.execute("UPDATE skill SET stage='quarantined' WHERE id=?",(key,))
        b.db.execute("UPDATE skill SET stage='active' WHERE id=? AND stage='archived' AND brand=?",
                    (row["previous"],row["brand"]))
        b.event(None,None,"rollback",{"skill":key,"previous":row["previous"],"reason":reason},role="Researcher")
