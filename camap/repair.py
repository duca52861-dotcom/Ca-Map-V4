"""Narrow re-observation and reversible, one-shot film repairs. No guessed actions."""
from .common import digest, Refused
from .decisions import output, payload
from .timeline import assemble, preflight


def focus(brief,edl,at,searches):
    """Search the source after the closest preceding proof, not already rejected media."""
    cuts=edl["cuts"]
    shots=brief["shots"]
    i=next((n for n,c in enumerate(cuts) if c["at"]==at),None)
    if i is None or i==0:
        return []
    target=shots[cuts[i]["shot"]]
    key=target["action"]
    follows={s[n-1] for s in brief.get("ordered",[]) for n,a in enumerate(s) if n and a==key}
    previous=next((shots[c["shot"]] for c in reversed(cuts[:i])
                   if shots[c["shot"]]["action"] in follows),None)
    if not previous:
        return []
    windows=[w for t in searches for w in output(t)["rows"] if w["asset"]==previous["asset"]
             and 0<=w["start_ms"]-previous["end_ms"]<=4200 and w["id"]!=cuts[i]["shot"]]
    result={}
    for w in sorted(windows,key=lambda w:w["start_ms"])[:2]:
        lo,hi=w["start_ms"],w["end_ms"]
        # The first frames after a movement often still show its tail. Probe
        # two tighter windows without telling the observer what to look for.
        for margin in (min(500,(hi-lo)//5),min(825,(hi-lo)//3)):
            left=lo+margin
            if hi-left<1000:
                continue
            sub=digest([w["asset"],left,hi])[:16]
            result[sub]=dict(w,id=sub,start_ms=left,refines=w["id"])
    return list(result.values())


def substitute(brief,edl,enriched,at):
    """Keep the concept, all locked words, voice references and unaffected scenes."""
    idx=next((i for i,c in enumerate(edl["cuts"]) if c["at"]==at),None)
    if idx is None:
        return None
    before=edl["cuts"]
    original=brief["shots"][before[idx]["shot"]]
    picks=[(c["shot"],c["line"]) for c in before]
    voices={c["voice"]["key"]:{k:v for k,v in c["voice"].items() if k!="at"}
            for c in before if "voice" in c}
    possible=[]
    for key,row in enriched["shots"].items():
        if key in brief["shots"] or row["action"]!=original["action"]:
            continue
        trial=picks.copy()
        trial[idx]=(key,trial[idx][1])
        try:
            new=assemble(enriched,trial,voices)
        except Refused:
            continue
        if preflight(enriched,new):
            continue
        delta=sum(abs(a["at"]-b["at"])+abs(a["frames"]-b["frames"]) for a,b in zip(before,new["cuts"]))
        possible.append((delta,key,new))
    return min(possible)[-1] if possible else None
