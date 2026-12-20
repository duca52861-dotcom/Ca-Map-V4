"""Transparent edit diagnostics. Only eligible, independently checked films can be ranked.
These proxies are neither human ratings nor predictions of advertising performance.
"""
from .common import Refused, digest


def score(brief,edl,report):
    if report.get("findings")!=[] or report.get("edl")!=digest(edl) or not report.get("receipts"):
        raise Refused("Không xếp hạng khi còn lỗi hoặc thiếu phiếu kiểm")
    cuts=edl["cuts"]
    hook,last=cuts[0],cuts[-1]
    shots=brief["shots"]
    lines=[c for c in cuts if c["line"]]
    proof=[c for c in lines if c["line"] not in ("hook","cta","name")]
    if not proof:
        proof=lines
    close=[c for c in lines if brief["name"].casefold() in c["text"].casefold()]
    actions=[shots[c["shot"]]["action"] for c in cuts]
    repeats=sum(a==b for a,b in zip(actions,actions[1:]))
    def row(points,limit,refs):
        return dict(points=max(0,min(limit,points)),limit=limit,
                    frames=list(dict.fromkeys(c["at"] for c in refs)))
    def speed(c):
        return len(c["text"].split())*30/c["frames"]
    # Opening action by 3 seconds, time to read, completed proof or documented
    # full interval, rhythm variety, and brand/CTA hold measured in output frames.
    open_pts=10*int(hook["line"]==brief["hook"])+8*int(hook["frames"]<=90)+7*int(speed(hook)<=3.3)
    def coverage(c):
        s=shots[c["shot"]]
        marked=s.get("complete_ms")
        if marked and c["in_ms"]*30+c["frames"]*1000>=marked*30:
            return 1
        return min(1,c["frames"]*1000/((s["end_ms"]-s["start_ms"])*30))
    evidence=round(15+10*sum(map(coverage,proof))/len(proof))
    rhythm=20-min(10,repeats*3)-sum(2 for c in cuts if c["frames"]<18 or c["frames"]>135)
    if max(c["frames"] for c in cuts)-min(c["frames"] for c in cuts)<9:
        rhythm-=3
    legibility=15-sum(2 for c in lines if speed(c)>3.3)-sum(
        1 for c in lines if c.get("voice") and c["at"]+c["frames"]-c["voice"]["at"]-c["voice"]["frames"]<4)
    branding=8*int(bool(close))+4*int(last["line"]==brief["cta"])+3*int(last["frames"]>=66)
    rows={"opening":row(open_pts,25,[hook]),"proof":row(evidence,25,proof),
          "rhythm":row(rhythm,20,cuts),"sound_text":row(legibility,15,lines),
          "identity_cta":row(branding,15,[*close,last])}
    return dict(total=sum(x["points"] for x in rows.values()),axes=rows,
                method="edit_proxies_v1",review=digest(report),fps=30)


def summary(card):
    return {k:[r["points"],r["limit"],r["frames"]] for k,r in card["axes"].items()}
