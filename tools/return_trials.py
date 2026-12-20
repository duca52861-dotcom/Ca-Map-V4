"""Exercise real process groups using a synthetic return event. Keep all safety limits active."""
import json
import math
from dataclasses import replace
from pathlib import Path
import subprocess as sp
import sys
import time
from camap.board import Board
from camap.common import STATE,ROOT,GIB,Wait,Refused,dumps
from camap.decisions import payload,output
from camap.pipeline import handlers
from camap.worker import Worker

MODES={"voice":"voice","render":"preview","vision":"inspect","director":"brief"}


class ReturnWorker(Worker):
    poll_interval=.12

    def arm(self,delay,mode=None):
        self.mode=mode
        self.marker=None
        self.phase=None
        self.trigger=None
        self.began=None
        self.foreground=True
        self.delay=delay

    def build(self,t,brief,q,tmp):
        job,decode=handlers(self.board)(t,brief,q,tmp)
        if self.mode in ("vision","voice"):
            self.marker=tmp/"experiment-start"
            job.argv=[job.argv[0],"-s","-B","-u",ROOT/"tools/phase_entry.py",self.marker,self.mode,job.argv[-1]]
        return job,decode

    def in_phase(self,pids):
        if self.marker:
            return self.marker.exists()
        name="hebrus" if self.mode=="director" else "ffmpeg"
        result=sp.run(["/bin/ps","-p",",".join(map(str,pids)),"-o","comm="],
                      text=True,capture_output=True,timeout=1)
        if not any(Path(x.strip()).name==name for x in result.stdout.splitlines()):
            return False
        if self.mode=="director":
            return sum(self.mac.usage(p)[0] for p in pids)>.25*GIB
        return True

    def sample(self,pids=()):
        obs=super().sample(pids)
        if not pids or self.trigger is not None or not self.in_phase(pids):
            return obs
        if self.began is None:
            self.began=obs.at
        if obs.at-self.began>=self.delay:
            self.phase=obs.group
            self.trigger=time.monotonic()
            self.foreground=False
            return replace(obs,idle=0)
        return obs


def run(name,seconds):
    source=Board()
    project=source.project(name)
    data=json.loads(project["brief"])
    tasks=source.db.execute("SELECT * FROM task WHERE project=? AND rev=? AND state='closed' ORDER BY created",
                            (name,project["rev"])).fetchall()
    seeds={key:next(payload(t) for t in tasks if t["op"]==op and (key!="vision" or "images" in payload(t)))
           for key,op in MODES.items()}
    source.close()
    root=STATE/"return-tests"
    b=Board(root)
    worker=ReturnWorker(b,foreground=True)
    worker.arm(1)
    deadline=time.monotonic()+seconds
    dest=root/"phase.json"
    rows=json.loads(dest.read_text())["samples"] if dest.exists() else []
    def save():
        good=[r for r in rows if r["verified"]]
        def p95(k):
            return sorted(r[k] for r in good)[math.ceil(len(good)*.95)-1] if good else None
        result={"samples":rows,"verified":len(good),"p95_group_exit_s":p95("group_exit_s"),
                "p95_idle_s":p95("idle_s"),"input":"simulated idle event with actual local processes",
                "all_stages":all(sum(r["mode"]==k for r in good)>=5 for k in MODES)}
        tmp=root/"return.tmp"
        tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
        tmp.replace(dest)
    try:
        while time.monotonic()<deadline:
            ready=[]
            for mode in MODES:
                n=sum(r["mode"]==mode and r["verified"] for r in rows)
                if n>=5:
                    continue
                ready.append((n,mode))
            if not ready:
                break
            worker.sample()
            if worker.guard.normal_since is None or time.monotonic()-worker.guard.normal_since<60:
                time.sleep(.75)
                continue
            ran=False
            for n,mode in ready:
                q=seeds[mode]
                # No seeds are executed on the production board. No experiment can approve media.
                current=worker.sample()
                if mode=="vision" and current.available<6.6*GIB or mode=="director" and current.available<6*GIB:
                    continue
                if current.available<2.75*GIB or not current.ac:
                    break
                # Do not allocate a diagnostic project while the production queue
                # holds the machine lease. The worker claims it again at launch.
                try:
                    with b.machine():
                        pass
                except Wait:
                    break
                p=b.create(dict(data,scope="diagnostics",mode="return_test"))
                key=b.enqueue(p,1,MODES[mode],q)
                worker.arm([0,.04,.08,.12,.16][n],mode)
                try:
                    result=worker.tick(worker.build)
                except Wait:
                    result=None
                released=time.monotonic()
                b.pause(p)
                if not result or result["id"]!=key or not worker.trigger:
                    if result and result.get("state")=="blocked":
                        raise Refused(result["reason"])
                    if result and result.get("state")=="closed":
                        raise Refused("Lỡ giai đoạn kích hoạt "+mode)
                    continue
                group_exit=round(released-worker.trigger,4)
                s=worker.sample()
                while s.group>.5*GIB and time.monotonic()-worker.trigger<15:
                    time.sleep(.25)
                    s=worker.sample()
                idle=round(time.monotonic()-worker.trigger,4)
                ok=result["state"]=="wait_idle" and result["reason"]=="Đang dùng máy" and s.group<=.5*GIB
                row=dict(mode=mode,project=p,task=key,verified=ok,group_exit_s=group_exit,
                         idle_s=idle,observed_footprint=s.group,metrics=result.get("metrics"),
                         state=result["state"],delay=worker.delay,footprint_at_detection=worker.phase,
                         phase={"vision":"mlx_vlm.generate","director":"hebrus > 256 MiB",
                                "voice":"vieneu.infer","render":"ffmpeg"}[mode],reason=result["reason"])
                rows.append(row)
                print(dumps(row),flush=True)
                save()
                ran=True
                if not ok:
                    raise Refused("Chưa xác nhận dừng an toàn")
                break
            if not ran:
                time.sleep(.9)
    finally:
        save()
        b.close()


if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]))
