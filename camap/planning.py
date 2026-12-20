"""Construct feasible edit alternatives. Only a Director decision selects one."""
from __future__ import annotations

import string
from itertools import product

from .common import Refused, digest
from .timeline import assemble, preflight, voice_key, allowed_visuals


def describe(brief,edl):
    rows=[]
    for c in edl["cuts"]:
        s=brief["shots"][c["shot"]]
        if brief.get("direction_format")==2:
            rows.append(dict(shot=c["shot"],action=s["action"],source_ms=[c["in_ms"],
                    c["in_ms"]+round(c["frames"]*1000/30)],target_frames=[c["at"],c["at"]+c["frames"]],
                    voice_frame=c.get("voice",{}).get("at"),text=c["text"]))
            if brief.get("sequence"):
                rows[-1]["source"]=s["asset"][:12]
        else:
            rows.append([s["action"],round(c["frames"]/30,2),c["text"]])
    return rows


def prompts(brief):
    return {"goal":brief["goal"],"product":brief["name"],
            "locks":[item["text"] for item in brief["lines"].values()],
            "seconds":brief["frames"]//30,"actions":brief["classes"],
            **({"sequence":brief["sequence"]} if brief.get("sequence") else {})}


def initial(brief):
    return dict(context=prompts(brief),options={
        "A":"Để người xem nhận ra sản phẩm ngay rồi chứng minh bằng thao tác.",
        "B":"Mở bằng chi tiết đang chuyển động, nối sang cách dùng rồi mới chốt nhận diện."})


def candidates(brief,voices,*,exclude=(),limit=12):
    # Give each distinct opener its own beam. A globally high SigLIP score for
    # one motif must not crowd out the other Director's choices.
    groups=[]
    for action in dict.fromkeys(brief["lines"][brief["hook"]]["actions"]):
        if not any(s["action"]==action for s in brief["shots"].values()):
            continue
        options=_search(brief,voices,action,exclude,limit)
        if options:
            groups.append(options)
    return [group[i] for i in range(limit) for group in groups if i<len(group)][:limit]


def _search(brief,voices,opening,exclude,limit):
    """Bounded beam over alternative sources, line assignments and proof cutaways.

    Exact timing and all content constraints are checked after exploration. A failed
    search is never evidence that a missing action does not exist.
    """
    keys=list(brief.get("required",brief["lines"]))
    keys.remove(brief["hook"])
    keys.remove(brief["cta"])
    keys=[brief["hook"],*keys,brief["cta"]]
    shots=brief["shots"]
    if brief.get("evaluation"):
        import random
        ids=sorted(shots)
        random.Random(brief["seed"]).shuffle(ids)
        shots={k:shots[k] for k in ids}
    if brief.get("direction_format")==2:
        allowed=allowed_visuals(brief)
        shots={k:s for k,s in shots.items() if s["action"] in allowed}
    rules=brief.get("sequence",{})
    full=brief["frames"]
    active=[((),0,0,0.,tuple(0 for _ in brief["ordered"]))]
    valid=[]
    seen=set()
    for depth in range(brief["cut_count"][1]):
        nxt=[]
        for seq,used,cap,score,progress in active:
            n=sum(l is not None for _,l in seq)
            if n==len(keys):
                continue
            remain=len(keys)-n
            options=[keys[n]]
            if depth and depth+remain<brief["cut_count"][1]:
                options.append(None)
            chosen={k for k,_ in seq}
            sources={shots[k]["asset"] for k in chosen} if rules else set()
            last_text=next((shots[k]["asset"] for k,line in reversed(seq) if line),None)
            for key,line in product(shots,options):
                if key in chosen:
                    continue
                s=shots[key]
                if s.get("confidence")!="verified":
                    continue
                if rules:
                    if rules.get("result_at_end") and line in keys[-2:] and (
                            brief["assets"][s["asset"]]["duration_ms"]-s["end_ms"]>250):
                        continue
                    if rules["forward"] and any(shots[k]["asset"]==s["asset"] and
                            shots[k]["start_ms"]>=s["start_ms"] for k in chosen):
                        continue
                    if line==brief["cta"] and (len(sources|{s["asset"]})<rules["min_sources"] or
                            rules["compare_last"] and last_text==s["asset"]):
                        continue
                # Reject intersecting proof windows before pruning the beam. Shorter
                # alternatives stay eligible if the final trim can separate them.
                if any(shots[prev]["asset"]==s["asset"] and
                       shots[prev]["start_ms"]*30<s["start_ms"]*30+s.get("min_frames",1)*1000 and
                       s["start_ms"]*30<shots[prev]["start_ms"]*30+shots[prev].get("min_frames",1)*1000
                       for prev in chosen):
                    continue
                act=s["action"]
                if not depth and act!=opening:
                    continue
                if line and act not in brief["lines"][line]["actions"]:
                    continue
                if seq and shots[seq[-1][0]]["action"]==act and line is None:
                    continue
                lo=max(30 if line else 15,s.get("min_frames",1),brief["lines"].get(line,{}).get("min_frames",1))
                if line and brief.get("voice"):
                    v=voices.get(voice_key(brief,brief["lines"][line]["text"]))
                    if not v:
                        continue
                    lo=max(lo,v["frames"]+2)
                hi=(s["end_ms"]-s["start_ms"])*30//1000
                if lo>hi or used+lo+30*(remain-bool(line))>full:
                    continue
                pos=tuple(i+1 if i<len(chain) and chain[i]==act else i
                          for i,chain in zip(progress,brief["ordered"]))
                choice=seq+((key,line),)
                value=score+float(s.get("score",0))+.07*int(line is not None)+brief.get("proof_weight",.22)*(sum(pos)-sum(progress))
                if rules and depth and s["asset"] not in sources and len(sources)<rules["min_sources"]:
                    value+=.06
                if line!=brief["cta"]:
                    nxt.append((choice,used+lo,cap+hi,value,pos))
                    continue
                if cap+hi<full or any(i!=len(c) for i,c in zip(pos,brief["ordered"])):
                    continue
                if len(choice)<brief["cut_count"][0]:
                    continue
                try:
                    edl=assemble(brief,choice,voices)
                except Refused:
                    continue
                fingerprint=digest(edl)
                if fingerprint in seen or fingerprint in exclude or preflight(brief,edl,verify=False):
                    continue
                seen.add(fingerprint)
                valid.append((value/len(choice),edl))
        if not nxt or len(valid)>96:
            break
        # Preserve more than one opener and more than one state of proof coverage.
        nxt.sort(key=lambda row:(-row[3],-row[2],str(row[0])))
        bins={}
        active=[]
        for row in nxt:
            k=(shots[row[0][0][0]]["action"],row[4],sum(l is not None for _,l in row[0]))
            if rules:
                # Keep alternatives from either source alive until the two closing shots.
                k+=(shots[row[0][-1][0]]["asset"],len({shots[x]["asset"] for x,_ in row[0]}))
            if bins.get(k,0)>=8:
                continue
            bins[k]=bins.get(k,0)+1
            active.append(row)
            if len(active)>=96:
                break
    valid.sort(key=lambda item:-item[0])
    result=[]
    patterns=set()
    for _,edl in valid:
        sig=tuple((shots[c["shot"]]["action"],c["line"]) for c in edl["cuts"])
        if rules:
            sig+=tuple(c["source_hash"] for c in edl["cuts"])
        if sig not in patterns:
            result.append(edl)
            patterns.add(sig)
            if len(result)>=limit:
                break
    return result


def pools(brief,edls):
    """Require genuinely different openings. Never fabricate a second branch."""
    by_first={}
    for x in edls:
        code=brief["shots"][x["cuts"][0]["shot"]]["action"]
        by_first.setdefault(code,[]).append(x)
    if len(by_first)<2:
        raise Refused("Chưa đủ hai cách mở có hình được xác minh")
    groups=[[],[]]
    for j,arr in enumerate(by_first.values()):
        groups[j%2].extend(arr)
    return [{letter:x for letter,x in zip(string.ascii_uppercase,arr[:4])} for arr in groups]


def selected(outcome,options):
    from .agents import MODEL,SHA35
    code=outcome.get("selected")
    if (outcome.get("model")!=MODEL or outcome.get("weights_sha256")!=SHA35 or
        code not in options or outcome.get("options_digest")!=digest(options) or
        outcome.get("option_digest")!=digest(options[code])):
        raise Refused("Director chưa chọn được phương án có căn cứ")
    return code
