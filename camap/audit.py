"""Blind observation / evidence comparison for both legacy and new deliverables."""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

from .common import BASELINE, ROOT, RUNTIME, MIB, Refused, Wait, digest, dumps, read, sha
from .governor import Load
from .worker import Job

SKIN = {
    "A": "a fingertip visibly spreading liquid on skin",
    "B": "liquid coming out of a pipette onto a wrist",
    "C": "the glass pipette has cleared the open bottle rim",
    "D": "a hand holding the rectangular carton by itself",
    "E": "bottle and wrist together with no rubbing movement",
    "F": "a bottle on display with a package",
    "G": "drop falling back into the bottle, not onto skin",
}
AUTO = {
    "A": "a corner of a snow-covered windshield sheet being lifted",
    "B": "cover being unfolded or spread onto a windshield",
    "C": "a side mirror being wrapped with its cover",
    "D": "a folded cover being stowed in a car trunk",
    "E": "a person scraping ice or snow from a windshield",
    "F": "a car parked with protection already fitted",
    "G": "people shaking snow off a windshield sheet in front of a car",
    "H": "an edge of the windshield cover secured inside a car door",
}
DOMAINS = {"skin": SKIN,"auto": AUTO}


def evidence_prompt(classes):
    if classes==SKIN:
        # Calibrated small vocabularies. Ask a second neutral question only when the
        # first family is absent. Neither family contains a hint about this specific clip.
        return ["Six chronological frames of the same shot, left to right. Ignore printed text. "
                "What action is directly visible? A: a fingertip spreads liquid on a wrist or forearm. "
                "B: a pipette dispenses liquid onto a wrist or forearm. "
                "C: a glass pipette is lifted clear of the open bottle rim. "
                "D: the hand holds a rectangular carton alone, without the matching bottle in hand. "
                "X: none of those actions is visible. Do not guess missing steps. Reply with only A, B, C, D or X.",
                "Six frames from left to right. Identify the visible subjects. Ignore letters. "
                "E: a bottle is held next to a bare wrist showing the skin. "
                "F: both the bottle and its matching rectangular box are on display. "
                "G: a droplet falls from a pipette into an open bottle. "
                "X: none or unclear. Reply with only E, F, G or X."]
    return ("Six chronological frames from one video, left to right. Ignore all subtitles and "
            "printed words. Identify only actions actually seen. No inferred steps. "
            + " ".join(k+": "+v+"." for k,v in classes.items())
            + " X: none or uncertain. Return one letter only.")


def disambiguate(classes):
    """A fresh comparison of lookalikes. Same prompt for every row, no expected answer."""
    if classes!=SKIN:
        return evidence_prompt(classes)
    return ("Study six images from left to right. Ignore printed words and subtitles. What is directly "
            "visible in MOST frames? A: finger rubbing the inner wrist. "
            "B: glass dropper tip over a bare wrist dispensing liquid, no bottle in the hand. "
            "C: glass pipette being removed from an open bottle. "
            "D: hand holding only a cardboard box. "
            "E: hand showing a full bottle beside the bare forearm or wrist. "
            "F: both the skincare box and bottle together. "
            "G: a visible droplet falling into the open bottle. "
            "X: anything else including shadows, still life of a single bottle or unsure. "
            "Reply with just one letter A, B, C, D, E, F, G or X.")


def legacy_evidence():
    folder=BASELINE/"research/Ca-Map-Agent-V4/kiem-tra/ban-xuat"
    saved=read(folder/"vlm4.json")
    if saved["model"]!="mlx-community/Qwen3.5-4B-4bit":
        raise Refused("Sai model trong kho đối chứng")
    checks={line[66:]:line[:64] for line in (BASELINE/"CHECKPOINT.sha256").read_text().splitlines()}
    if sha(folder/"vlm4.json")!=checks[str((folder/"vlm4.json").relative_to(BASELINE))]:
        raise Refused("Kết quả đối chứng đã đổi")
    rows={}
    # Only A and B have matching ontology in this older vision prompt.
    for r in saved["rows"]:
        code=r["raw"].strip()
        if code in ("A","B") and sha(folder/(r["key"]+".jpg"))==r["sha256"]:
            rows[r["sha256"]]=dict(code=code,origin="verified_3.1_strip",
                model=saved["model"],revision=saved["revision"],prompt=digest(saved["prompt"]))
    return rows


def fixture(name):
    if name=="tea":
        video=BASELINE/"exports/Ca-Map-3.1/multi.mp4"
        timeline=video.with_suffix(".json")
        domain="skin"
        expected={2:"D",3:"C",4:"A"}
        extra=[[10.75,11.75]]
    elif name=="cover":
        p=BASELINE/"legacy/cover"
        video=p/"video.mp4"
        timeline=p/"timeline.json"
        domain="auto"
        expected={1:"A",2:"B",3:"C",4:"D"}
        extra=[]
    else:
        raise ValueError(name)
    data=read(timeline)
    cues=[]
    for row in data["speech"]["rows"]:
        n=row["number"]
        if n in expected:
            cues.append(dict(text=data["scenes"][n-1]["text"],start=row["start"],
                             end=row["end"],action=expected[n]))
    return dict(name=name,domain=domain,source=str(video),sha256=sha(video),timeline=sha(timeline),
                cues=cues,extra=extra,mode="shadow",scope="legacy")


def schedule(b, brief):
    p=b.create(brief)
    spans=[[c["start"],c["end"]] for c in brief["cues"]]+brief["extra"]
    payload={k:brief[k] for k in ("source","sha256")}
    b.enqueue(p,1,"measure",dict(payload,ranges=spans))
    b.enqueue(p,1,"listen",payload)
    return p


def handler(t,brief,q,tmp):
    op=t["op"]
    if op in ("listen","measure"):
        if op=="listen" and not (RUNTIME/"models/ggml-small-q5_1.bin").is_file():
            raise Wait("Cần Whisper small q5_1","wait_model")
        return Job([sys.executable,"-B","-m","camap.inspect_media"],
                   Load(1.05 if op=="listen" else .6,"light",write=2*MIB),cwd=ROOT,
                   stdin=dumps(dict(q,target=str(tmp),op=op)).encode()),json.loads
    if op=="observe":
        return vision_job(q)
    raise Refused("Chưa có công cụ cho phiếu")


def vision_job(q):
    python=RUNTIME/".vlm/bin/python"
    if not python.is_file() or not (RUNTIME/"models/vlm4/model.safetensors").is_file():
        raise Wait("Cần Qwen 4B MLX", "wait_model")
    if not 1<=len(q["images"])<=4:
        raise Refused("Cần từ một đến bốn dải hình")
    return Job([python,"-B","-m","camap.vision"],Load(5.1,"edit"),cwd=ROOT,
               stdin=dumps(q).encode()),json.loads


def audit_report(b,p,*,queue_vision=False):
    project=b.project(p)
    rev=project["rev"]
    brief=json.loads(project["brief"])
    tasks=b.db.execute("SELECT * FROM task WHERE project=? AND rev=? ORDER BY created",(p,rev)).fetchall()
    media=None
    audio=None
    seen={}
    for t in tasks:
        if t["state"]!="closed":
            continue
        data=json.loads(t["outcome"])
        if t["op"]=="measure" and data.get("artifact")==brief["sha256"]:
            media=data
        if t["op"]=="listen" and data.get("artifact")==brief["sha256"]:
            audio=data
        if t["op"]=="observe":
            seen.update(data["seen"])
    report=dict(project=p,rev=rev,artifact=brief["sha256"],status="unknown",issues=[],observations=[],
                audio=audio and audio["heard"],tasks=[(t["op"],t["state"],t["reason"]) for t in tasks])
    if sha(brief["source"])!=brief["sha256"]:
        return dict(report,status="blocked",issues=[{"reason":"artifact_changed"}])
    if media is None:
        return report
    report["media"]=media["media"]
    if brief.get("domain")=="skin" and brief.get("scope")=="legacy":
        cache=legacy_evidence()
    else:
        cache={}
    files={f["sha256"]:f["path"] for f in media["files"]}
    unknown=[]
    for i,row in enumerate(media["strips"]):
        h=row["sha256"]
        if h not in files or sha(files[h])!=h:
            raise Refused("Dải hình bị thay đổi")
        observed=seen.get(h,cache.get(h))
        if observed is None:
            unknown.append({"path":files[h],"sha256":h})
        entry=dict(row,observed=observed)
        if i<len(brief["cues"]):
            cue=brief["cues"][i]
            entry["expected"]=cue
            if (row["start"],row["end"])!=(cue["start"],cue["end"]):
                raise Refused("Mốc quan sát đã thay đổi")
            if not observed or observed["code"]=="X":
                report["issues"].append(dict(reason="unresolved",cue=cue,evidence=h))
            elif observed["code"]!=cue["action"]:
                report["issues"].append(dict(reason="action_mismatch",cue=cue,evidence=h,seen=observed["code"]))
        report["observations"].append(entry)
    if queue_vision:
        if brief["domain"] not in DOMAINS:
            raise Refused("Cần từ điển hành động đã xác nhận")
        for i in range(0,len(unknown),4):
            b.enqueue(p,rev,"observe",dict(images=unknown[i:i+4],prompt=evidence_prompt(DOMAINS[brief["domain"]])))
    if any(x["reason"]=="action_mismatch" for x in report["issues"]):
        report["status"]="blocked"
    elif not report["issues"] and audio:
        report["status"]="needs_audio_and_text_review"
    # A shadow run can veto. It must never issue a release certificate.
    return report



def sync_job(q,tmp):
    # Only the caption sample positions and anonymous voice files are passed to the worker.
    lines=[c for c in q["edl"]["cuts"] if c.get("text")]
    narrated=[c for c in lines if c.get("voice")]
    req=dict(video=q["video"],artifact=q["artifact"],target=str(tmp),
             refs=[{k:c["voice"][k] for k in ("path","sha256")} for c in narrated],
             frames=[c["at"]+c["frames"]//2 for c in lines])
    def decode(raw):
        from .sync import normalize
        d=json.loads(raw)
        issues=[]
        if len(d["heard"])!=len(narrated) or len(d["ocr"])!=len(lines):
            issues.append({"code":"missing_observation"})
        for c,h in zip(narrated,d["heard"]):
            if not h or h["similarity"]<.72:
                issues.append(dict(code="unclear_voice",line=c["line"]))
            elif abs(h["start"]-c["voice"]["at"]/30)>1/30 or h["end"]>(c["at"]+c["frames"]+1)/30:
                issues.append(dict(code="shifted_voice",line=c["line"]))
        for c,words in zip(lines,d["ocr"]):
            if normalize(c["text"]) not in normalize(" ".join(words)):
                issues.append(dict(code="caption_uncertain",line=c["line"]))
        return dict(d,issues=issues)
    return Job([sys.executable,"-B","-m","camap.sync"],Load(1.15,"light",write=4*MIB),cwd=ROOT,
               stdin=dumps(req).encode()),decode
