"""Single process-group executor. Only trusted local handlers can build argv."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import signal
import subprocess as sp
import time

from .board import Board
from .common import Refused, Wait, dumps, sha, MIB
from .governor import Mac, Governor, Load, process_group, cold_denial


@dataclass
class Job:
    argv: list
    load: Load
    timeout: float = 240
    stdin: bytes | None = None
    cwd: Path | None = None


def terminate(proc):
    # Only signal our own child session. Never signal another application.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=1.5)
    except sp.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=2)
    # The adapter and its children receive TERM as one session. A grandchild
    # may already be exiting when the direct child is reaped. Give the OS time
    # to remove it before escalating. The caller checks the entire group again.
    expiry=time.monotonic()+.6
    while process_group(proc.pid) and time.monotonic()<expiry:
        time.sleep(.04)
    if process_group(proc.pid):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError,PermissionError):
            # macOS can report EPERM for a group containing only an exiting child.
            # No new lease can be granted while any member still exists.
            pass


class Worker:
    poll_interval=.4

    def __init__(self, board: Board, *, mac=None, foreground=False, background=False):
        self.board = board
        self.mac = mac or Mac(board.root)
        self.guard = Governor()
        self.foreground = foreground
        self.background = background
        self.stop = False
        self.external_stop = None
        self.last_signal = None
        self.deferred = {}
        from .storage import Reservations
        self.storage=Reservations(board.root)

    def sample(self,pids=()):
        return self.guard.observe(self.mac.sample(pids))

    def ready(self, load, used=0):
        return self.guard.check(self.sample(),load,starting=True,used=used,
                                foreground=self.foreground,background=self.background)

    def _controlled(self, t, job, metrics):
        start = time.monotonic()
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        sent = job.stdin
        proc = sp.Popen(job.argv, cwd=job.cwd, start_new_session=True,
                        pass_fds=(self.board.fd,), env=env, stdout=sp.PIPE,stderr=sp.PIPE,
                        stdin=sp.PIPE if sent is not None else sp.DEVNULL)
        totals = {}
        last_seq = start
        metrics.update(peak_group=0,peak_swap_growth=0,observed_writes=0,observed_reads=0)
        try:
            self.board.track_group(proc.pid)
            try:
                os.setpriority(os.PRIO_PROCESS,proc.pid,8)
            except ProcessLookupError:
                pass
            while True:
                self.board.fence(t)
                now = time.monotonic()
                if self.stop or (self.external_stop and self.external_stop.is_set()):
                    raise Wait("Người dùng dừng", "ready")
                if now-start > job.timeout:
                    raise Refused("Hết thời gian tác vụ")
                # A silent prefill is normal. Monitor process liveness, not token arrival.
                if now-last_seq >= 30:
                    raise Wait("Mất tín hiệu giám sát", "wait_idle")
                if job.load.research and self.board.one("""SELECT 1 FROM task t JOIN project p
                     ON p.id=t.project WHERE t.state='ready' AND t.priority<9 AND p.paused=0"""):
                    raise Wait("Nhường lượt cho dự án", "ready")
                pids=process_group(proc.pid)
                sample=self.sample(pids)
                for pid in pids:
                    _,rd,wr=self.mac.usage(pid)
                    old=totals.get(pid,(0,0))
                    totals[pid]=(max(rd,old[0]),max(wr,old[1]))
                metrics.update(peak_group=max(metrics["peak_group"],sample.group),
                               peak_swap_growth=max(metrics["peak_swap_growth"],self.guard.swap_growth(sample)),
                               observed_writes=sum(v[1] for v in totals.values()),
                               observed_reads=sum(v[0] for v in totals.values()))
                metrics.update(pressure=sample.pressure,thermal=sample.thermal,available=sample.available)
                self.guard.check(sample,job.load,foreground=self.foreground,background=self.background)
                self.last_signal=last_seq=now
                try:
                    out,err=proc.communicate(sent, timeout=self.poll_interval)
                    break
                except sp.TimeoutExpired:
                    sent=None
        finally:
            if proc.poll() is None or process_group(proc.pid):
                terminate(proc)
            for stream in (proc.stdout,proc.stdin,proc.stderr):
                if stream:
                    stream.close()
            metrics["wall_s"]=round(time.monotonic()-start,3)
            remaining=process_group(proc.pid)
            until=time.monotonic()+1.5
            while remaining and time.monotonic()<until:
                time.sleep(.06)
                remaining=process_group(proc.pid)
            if remaining:
                raise Refused("Chưa nhả hết tiến trình")
            self.board.track_group()
        self.board.fence(t)
        stderr = err.decode(errors="replace")
        if cold_denial(proc.returncode,stderr):
            raise Wait("hebrus_admission")
        if proc.returncode:
            raise Refused(f"Tiến trình dừng ({proc.returncode}) {stderr[-480:]}")
        last=self.sample()
        self.guard.check(last,job.load,foreground=self.foreground,background=self.background)
        return out

    def may_retry(self,t):
        # Pending admission checks are pure, in-memory checks. Repeated samples
        # with the same failure must not rewrite the lease or WAL every second.
        load=self.deferred.get(t["id"])
        if not load or t["state"]=="ready" or not self.guard.samples:
            return True
        s=self.guard.samples[-1]
        if time.monotonic()-s.at>2:
            return True
        try:
            self.guard.check(s,load,starting=True,foreground=self.foreground,
                             background=self.background,used=self.board.project(t["project"])["aux"])
        except Wait as deferred:
            return deferred.state!=t["state"] or str(deferred)!=t["reason"]
        return True

    def tick(self, handler):
        """One bounded turn. Dependencies and any new tasks are reevaluated next turn."""
        b=self.board
        with b.machine():
            t=b.claim(permit=self.may_retry)
            if t is None:
                return None
            p=t["project"]
            root=b.root/p/str(t["rev"])/t["id"]
            root.mkdir(parents=True,exist_ok=True,mode=0o700)
            tmp=root/(t["token"]+".partial")
            tmp.mkdir(mode=0o700)
            metrics={}
            state, reason, retry = "closed","",0
            outcome={}
            job=None
            self.deferred.pop(t["id"],None)
            try:
                brief=json.loads(b.project(p)["brief"])
                payload=json.loads(t["payload"])
                job,decode = handler(t,brief,payload,tmp)
                if brief.get("study"):
                    from dataclasses import replace
                    job.load=replace(job.load,mode="deep",research=True)
                policy=self.ready(job.load,b.project(p)["aux"])
                if policy=="minimal" or policy=="mandatory_overage":
                    metrics["required_write_reason"]="Cần "+t["op"]+" để dựng hoặc kiểm đúng bản theo yêu cầu"
                metrics.update(disk_policy=policy,reserved=job.load.write)
                if policy=="skip_optional":
                    raise Wait("Hoãn ghi phụ", "wait_disk")
                self.storage.reserve(t["op"],job.load.write)
                b.start(t,job.load.write,ttl=job.timeout+45)
                if t["op"] in ("brief","direct","choose") and job.stdin:
                    # The CLI consumes and unlinks its prompt inside the isolated adapter.
                    metrics["prompt_budget"]=len(json.loads(job.stdin)["prompt"].encode("utf8"))
                try:
                    result=self._controlled(t,job,metrics)
                finally:
                    if t["op"] in ("brief","direct","choose"):
                        (tmp/"ask.txt").unlink(missing_ok=True)
                b.fence(t)
                outcome=decode(result)
                if not isinstance(outcome,dict):
                    raise Refused("Kết quả thiếu chứng cứ")
                for f in tmp.iterdir():
                    if f.is_symlink() or not f.is_file():
                        raise Refused("Không chấp nhận đường dẫn ngoài phiếu")
                b.fence(t)
                # Immutable per-attempt directories. Only the committed DB reference is public.
                if any(tmp.iterdir()):
                    final=tmp.with_suffix("")
                    tmp.rename(final)
                    tmp=final
                    outcome["files"]=[dict(path=str(f),sha256=sha(f),bytes=f.stat().st_size)
                                      for f in sorted(tmp.iterdir())]
            except Wait as e:
                state,reason,retry=e.state,str(e),e.retry
                if job and retry and not metrics.get("wall_s"):
                    self.deferred[t["id"]]=job.load
            except (Refused,ValueError,TypeError,OSError,KeyError,sp.SubprocessError) as e:
                state,reason="blocked",str(e)[:900]
            finally:
                amount=sum(f.stat().st_size for f in tmp.iterdir() if f.is_file() and not f.is_symlink())
                if not (tmp/"ask.txt").exists():
                    amount+=metrics.get("prompt_budget",0)
                if not any(tmp.iterdir()):
                    tmp.rmdir()
            if not b.valid(t):
                # Revocation cannot authorize a result. Reconcile the old attempt under
                # the machine lock even if the user changed the project mid-render.
                with b.transaction():
                    mark=b.task(t["id"])
                    if mark["token"]==t["token"] or mark["state"] in ("revoked","paused","ready"):
                        b.db.execute("UPDATE task SET reserved=0,token=NULL,until=NULL,state=CASE "
                                     "WHEN state IN ('claimed','running') THEN 'ready' ELSE state END WHERE id=?", (t["id"],))
                        b.db.execute("UPDATE project SET aux=aux+?,observed=observed+? WHERE id=?",
                                     (amount,metrics.get("observed_writes",0),p))
                        b.event(p,t["rev"],"discarded",{"aux":amount},t["id"])
                return {"state":"discarded","id":t["id"]}
            outcome["metrics"]=metrics
            kept=(sum(f["bytes"] for f in outcome.get("files",[])
                      if Path(f["path"]).name in ("master.mp4","edit.json"))
                  if state=="closed" and t["op"]=="export" else 0)
            b.finish(t,outcome,state=state,reason=reason,aux=amount-kept,kept=kept,
                     observed=metrics.get("observed_writes",0),retry=retry)
            return dict(id=t["id"],role=t["role"],op=t["op"],state=state,reason=reason,metrics=metrics)
