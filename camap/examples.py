"""Reproducible regression input, never a production approval."""
from .common import ROOT, BASELINE, digest, read, sha, Refused
from .editor import voice_revision

AB=ROOT.parent/"TeaShell-AB-20261219"


def tea(*,voice=True):
    customer=read(AB/"proof/job.json")
    names=[item["key"] for item in customer["assets"]]
    assets={}
    for i,(a,n) in enumerate(zip("ab",names)):
        p=BASELINE/"work/v31/projects"/customer["id"]/n
        d=sha(p)
        if d!=customer["assets"][i]["digest"]:
            raise Refused("Clip 3.1 thay đổi")
        assets[a]=dict(path=str(p),sha256=d,duration_ms=[32800,30040][i])
    actions={"K10":"C","K19":"B","K07":"A","K15":"E","K09":"pack",
             "K14":"amber","K17":"G","K12":"touch","K03":"F","K20":"logo",
             "K16":"F","K04":"G","K13":"D","K05":"D","K11":"amber"}
    shots={}
    for k,src,start,dur,desc in read(AB/"input/catalog.json"):
        if k not in actions:
            continue
        s=dict(asset=src,start_ms=round(start*1000),end_ms=round((start+dur)*1000),
               action=actions[k],description=desc,weight=2 if k in {"K07","K19"} else 1,
               confidence="verified",basis="reviewed_catalog")
        if k=="K10":
            s["complete_ms"]=15700
        shots[k]=s
    lines={
        "hook":dict(text=customer["adSettings"]["hook"],actions=["C","G","amber","B"],min_frames=60),
        "spread":dict(text=customer["adSettings"]["facts"][2],actions=["A"],min_frames=48),
        "name":dict(text=customer["adSettings"]["product"],actions=["E","pack","F"],min_frames=48),
        "cta":dict(text=customer["adSettings"]["cta"],actions=["touch","logo","E","pack"],min_frames=60)
    }
    return dict(name="TeaShell • kiểm thử nguồn cũ",brand="TeaShell",scope="regression",
                mode="replay",domain="skin",frames=450,assets=assets,shots=shots,lines=lines,
                required=list(lines),ordered=[["B","A","E"]],cut_count=[6,10],
                hook="hook",cta="cta",style="premium",music=True,
                voice=customer["adSettings"]["voice"] if voice else None,
                engine_version=voice_revision() if voice else None)


def replay_order():
    # Reuse the historical shot order only. New timing, approved lines and voice are a separate test.
    raw=(AB/"blind/T6B.txt").read_text()
    order=raw.splitlines()[0].split()
    if order!=["K10","K19","K07","K15","K09","K14","K17","K12"]:
        raise Refused("Thứ tự ca hồi quy đã thay đổi")
    return list(zip(order,["hook",None,"spread","name",None,None,None,"cta"]))
