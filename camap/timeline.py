"""An edit decision list expressed in integer output frames, with source evidence."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import math
from pathlib import Path
import re
from typing import Any

from .common import Refused, digest, sha

FPS = 30


@dataclass(frozen=True)
class Finding:
    code: str
    frame: int
    detail: str
    severity: str = "block"

    def json(self):
        return {**asdict(self),"seconds":round(self.frame/FPS,3)}


def check_assets(brief):
    for k,s in brief["assets"].items():
        path=Path(s["path"])
        if not path.is_file() or sha(path)!=s["sha256"]:
            raise Refused(f"Nguồn {k} bị thay đổi hoặc không còn đọc được")


def allowed_visuals(brief):
    """Recognition labels can include counterexamples, never use them as filler."""
    return ({a for line in brief["lines"].values() for a in line["actions"]}
            | {a for chain in brief.get("ordered",[]) for a in chain})


def closing_lines(brief):
    if not brief.get("sequence",{}).get("result_at_end"):
        return set()
    middle=[k for k in brief["required"] if k not in (brief["hook"],brief["cta"])]
    return set([brief["hook"],*middle,brief["cta"]][-2:])


def preflight(brief, edl, *, verify=True):
    """Pure content checks first. No model reasoning can override a finding."""
    issues=[]
    def flag(code,at,info,severity="block"):
        issues.append(Finding(code,at,info,severity).json())
    if verify:
        try:
            check_assets(brief)
        except Refused as e:
            flag("source_changed",0,str(e))
    if edl.get("brief")!=digest(brief):
        flag("stale_request",0,"Sai phiên bản yêu cầu")
    cursor=0
    seen=set()
    actions=[]
    words=[]
    origin=[]
    rules=brief.get("sequence",{})
    spoken_sources=[]
    result_lines=closing_lines(brief)
    lines=brief["lines"]
    shots=brief["shots"]
    allowed=allowed_visuals(brief)
    cuts=edl.get("cuts",[])
    for cut in cuts:
        k=cut["shot"]
        n=cut["frames"]
        if type(n)!=int or n<=0 or type(cut["at"])!=int:
            flag("invalid_clock",cursor,str(k))
            continue
        at=cut["at"]
        if at!=cursor:
            flag("gap_or_overlap",cursor,f"Mốc thực tế {at}")
        cursor=at+n
        if k in seen:
            flag("duplicate",at,k)
        seen.add(k)
        if k not in shots:
            flag("missing_shot",at,k)
            continue
        s=shots[k]
        src=brief["assets"].get(s["asset"])
        if not src or cut["source_hash"]!=src["sha256"]:
            flag("wrong_source",at,k)
            continue
        offset=cut["in_ms"]
        if type(offset)!=int or offset<0 or offset<s["start_ms"] or (offset*FPS+n*1000)>min(s["end_ms"],src["duration_ms"])*FPS:
            flag("source_overrun",at,k)
        interval=(s["asset"],offset*FPS,offset*FPS+n*1000)
        if any(a==interval[0] and b<interval[2] and interval[1]<c for a,b,c in origin):
            flag("source_repeat",at,k)
        if rules.get("forward") and any(a==interval[0] and start>interval[1] for a,start,_ in origin):
            flag("source_backtrack",at,"Cảnh đi ngược thời gian trong cùng clip")
        origin.append(interval)
        if cut.get("line"):
            spoken_sources.append((s["asset"],at))
        if s.get("confidence")!="verified":
            flag("uncertain_visual",at,k,"unknown")
        late_start=("onset_ms" in s and offset>s["onset_ms"]) or (cut.get("line") not in result_lines and offset>s["start_ms"])
        if s.get("complete_ms",0)*FPS > offset*FPS+n*1000 or late_start:
            flag("action_truncated",at,k)
        actions.append(s["action"])
        if cut.get("line") is None:
            if brief.get("direction_format")==2 and s["action"] not in allowed:
                flag("unapproved_visual",at,k)
            if cut.get("text") or cut.get("voice"):
                flag("unbound_text",at,k)
            continue
        line=lines.get(cut["line"])
        if not line or cut.get("text")!=line["text"]:
            flag("unapproved_text",at,k)
            continue
        words.append(cut["line"])
        if s["action"] not in line["actions"]:
            flag("word_action",at,f'{line["text"]} / {s["action"]}')
        if n < line.get("min_frames",1):
            flag("reading_time",at,k)
        if line.get("at") is not None and line["at"]!=at:
            flag("locked_time",at,k)
        if brief.get("voice"):
            voice=cut.get("voice")
            if not voice:
                flag("missing_voice",at,k)
            elif voice["key"]!=voice_key(brief,line["text"]):
                flag("wrong_voice",at,k)
            else:
                a=voice["at"]
                b=a+voice["frames"]
                if not (at<=a<b<=cursor):
                    flag("voice_outside_cut",at,k)
                # The entire spoken instruction has to coincide with visible evidence.
                if offset*FPS+(a-at)*1000<s.get("onset_ms",s["start_ms"])*FPS or (
                    offset*FPS+(b-at)*1000>s.get("visible_until_ms",s["end_ms"])*FPS):
                    flag("voice_outside_action",at,k)
                if verify and (not Path(voice["path"]).is_file() or sha(voice["path"])!=voice["sha256"]):
                    flag("voice_changed",at,k)
    if len({asset for asset,_,_ in origin})<rules.get("min_sources",1):
        flag("source_coverage",0,"Thiếu số clip gốc khác nhau đã yêu cầu")
    if rules.get("compare_last") and (len(spoken_sources)<2 or spoken_sources[-1][0]==spoken_sources[-2][0]):
        flag("comparison_missing",spoken_sources[-1][1] if spoken_sources else 0,
             "Hai câu cuối phải minh họa bằng hai nguồn riêng")
    if rules.get("result_at_end"):
        for cut in [c for c in cuts if c.get("line")][-2:]:
            s=shots.get(cut.get("shot"))
            if not s or s.get("asset") not in brief["assets"]:
                continue
            length=brief["assets"][s["asset"]]["duration_ms"]
            gap=(s["end_ms"]-cut["in_ms"])*FPS-cut["frames"]*1000
            if not 0<=length-s["end_ms"]<=250 or not 0<=gap<1000:
                flag("result_not_at_end",cut["at"],"Chưa thấy đoạn kết của nguồn thành phẩm")
    if cursor!=brief["frames"]:
        flag("duration",cursor,f'{cursor}/{brief["frames"]}')
    low,high=brief.get("cut_count",[1,64])
    if not low<=len(cuts)<=high:
        flag("cut_count",0,str(len(cuts)))
    for line in brief["required"]:
        if words.count(line)!=1:
            flag("missing_or_repeated_line",0,line)
    last=brief.get("cta")
    if last and (not cuts or cuts[-1].get("line")!=last):
        flag("cta",cursor,"Thiếu câu kết đúng vị trí")
    if brief.get("hook") and (not cuts or cuts[0].get("line")!=brief["hook"]):
        flag("hook",0,"Câu mở không đúng khóa")
    for chain in brief.get("ordered",[]):
        pos=-1
        for action in chain:
            try:
                pos=actions.index(action,pos+1)
            except ValueError:
                flag("action_sequence",0," → ".join(chain))
                break
    return issues


def voice_key(brief,text):
    return digest([text,brief.get("voice"),brief.get("speed",1),brief.get("engine_version","")])


def cut_for(brief,k,line_id,at,n,voices=None):
    s=brief["shots"][k]
    text=brief["lines"][line_id]["text"] if line_id else ""
    cut=dict(shot=k,at=at,frames=n,source_hash=brief["assets"][s["asset"]]["sha256"],
             in_ms=s["start_ms"],line=line_id,text=text)
    if line_id in closing_lines(brief):
        # Keep the actual end of a result shot. Round the source start down so
        # a frame never extends beyond the verified end of the time interval.
        start=s["end_ms"]-math.ceil(n*1000/FPS)
        if "onset_ms" not in s or start<=s["onset_ms"]:
            cut["in_ms"]=start
    if text and brief.get("voice"):
        voice=voices[voice_key(brief,text)]
        onset=math.ceil((s.get("onset_ms",cut["in_ms"])-cut["in_ms"])*FPS/1000)
        cut["voice"]={**voice,"at":at+max(0,onset)}
    return cut


def assemble(brief, choices, voices=None):
    """Allocate slack to proof, then to breathing room, never past a source boundary."""
    bounds=[]
    for k,line_id in choices:
        s=brief["shots"][k]
        line=brief["lines"].get(line_id,{})
        low=max(line.get("min_frames",0),s.get("min_frames",FPS if line_id else 15),
                math.ceil((s.get("complete_ms",s["start_ms"])-s["start_ms"])*FPS/1000))
        if brief.get("voice") and line_id:
            key=voice_key(brief,line["text"])
            if not voices or key not in voices:
                raise Refused("Chưa đo giọng "+line_id)
            onset=math.ceil((s.get("onset_ms",s["start_ms"])-s["start_ms"])*FPS/1000)
            low=max(low,max(0,onset)+voices[key]["frames"]+2)
        high=(s["end_ms"]-s["start_ms"])*FPS//1000
        if low>high:
            raise Refused(f"{k} cần {low} khung nhưng chỉ có {high}")
        bounds.append((low,high,s.get("weight",1)))
    sizes=[v[0] for v in bounds]
    fixed={0:0,len(choices):brief["frames"]}
    for i,(_,line_id) in enumerate(choices):
        line=brief["lines"].get(line_id,{})
        if line.get("at") is not None:
            if i==0 and line["at"]!=0:
                raise Refused("Khóa đầu không thể đáp ứng")
            fixed[i]=line["at"]
    for start,end in zip(sorted(fixed),sorted(fixed)[1:]):
        diff=fixed[end]-fixed[start]-sum(sizes[start:end])
        if diff<0:
            raise Refused("Giọng và hành động dài hơn khoảng bị khóa")
        for _ in range(diff):
            eligible=[i for i in range(start,end) if sizes[i]<bounds[i][1]]
            if not eligible:
                raise Refused("Không đủ hình, cần tìm thêm nguồn")
            j=min(eligible,key=lambda i:((sizes[i]-bounds[i][0])/bounds[i][2],i))
            sizes[j]+=1
    cursor=0
    cuts=[]
    for (k,line_id),size in zip(choices,sizes):
        cuts.append(cut_for(brief,k,line_id,cursor,size,voices))
        cursor+=size
    return dict(brief=digest(brief),fps=FPS,cuts=cuts)
