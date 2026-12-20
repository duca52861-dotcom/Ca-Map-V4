"""Source-referenced edits, real speech durations and per-line cache identities."""
from __future__ import annotations

import json
import math
import sys
import wave
from pathlib import Path

from .common import MIB, ROOT, RUNTIME, Refused, Wait, digest, dumps, read, sha
from .governor import Load
from .timeline import preflight, voice_key, FPS
from .worker import Job


def voice_job(brief,q,tmp):
    if q["line"] not in brief["lines"]:
        raise Refused("Chưa có câu duyệt")
    engine=RUNTIME/"models/vietnamese"
    python=engine/"runtime/bin/python"
    script=RUNTIME/"scripts/vi_voice_worker.py"
    if not python.is_file() or not script.is_file():
        raise Wait("Chưa có VieNeu, không tự đổi giọng","wait_model")
    if brief["engine_version"]!=voice_revision():
        raise Refused("Phiên bản giọng thay đổi")
    text=brief["lines"][q["line"]]["text"]
    key=voice_key(brief,text)
    if q["key"]!=key:
        raise Refused("Câu đã đổi")
    f=tmp/(key+".wav")
    req=dict(text=text,voice=brief["voice"].split(" · ")[0],scale=brief.get("speed",1),
             variation=.333,path=str(f))
    def decode(out):
        if out.strip()!=b"OK":
            raise Refused("VieNeu chưa tạo được tiếng")
        with wave.open(str(f)) as audio:
            samples=audio.getnframes()
            rate=audio.getframerate()
            if samples==0 or rate<=0:
                raise Refused("Không đo được giọng")
        return dict(key=key,frames=math.ceil(samples*FPS/rate),rate=rate,samples=samples,sha256=sha(f))
    return Job([python,"-B","-s","-u",script],Load(1.25,"edit",write=2*MIB),
               stdin=(dumps(req)+"\n").encode(),cwd=RUNTIME),decode


def voice_revision():
    return digest([sha(RUNTIME/"scripts/vi_voice_worker.py"),sha(RUNTIME/"models/vietnamese/model-manifest.json")])


def voice_requests(b,p,brief,rev):
    todo={}
    for line,item in brief["lines"].items():
        key=voice_key(brief,item["text"])
        if key not in todo:
            todo[key]=b.enqueue(p,rev,"voice",dict(line=line,key=key))
    return todo


def voices_from(tasks):
    by_key={}
    for t in tasks:
        if t["op"]!="voice" or t["state"]!="closed":
            continue
        d=json.loads(t["outcome"])
        f=next((r for r in d["files"] if r["sha256"]==d["sha256"]),None)
        if not f or not Path(f["path"]).is_file() or sha(f["path"])!=d["sha256"]:
            raise Refused("Tệp giọng đã đổi")
        by_key[d["key"]]=dict(key=d["key"],path=f["path"],frames=d["frames"],sha256=d["sha256"])
    return by_key


def render_job(t,brief,q,tmp,*,board=None):
    edl=q["edl"]
    issues=preflight(brief,edl)
    if issues:
        raise Refused("Không thể dựng khi còn lỗi "+dumps(issues[:2]))
    final=t["op"]=="export"
    if final and (brief.get("mode")!="production" or q.get("approval")!=digest(edl)):
        raise Refused("Chưa có lựa chọn hợp lệ của Director")
    req=dict(edl=edl,brief=brief,final=final,target=str(tmp))
    mode="deep" if final else "edit"
    estimate=(96 if final else 22)*MIB*brief["frames"]//(FPS*15)
    if not final and board is not None and board.project(t["project"])["aux"]+2*estimate<768*MIB:
        from .segments import previous
        req["segments"]=previous(board,t["project"])
        estimate*=2
    return Job([sys.executable,"-B","-m","camap.render"],Load(1.25,mode,write=estimate),
               timeout=360,stdin=dumps(req).encode(),cwd=ROOT),json.loads
