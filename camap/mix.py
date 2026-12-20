"""Compose an exact 48 kHz stereo timeline in bounded memory, with no intermediate mix file."""
import wave
import subprocess as sp
from pathlib import Path
import numpy as np
from .common import FFMPEG, Refused
from .timeline import FPS

RATE=48000


def decode(path,channels):
    # A separate, single-input resampler keeps packet boundaries of unrelated
    # tracks from changing the mix. Reject unsupported lengths before allocating.
    with wave.open(str(path),"rb") as w:
        if w.getnframes()>32*w.getframerate() or w.getcomptype()!="NONE":
            raise Refused("Tệp tiếng quá dài hoặc bị nén")
        if w.getsampwidth()==2 and w.getframerate()==RATE and w.getnchannels()==channels:
            return np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,channels).astype("float32")/32768
    buf=sp.check_output([FFMPEG,"-v","error","-nostdin","-threads","1","-i",path,"-vn",
                         "-ar",str(RATE),"-ac",str(channels),"-f","f32le","pipe:1"],timeout=20)
    return np.frombuffer(buf,dtype="<f4").reshape(-1,channels)


def compose(cuts,brief,root):
    total=brief["frames"]*RATE//FPS
    speech=[(c,c["voice"]) for c in cuts if c.get("voice")]
    cues=[dict(start=v["at"]/FPS,end=(v["at"]+v["frames"])/FPS,text=c["text"],line=c["line"])
          for c,v in speech]
    if not speech and not brief.get("music"):
        return None,cues
    buf=np.zeros((total,2),dtype="float32")
    if brief.get("music"):
        from .ad_music import make_bed
        music=Path(root)/"score.wav"
        markers=[{"ordinal":i+1,"start":c["at"]/FPS} for i,c in enumerate(cuts)]
        make_bed(music,total/RATE,brief.get("style","premium"),markers,cues,bool(cues))
        bed=decode(music,2)
        if abs(len(bed)-total)>2:
            raise Refused("Nền nhạc sai thời lượng")
        buf[:min(total,len(bed))]+=bed[:total]
    for c,v in speech:
        arr=decode(v["path"],1)
        a=v["at"]*RATE//FPS
        end=a+len(arr)
        if end>total or end>(c["at"]+c["frames"])*RATE//FPS or not len(arr):
            raise Refused("Giọng vượt mốc dựng")
        buf[a:end]+=arr*np.float32(2**-.5)
    peak=float(np.max(np.abs(buf)))
    if not np.isfinite(peak) or peak<.0001:
        raise Refused("Không đo được mức tiếng")
    if peak>.94:
        buf*=np.float32(.94/peak)
    return np.rint(buf*32767).astype("<i2").tobytes(),cues
