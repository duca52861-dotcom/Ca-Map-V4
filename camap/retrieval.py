"""Bounded CPU helpers. No video/audio pixels are sent outside this machine."""
import gc
import json
from pathlib import Path
import subprocess as sp
import sys

import cv2
import numpy as np

from .common import FFMPEG, RUNTIME, dumps, sha, digest
from .inspect_media import strip

cv2.setNumThreads(2)


def index(q):
    src=q["source"]
    if sha(src)!=q["sha256"]:
        raise ValueError("Nguồn đã thay đổi")
    a,b=q["start_ms"],q["end_ms"]
    if not 0<=a<b<=a+60000:
        raise ValueError("Chia lượt đọc theo phút")
    # A single forward scan avoids inaccurate or unsupported seeking in Theora
    # and variable-rate sources. Times refer to sample bins, never proof of onset.
    raw=sp.check_output([FFMPEG,"-v","error","-xerror","-nostdin","-threads","2",
        "-ss",str(a/1000),"-i",src,"-t",str((b-a)/1000),"-an","-filter_threads","2",
        "-vf","fps=4:start_time=0:round=up,scale=64:64:flags=area","-pix_fmt","bgr24",
        "-f","rawvideo","-threads:v","1","pipe:1"],timeout=120)
    if not raw or len(raw)%(64*64*3):
        raise ValueError("Không có hình giải mã được trong khoảng đã chọn")
    frames=np.frombuffer(raw,dtype=np.uint8).reshape(-1,64,64,3)
    times=[]
    prev=None
    misses=[]
    edges=[a]
    for i,t in enumerate(range(a,b,250)):
        if i>=len(frames):
            misses.append(t)
            continue
        small=frames[i]
        if prev is not None and cv2.absdiff(small,prev).mean()>48 and t-edges[-1]>=500:
            edges.append(t)
        prev=small
        times.append((t,min(t+250,b)))
    observed_end=min(a+len(frames)*250,b)
    edges.append(observed_end)
    windows=[]
    uncovered=[[observed_end,b]] if observed_end<b else []
    for start,end in zip(edges,edges[1:]):
        # Split long takes without duplicating source time. Leave an audit trail for
        # short fragments. They are not evidence that an action is absent.
        count=max(1,(end-start+3749)//3750)
        for i in range(count):
            left=start+(end-start)*i//count
            right=start+(end-start)*(i+1)//count
            if right-left<500 or any(left<=x<right for x in misses):
                uncovered.append([left,right])
                continue
            windows.append(dict(asset=q["sha256"],id=digest([q["sha256"],left,right])[:16],
                                start_ms=left,end_ms=right))
    if sha(src)!=q["sha256"]:
        raise ValueError("Tệp đã đổi giữa lượt")
    return dict(windows=windows,uncovered=uncovered,timestamps=times,misses=misses,
                method="ffmpeg-forward/4fps/intervals",source_hash=q["sha256"])


def rank(q):
    sys.path.insert(0,str(RUNTIME/"scripts"))
    import sales_index as enc
    if sha(q["source"])!=q["sha256"]:
        raise ValueError("Nguồn đổi trước lúc tìm")
    labels=q["classes"]
    script=("from tokenizers import Tokenizer;import sys,json;"
            "t=Tokenizer.from_file(sys.argv[1]);t.enable_truncation(max_length=64);"
            "t.enable_padding(length=64,pad_id=0,pad_token='<pad>');"
            "print(json.dumps([t.encode(s.lower()).ids for s in json.load(sys.stdin)]))")
    ids=json.loads(sp.check_output([RUNTIME/".context/bin/python","-B","-s","-c",script,
                   RUNTIME/"models/siglip/tokenizer.json"],input=dumps(list(labels.values())).encode(),timeout=30))
    encoder=enc.model("text")
    txt=enc.normalized(encoder.run(["pooler_output"],dict(input_ids=np.asarray(ids,dtype=np.int64)))[0])
    del encoder
    gc.collect()
    vis=enc.model("vision")
    cap=cv2.VideoCapture(q["source"])
    out=[]
    try:
        for row in q["windows"]:
            cap.set(cv2.CAP_PROP_POS_MSEC,(row["start_ms"]+row["end_ms"])/2)
            ok,im=cap.read()
            actual=cap.get(cv2.CAP_PROP_POS_MSEC)
            if not ok or not row["start_ms"]<=actual<row["end_ms"]:
                ms=(row["start_ms"]+row["end_ms"])/2
                raw=sp.check_output([FFMPEG,"-v","error","-xerror","-nostdin","-threads","2",
                    "-ss",str(ms/1000),"-i",q["source"],"-an","-frames:v","1","-filter_threads","2",
                    "-vf","scale=224:224","-pix_fmt","bgr24","-f","rawvideo","-threads:v","1","pipe:1"],
                    timeout=20)
                if len(raw)!=224*224*3:
                    raise ValueError("Không thể xác minh hình giữa cảnh")
                im=np.frombuffer(raw,dtype=np.uint8).reshape(224,224,3)
            grey=cv2.cvtColor(cv2.resize(im,(9,8),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)
            phash=np.packbits(grey[:,1:]>grey[:,:-1]).tobytes().hex()
            rgb=cv2.resize(im,(224,224),interpolation=cv2.INTER_LINEAR)[:,:,::-1]
            inp=(np.ascontiguousarray(rgb,dtype=np.float32)/127.5-1).transpose(2,0,1)[None]
            vec=enc.normalized(vis.run(["pooler_output"],dict(pixel_values=inp))[0])
            scores={k:round(float(v),6) for k,v in zip(labels,(vec@txt.T)[0])}
            out.append(dict(row,phash=phash,scores=scores))
    finally:
        cap.release()
    return dict(rows=out,engine="SigLIP 2 Q8",source_hash=q["sha256"])


def extract(q):
    target=Path(q["target"])
    evidence=[]
    checked=set()
    for row in q["windows"]:
        src=q["paths"][row["asset"]]
        if src not in checked and sha(src)!=row["asset"]:
            raise ValueError("Nguồn đã đổi")
        checked.add(src)
        f=target/(row["id"]+".jpg")
        strip_data=strip(src,row["start_ms"]/1000,row["end_ms"]/1000,f)
        evidence.append(dict(window=row,image=strip_data["sha256"]))
    return dict(samples=evidence)


if __name__=="__main__":
    q=json.load(sys.stdin)
    print(dumps({"index":index,"search":rank,"slices":extract}[q["mode"]](q)))
