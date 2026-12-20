"""Isolated media worker. It never receives the expected action or the brief."""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path

from .common import FFMPEG, FFPROBE, RUNTIME, dumps, read, sha


def probe(src):
    result=json.loads(sp.check_output(
        [FFPROBE,"-v","error","-show_streams","-show_format","-of","json",str(src)],timeout=15))
    streams=result["streams"]
    videos=[v for v in streams if v["codec_type"]=="video" and not v.get("disposition",{}).get("attached_pic")]
    audio=next((a for a in streams if a["codec_type"]=="audio"),{})
    if len(videos)!=1:
        raise ValueError("Cần đúng một luồng hình")
    v=videos[0]
    seconds=float(v.get("duration") or result.get("format",{}).get("duration",0))
    if not math.isfinite(seconds) or seconds<=0:
        raise ValueError("Chưa đọc được thời lượng")
    return dict(seconds=seconds,frames=int(v.get("nb_frames",0)),width=v["width"],height=v["height"],
                fps=v["avg_frame_rate"],video=v["codec_name"],audio=audio.get("codec_name"),
                audio_seconds=float(audio.get("duration",0)),time_base=v["time_base"],
                rotation=next((x["rotation"] for x in v.get("side_data_list",[]) if "rotation" in x),0))


def strip(src, a, b, dest, *, crop=None):
    if not 0<=a<b or b-a>12:
        raise ValueError("Khoảng quan sát không hợp lệ")
    from .framing import display_size
    w,h=display_size(probe(src))
    spatial=""
    if crop:
        x,y,cw,ch=crop
        if not (0<=x<x+cw<=w and 0<=y<y+ch<=h):
            raise ValueError("Vùng kiểm tra ngoài khung hình")
        w,h=cw,ch
        spatial=f"crop={cw}:{ch}:{x}:{y},"
    # Preserve exact bytes on portrait legacy samples. Fit other input shapes
    # without stretching the product or changing the chronological reading order.
    if w/h>.64:
        cell=f"{min(340,round(168*w/h/2)*2)}:168" if w>=h else f"168:{round(168*h/w/2)*2}"
    else:
        cell="168:298"
    # This exact filter also allows reuse of a signed, legacy strip by byte identity.
    sp.run([shutil.which("ffmpeg") or FFMPEG,"-v","error","-nostdin","-threads","2",
            "-ss",str(a),"-t",str(b-a),"-i",str(src),"-an","-vf",f"fps={6/(b-a)},{spatial}scale={cell},tile=6x1",
            "-frames:v","1","-q:v","2",str(dest)],check=True,timeout=25)
    if not dest.is_file() or dest.stat().st_size==0:
        raise ValueError("Không trích được sáu hình")
    return dict(start=a,end=b,sha256=sha(dest),file=dest.name)


def foreground_box(width,height,source):
    """Invert the fixed fit() letterbox for a landscape original on a vertical canvas."""
    sw,sh=source
    if min(width,height,sw,sh)<=0:
        raise ValueError("Kích thước khung hình không hợp lệ")
    if sw<sh or sw*height<=width*sh:
        return None
    h=2*int((width*sh/sw)//2)
    if h<16:
        raise ValueError("Vùng hình chính quá mỏng để kiểm tra")
    return [0,2*int(((height-h)*.42)//2),width,h]


def analyze(q, src, target):
    meta=probe(src)
    # Decode to the end. Corrupt packets must not be silently accepted by ffprobe.
    sp.run([FFMPEG,"-v","error","-xerror","-nostdin","-threads","2","-i",src,
            "-map","0:v:0","-map","0:a:0?","-f","null","-"],check=True,timeout=150)
    strips=[]
    for i,(a,b) in enumerate(q["ranges"]):
        if b>meta["seconds"]+.01:
            raise ValueError("Quan sát quá cuối phim")
        row=strip(src,a,b,target/f"view-{i:03d}.jpg")
        if q.get("source_sizes"):
            box=foreground_box(meta["width"],meta["height"],q["source_sizes"][i])
            if box:
                focused=strip(src,a,b,target/f"picture-{i:03d}.jpg",crop=box)
                row.update(picture=focused["sha256"],box=box)
        strips.append(row)
    return dict(media=meta,strips=strips,decoded=True)


def transcribe(q,src,target):
    exe=shutil.which("whisper-cli")
    if not exe:
        raise ValueError("Chưa có whisper-cli")
    model=RUNTIME/"models/ggml-small-q5_1.bin"
    # WAV goes through memory, never into the project folder.
    if probe(src)["seconds"]>120:
        raise ValueError("Chia tiếng thành khối trước khi nhận dạng")
    wav=sp.check_output([FFMPEG,"-v","error","-nostdin","-threads","2","-i",src,
                         "-vn","-ar","16000","-ac","1","-c:a","pcm_s16le","-f","wav","pipe:1"],timeout=30)
    out=target/"heard"
    sp.run([exe,"-ng","-t","3","-l","vi","-m",model,"-ojf","-of",out,"-f","-"],
           input=wav,check=True,timeout=150,stdout=sp.DEVNULL)
    rows=read(out.with_suffix(".json"))["transcription"]
    heard=[]
    for r in rows:
        heard.append(dict(start=r["offsets"]["from"]/1000,end=r["offsets"]["to"]/1000,
                          text=r["text"].strip(),
                          words=[(x["offsets"]["from"]/1000,x["offsets"]["to"]/1000,x["text"])
                                 for x in r.get("tokens",[]) if not x["text"].startswith("[")]))
    return dict(model=model.name,sha256=sha(model),pcm_hash=hashlib.sha256(wav).hexdigest(),heard=heard)


def main(q):
    src=Path(q["source"])
    if sha(src)!=q["sha256"]:
        raise ValueError("Nội dung tệp đã thay đổi")
    op={"measure":analyze,"listen":transcribe}[q["op"]]
    result=op(q,src,Path(q["target"]))
    if sha(src)!=q["sha256"]:
        raise ValueError("Tệp thay đổi trong lúc kiểm tra")
    return dict(result,artifact=q["sha256"])


if __name__=="__main__":
    print(dumps(main(json.load(sys.stdin))))
