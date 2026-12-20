"""Compare final decoded audio against isolated narration, read visible text before comparison."""
from __future__ import annotations

import json
import re
import subprocess as sp
import sys
import unicodedata
from pathlib import Path

import numpy as np

from .common import FFMPEG, RUNTIME, sha, dumps
from .inspect_media import probe

RATE=12000


def pcm(src):
    wav=sp.check_output([FFMPEG,"-nostdin","-v","error","-threads","2","-i",src,"-vn",
                         "-ac","1","-ar",str(RATE),"-f","f32le","pipe:1"],timeout=45)
    return np.frombuffer(wav,dtype="<f4").astype("float64")


def locate(mix,ref):
    """Full-track normalized matched filter. No expected start fed to detector."""
    n,m=len(mix),len(ref)
    if not m or m>n or np.std(ref)<1e-5:
        return None
    width=1<<(n+m-2).bit_length()
    signal=ref-ref.mean()
    corr=np.fft.irfft(np.fft.rfft(mix,width)*np.fft.rfft(signal[::-1],width),width)[m-1:n]
    energy=np.concatenate([[0],np.cumsum(mix*mix)])
    s=np.concatenate([[0],np.cumsum(mix)])
    denom=np.maximum(energy[m:]-energy[:-m]-(s[m:]-s[:-m])**2/m,1e-12)
    similarity=corr/np.sqrt(denom*np.dot(signal,signal))
    offset=int(np.argmax(similarity))
    return dict(start=round(offset/RATE,5),end=round((offset+m)/RATE,5),
                similarity=round(float(similarity[offset]),4))


def normalize(s):
    return "".join(re.findall(r"\w+",unicodedata.normalize("NFC",s).casefold()))


def read_words(video,frames,target):
    scanner=RUNTIME/"bin/vision"
    if not scanner.is_file():
        return []
    files=[]
    for i,f in enumerate(frames):
        dst=target/f"caption-{i:02}.png"
        sp.run([FFMPEG,"-v","error","-nostdin","-ss",str(f/30),"-threads","2","-i",video,
                "-an","-vf","crop=iw:ih*0.36:0:ih*0.62","-frames:v","1",dst],check=True,timeout=12)
        files.append(dst)
    if not files:
        return []
    out=sp.check_output([scanner,"scan",*files],timeout=60,text=True)
    return [[row["text"] for row in json.loads(line)] for line in out.splitlines()]


def run(q):
    video=Path(q["video"])
    if sha(video)!=q["artifact"] or probe(video)["seconds"]>60:
        raise ValueError("Sai dấu hoặc cần chia đoạn trước khi kiểm")
    refs=q["refs"]
    waveform=pcm(video) if refs else None
    heard=[]
    for f in refs:
        if sha(f["path"])!=f["sha256"]:
            raise ValueError("Giọng tham chiếu thay đổi")
        heard.append(locate(waveform,pcm(f["path"])))
    words=read_words(video,q["frames"],Path(q["target"]))
    if sha(video)!=q["artifact"]:
        raise ValueError("MP4 thay đổi giữa lượt")
    return dict(artifact=q["artifact"],heard=heard,ocr=words)


if __name__=="__main__":
    print(dumps(run(json.load(sys.stdin))))
