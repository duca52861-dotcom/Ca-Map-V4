"""SQLite is the source of truth. A file lock fences live workers across queues."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import fcntl
import json
import os
import sqlite3
import time
import uuid

from .common import STATE, MIB, Refused, Wait, digest, dumps, sha


# Handlers cannot select their own role or approve their own media.
ROLES = {
    "brief": "Director", "direct": "Director", "choose": "Director",
    "index": "Editor", "search": "Editor", "inspect": "Editor", "voice": "Editor",
    "assemble": "Editor", "preview": "Editor", "repair": "Editor", "export": "Editor",
    "preflight": "Critic", "observe": "Critic", "listen": "Critic", "measure": "Critic",
    "audit": "Critic", "reject": "Critic",
    "research": "Researcher", "experiment": "Researcher",
}
VERIFY = {"Director": "Critic", "Editor": "Critic", "Critic": "Director", "Researcher": "Owner"}
ORDER = {"audit": 1, "observe": 1, "listen": 1, "measure": 1, "repair": 1, "reject": 1,
         "preflight": 1, "choose": 1, "export": 1, "research": 9, "experiment": 9}
ACTIVE = ("claimed", "running")
SCHEMA = """
CREATE TABLE IF NOT EXISTS project(
 id TEXT PRIMARY KEY, rev INTEGER NOT NULL, brief TEXT NOT NULL, paused INTEGER DEFAULT 0,
 last_turn REAL NOT NULL DEFAULT 0, aux INTEGER DEFAULT 0, kept INTEGER DEFAULT 0,
 observed INTEGER DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS task(
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project(id), rev INTEGER NOT NULL,
 branch TEXT NOT NULL, op TEXT NOT NULL, role TEXT NOT NULL, reviewer TEXT NOT NULL,
 payload TEXT NOT NULL, priority INTEGER, state TEXT NOT NULL, created REAL NOT NULL,
 token TEXT, until REAL, outcome TEXT, reason TEXT, rejected INTEGER DEFAULT 0,
 wake REAL DEFAULT 0, reserved INTEGER DEFAULT 0, attempt INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_turn ON task((1)) WHERE state IN ('claimed','running');
CREATE INDEX IF NOT EXISTS queue ON task(state,priority,project);
CREATE TABLE IF NOT EXISTS dependency(
 task TEXT NOT NULL REFERENCES task(id), parent TEXT NOT NULL REFERENCES task(id),
 PRIMARY KEY(task,parent));
CREATE TABLE IF NOT EXISTS event(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, project TEXT, rev INTEGER, task TEXT,
 role TEXT NOT NULL, kind TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS decision(
 project TEXT, rev INTEGER, artifact TEXT, task TEXT, path TEXT, verdict TEXT, details TEXT,
 PRIMARY KEY(project,rev,artifact,task));
CREATE TABLE IF NOT EXISTS repair_request(
 project TEXT, rev INTEGER, branch TEXT, source TEXT, cause TEXT,
 PRIMARY KEY(project,rev,branch,source));
CREATE TABLE IF NOT EXISTS budget(
 project TEXT, rev INTEGER, branch TEXT, cause TEXT, repairs INTEGER, layout INTEGER,
 PRIMARY KEY(project,rev,branch,cause));
"""


class Board:
    def __init__(self, root=STATE, *, clock=time.time, lock_path=None):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock_path = Path(lock_path or Path.home() / "Library/Caches/CaMap-V4/machine.lock")
        self.clock = clock
        self.db = sqlite3.connect(self.root / "queue.sqlite3", isolation_level=None, timeout=8)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;" + SCHEMA)
        self.fd = None

    def close(self):
        self.db.close()

    def one(self, sql, args=()):
        return self.db.execute(sql, args).fetchone()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    @contextmanager
    def machine(self):
        """Keep the lock in children too. A dead parent can't start overlapping work."""
        if self.fd is not None:
            raise Refused("Lượt lồng nhau")
        self.lock_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self.lock_path.open("a+") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Wait("Máy đang có nhiệm vụ Cá Mập", "wait_turn") from None
            # Descendant binaries may close inherited descriptors. If the supervisor
            # died, wait for its process group even after flock becomes available.
            f.seek(0)
            pgid=f.read().strip()
            if pgid:
                if not pgid.isdecimal() or int(pgid)<2:
                    raise Refused("Cần kiểm tra dấu lượt máy")
                try:
                    os.killpg(int(pgid),0)
                except ProcessLookupError:
                    f.truncate(0)
                except PermissionError:
                    raise Wait("Chưa xác nhận nhóm tiến trình trước đã thoát","wait_turn") from None
                else:
                    raise Wait("Đang chờ tiến trình trước nhả máy","wait_turn")
            self.fd = f.fileno()
            try:
                self.recover()
                yield
            finally:
                self.fd = None

    def track_group(self, pgid=None):
        if self.fd is None:
            raise Refused("Không có lượt máy")
        os.ftruncate(self.fd,0)
        if pgid is not None:
            os.write(self.fd,str(pgid).encode("ascii"))

    def event(self, p, rev, kind, data=None, task=None, role="Board"):
        self.db.execute("INSERT INTO event(at,project,rev,task,role,kind,data) VALUES(?,?,?,?,?,?,?)",
                        (self.clock(), p, rev, task, role, kind, dumps(data or {})))

    def project(self, p):
        row = self.one("SELECT * FROM project WHERE id=?", (p,))
        if not row:
            raise Refused("Không có dự án")
        return row

    def create(self, brief, *, reuse=False):
        p = uuid.uuid4().hex
        with self.transaction():
            if reuse and brief.get("mode")=="production":
                # These two fields describe the implementation at creation. Reopening
                # keeps the old project and receipts intact, including its tool versions.
                def identity(cfg):
                    return {k:v for k,v in cfg.items() if k not in ("direction_format","catalog_revision")}
                source=identity(brief)
                for row in self.db.execute("SELECT id,brief FROM project WHERE json_extract(brief,'$.name')=? ORDER BY created DESC",
                                           (brief["name"],)):
                    if identity(json.loads(row["brief"]))==source:
                        return row["id"]
            self.db.execute("INSERT INTO project(id,rev,brief,created) VALUES(?,1,?,?)",
                            (p, dumps(brief), self.clock()))
            self.event(p, 1, "created", brief, role="Owner")
        return p

    def revise(self, p, expected, brief):
        with self.transaction():
            if self.project(p)["rev"] != expected:
                raise Refused("Yêu cầu đã đổi")
            self.db.execute("UPDATE project SET rev=rev+1,brief=? WHERE id=?", (dumps(brief), p))
            self.db.execute("UPDATE task SET state='revoked',token=NULL WHERE project=? AND rev=? "
                            "AND state NOT IN ('closed','blocked','revoked')", (p, expected))
            self.event(p, expected + 1, "revised", brief, role="Owner")

    def pause(self, p, paused=True):
        with self.transaction():
            rev = self.project(p)["rev"]
            self.db.execute("UPDATE project SET paused=? WHERE id=?", (int(paused), p))
            if paused:
                self.db.execute("UPDATE task SET token=NULL,state='paused' WHERE project=? AND rev=? "
                                "AND state IN ('claimed','running')", (p, rev))
            else:
                self.db.execute("UPDATE task SET state='ready',wake=0,rejected=0 WHERE project=? AND rev=? "
                                "AND state IN ('paused','wait_ram','wait_disk','wait_idle','wait_model')", (p, rev))
            self.event(p, rev, "pause" if paused else "resume", role="Owner")

    def retry_failed(self, p, key):
        # Explicit recovery for an interrupted tool only. No change to Critic verdicts.
        with self.machine(), self.transaction():
            t=self.task(key)
            if (not t or t["state"]!="blocked" or t["project"]!=p or t["rev"]!=self.project(p)["rev"]
                or t["op"] in ("brief","direct","choose") or not (t["reason"] or "").startswith(
                    ("Chưa nhả hết tiến trình","Hết thời gian tác vụ","Tiến trình dừng ("))):
                raise Refused("Chỉ thử lại tác vụ gặp lỗi tiến trình trên đúng phiên bản")
            self.db.execute("UPDATE task SET state='ready',wake=0 WHERE id=?",(key,))
            self.event(p,t["rev"],"retry_tool",dict(reason=t["reason"]),key,"Board")

    def enqueue(self, p, rev, op, payload, *, branch="main", parents=()):
        if op not in ROLES:
            raise Refused("Nhiệm vụ chưa được phép")
        deps = sorted(set(parents))
        key = digest([p, rev, branch, op, payload, deps])
        role = ROLES[op]
        # Avoid acquiring a writer lock or performing an INSERT on every idle poll.
        if self.one("SELECT 1 FROM task t JOIN project p ON t.project=p.id AND t.rev=p.rev WHERE t.id=?",(key,)):
            return key
        with self.transaction():
            if self.project(p)["rev"] != rev:
                raise Refused("Phiên bản cũ")
            for parent in deps:
                if not self.one("SELECT 1 FROM task WHERE project=? AND rev=? AND id=?", (p,rev,parent)):
                    raise Refused("Sai phụ thuộc")
            cfg=json.loads(self.project(p)["brief"])
            priority=9 if cfg.get("study") else 8 if cfg.get("evaluation") else ORDER.get(op,2)
            cur = self.db.execute("""INSERT INTO task(id,project,rev,branch,op,role,reviewer,payload,
                priority,state,created) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                (key,p,rev,branch,op,role,VERIFY[role],dumps(payload),priority,
                 "pending" if deps else "ready", self.clock()))
            if cur.rowcount:
                self.db.executemany("INSERT INTO dependency VALUES(?,?)", [(key,d) for d in deps])
                self.event(p,rev,"queued",dict(op=op,branch=branch),key,role)
                # Only deterministic, content-addressed Editor inputs may cross revisions.
                # Decisions, renders, inspections of a final MP4 and approvals never do.
                if rev>1 and op in ("voice","index","search","inspect"):
                    prior=self.one("SELECT id,outcome FROM task WHERE project=? AND rev<? AND op=? "
                                   "AND payload=? AND state='closed' ORDER BY rev DESC LIMIT 1",
                                   (p,rev,op,dumps(payload)))
                    if prior and all(self.task(d)["state"]=="closed" for d in deps):
                        saved=json.loads(prior["outcome"])
                        files=saved.get("files",[])
                        source=payload.get("source")
                        ok=not source or (Path(source).is_file() and sha(source)==payload.get("sha256"))
                        if op=="voice":
                            ok=bool(files and saved.get("key")==payload.get("key"))
                        if ok and all(Path(f["path"]).is_file() and sha(f["path"])==f["sha256"] for f in files):
                            saved.pop("metrics",None)
                            saved["reused"]=prior["id"]
                            self.db.execute("UPDATE task SET state='closed',outcome=? WHERE id=?",(dumps(saved),key))
                            self.event(p,rev,"reused",{"from":prior["id"]},key,role)
        return key

    def recover(self):
        if self.fd is None:
            raise Refused("Chưa nắm lượt máy")
        with self.transaction():
            for t in self.db.execute("SELECT * FROM task WHERE state IN ('running','claimed') OR reserved>0").fetchall():
                # A dead process cannot report the last chunk. Charge its full reservation.
                state = "ready" if t["state"] in ACTIVE else t["state"]
                self.db.execute("UPDATE project SET aux=aux+? WHERE id=?", (t["reserved"],t["project"]))
                self.db.execute("UPDATE task SET state=?,token=NULL,until=NULL,reserved=0 WHERE id=?", (state,t["id"]))
                self.event(t["project"],t["rev"],"recovered",{"charged_estimate":t["reserved"]},t["id"])

    def claim(self, ttl=45, *, permit=None):
        if not self.fd:
            raise Refused("Cần lấy lượt máy trước")
        now = self.clock()
        with self.transaction():
            if self.one("SELECT 1 FROM task WHERE state IN ('claimed','running')"):
                raise Refused("Chưa nhả lượt trước")
            self.db.execute("""UPDATE task SET state='ready' WHERE state='pending' AND NOT EXISTS
                (SELECT 1 FROM dependency d JOIN task a ON a.id=d.parent WHERE d.task=task.id AND a.state!='closed')""")
            candidates = self.db.execute("""SELECT t.* FROM task t JOIN project p ON p.id=t.project AND t.rev=p.rev
                WHERE p.paused=0 AND (t.state='ready' OR (t.state IN ('wait_ram','wait_disk','wait_idle')
                AND t.wake>0 AND t.wake<=?))
                ORDER BY t.priority,p.last_turn,t.created,t.rowid""", (now,))
            t=next((row for row in candidates if permit is None or permit(row)),None)
            candidates.close()
            if not t:
                return None
            token = uuid.uuid4().hex
            self.db.execute("UPDATE project SET last_turn=? WHERE id=?", (now,t["project"]))
            self.db.execute("UPDATE task SET state='claimed',token=?,until=?,reason=NULL,wake=0,attempt=attempt+1 WHERE id=?",
                            (token,now+ttl,t["id"]))
            self.event(t["project"],t["rev"],"claimed",{"attempt": t["attempt"]+1},t["id"],t["role"])
            return self.task(t["id"])

    def task(self, key):
        return self.one("SELECT * FROM task WHERE id=?", (key,))

    def valid(self, t):
        return bool(self.fd and self.one("""SELECT 1 FROM task t JOIN project p ON t.project=p.id
            AND t.rev=p.rev WHERE t.id=? AND t.token=? AND t.state IN ('claimed','running')
            AND t.until>? AND p.paused=0""", (t["id"],t["token"],self.clock())))

    def fence(self, t):
        if not self.valid(t):
            raise Refused("Phiếu hết hạn hoặc đã bị thu hồi")

    def start(self, t, estimate=0, ttl=300):
        with self.transaction():
            self.fence(t)
            if self.task(t["id"])["state"] != "claimed" or estimate<0:
                raise Refused("Sai trạng thái hoặc dự trù")
            self.db.execute("UPDATE task SET state='running',reserved=?,until=? WHERE id=?",
                            (estimate, self.clock()+ttl,t["id"]))
            self.event(t["project"],t["rev"],"running",{"reserved":estimate},t["id"],t["role"])

    def finish(self, t, outcome, *, state="closed", reason="", aux=0, observed=0, kept=0, retry=0):
        if state not in ("closed","blocked","wait_ram","wait_disk","wait_idle","wait_model","await_review","ready"):
            raise Refused("Trạng thái không hợp lệ")
        if min(aux,observed,kept)<0:
            raise Refused("Không được hoàn lại byte đã ghi")
        with self.transaction():
            self.fence(t)
            p = t["project"]
            n = t["rejected"]
            if reason=="hebrus_admission":
                n += 1
                retry = (15,60)[n-1] if n<=2 else 0
                state = "wait_ram"
            if state == "closed" and self.task(t["id"])["state"]!="running":
                raise Refused("Chưa thực hiện")
            self.db.execute("UPDATE project SET aux=aux+?,observed=observed+?,kept=kept+? WHERE id=?",
                            (aux,observed,kept,p))
            self.db.execute("""UPDATE task SET state=?,reason=?,token=NULL,until=NULL,outcome=?,
                reserved=0,rejected=?,wake=? WHERE id=?""",
                (state,reason,dumps(outcome),n,self.clock()+retry if retry else 0,t["id"]))
            self.event(p,t["rev"],state,dict(reason=reason,aux=aux,observed=observed,kept=kept,
                       retry=retry,signature=digest(outcome),metrics=outcome.get("metrics",{})),t["id"],t["role"])

    def allow_repair(self, p, rev, branch, cause, *, layout=False, request=None):
        with self.transaction():
            if self.project(p)["rev"]!=rev:
                raise Refused("Bản cũ")
            key = (p,rev,branch)
            if request is not None:
                cur=self.db.execute("INSERT OR IGNORE INTO repair_request VALUES(?,?,?,?,?)",(*key,request,cause))
                if not cur.rowcount:
                    return
            counts = self.one("""SELECT coalesce(sum(repairs),0),coalesce(sum(layout),0),
                coalesce(sum(CASE WHEN cause=? THEN repairs END),0)
                FROM budget WHERE project=? AND rev=? AND branch=?""", (cause,*key))
            if counts[0]>=4 or (layout and counts[1]>=1) or counts[2]>=2:
                raise Refused("Hết lượt sửa, cần xem bằng chứng")
            self.db.execute("""INSERT INTO budget VALUES(?,?,?,?,1,?) ON CONFLICT DO UPDATE SET
                repairs=repairs+1,layout=layout+excluded.layout""", (*key,cause,int(layout)))
            self.event(p,rev,"repair_budget",{"cause":cause,"branch":branch,"layout":layout},role="Director")

    def history(self,p):
        return [dict(x) for x in self.db.execute("SELECT * FROM event WHERE project=? ORDER BY seq",(p,))]
