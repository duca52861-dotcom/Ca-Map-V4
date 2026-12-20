"""A single render reads original clips directly. All paths supplied by trusted handlers."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess as sp
import sys

from .common import FFMPEG, ROOT, Refused, digest, dumps, sha
from .inspect_media import probe
from .framing import fit
from .timeline import FPS, preflight


def stamp(frame):
    t=round(frame*100/FPS)
    return f"{t//360000}:{t//6000%60:02}:{t//100%60:02}.{t%100:02}"


def captions(cuts, path, *, close=True):
    rows=["[Script Info]","ScriptType: v4.00+","PlayResX: 1080","PlayResY: 1920",
          "WrapStyle: 0","ScaledBorderAndShadow: yes","","[V4+ Styles]",
          "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
          "Style: Line,Arial,63,&H00FFFFFF,&H00FFFFFF,&H51221915,&H00221915,-1,0,0,0,100,100,0,0,3,16,0,2,60,60,325,1",
          "Style: Close,Arial,58,&H00F8F7F0,&H00FFFFFF,&H151B3827,&H001B3827,-1,0,0,0,100,100,0,0,3,22,0,2,60,60,315,1",
          "","[Events]","Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for i,c in enumerate(cuts):
        text=c["text"]
        if not text:
            continue
        if re.search(r"[{}\\\x00-\x1f]",text) or len(text)>96:
            raise Refused("Câu chữ chưa sẵn sàng để đặt trên hình")
        a,b=stamp(c["at"]),stamp(c["at"]+c["frames"])
        style="Close" if close and i==len(cuts)-1 else "Line"
        rows.append(f"Dialogue: 0,{a},{b},{style},,0,0,0,,{text}")
    path.write_text("\n".join(rows)+"\n",encoding="utf-8")


def render(q):
    b,x,root=q["brief"],q["edl"],Path(q["target"])
    if preflight(b,x):
        raise Refused("Dữ liệu đã đổi trước khi xuất")
    total=b["frames"]/FPS
    final=q["final"]
    reference=bool(q.get("reference"))
    if reference and (final or b.get("mode")!="guided_reference" or b.get("scope")!="development"):
        raise Refused("Tách bản đối chiếu khỏi sản xuất")
    w,h=(1080,1920) if final or reference else (540,960)
    cuts=x["cuts"]
    cap=root/"captions.ass"
    from . import titles
    design=titles.preset(b)
    def subs(items,target,*,close=True):
        if design=="premium-v2":
            titles.write(items,target,stamp)
        else:
            captions(items,target,close=close)
    subs(cuts,cap)
    graph=[]
    args=[FFMPEG,"-hide_banner","-nostdin","-v","error","-xerror","-filter_complex_threads","1","-n"]
    segmented=not final and "segments" in q
    stats={}
    if segmented:
        from .segments import assemble_segments
        manifest,stats=assemble_segments(q,root,subs)
        args+=["-f","concat","-safe","0","-protocol_whitelist","file","-i",manifest]
    for i,c in enumerate([] if segmented else cuts):
        s=b["shots"][c["shot"]]
        src=b["assets"][s["asset"]]["path"]
        # Decode a small margin but retain exactly the authorized frame interval.
        args+=["-threads","2","-ss",str(c["in_ms"]/1000),"-t",str(c["frames"]/FPS+.1),"-i",src]
        graph.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps={FPS},trim=end_frame={c['frames']},"
                     +fit(b["assets"][s["asset"]],w,h,i)+f",setpts=PTS-STARTPTS[v{i}]")
    if not segmented:
        graph.append("".join(f"[v{i}]" for i in range(len(cuts)))+
                 f"concat=n={len(cuts)}:v=1:a=0,fps={FPS},settb=1/{FPS},setpts=N,ass=captions.ass,format=yuv420p[out]")
    from .mix import compose
    audio,cues=compose(cuts,b,root)
    j=1 if segmented else len(cuts)
    if audio:
        args+=["-f","s16le","-ar","48000","-ac","2","-i","pipe:0"]
    if graph:
        args+=["-filter_complex",";".join(graph)]
    args+=["-map","0:v:0" if segmented else "[out]"]
    if audio:
        args+=["-map",f"{j}:a:0","-c:a","aac","-threads:a","1","-ar","48000","-b:a","192k"]
    else:
        args+=["-an"]
    video=root/("master.mp4" if final else "reference.mp4" if reference else "preview.mp4")
    if segmented:
        args+=["-t",str(total),"-c:v","copy","-video_track_timescale","30000","-movflags","+faststart",video]
    else:
        args+=["-r",str(FPS),"-fps_mode","cfr","-t",str(total),"-c:v","libx264","-threads","4","-preset","medium" if final or reference else "veryfast",
           "-crf","16" if final or reference else "18","-pix_fmt","yuv420p","-movflags","+faststart",video]
    sp.run(args,cwd=root,check=True,input=audio,timeout=300)
    meta=probe(video)
    if (meta["frames"]!=b["frames"] or abs(meta["seconds"]-total)>.02 or
        (meta["width"],meta["height"])!=(w,h) or (audio and abs(meta["audio_seconds"]-total)>.05)):
        raise Refused("Bản xuất sai số khung, kích thước hoặc độ dài tiếng")
    if preflight(b,x):
        raise Refused("Tư liệu đổi trong lúc dựng")
    h=sha(video)
    # Only durable input references. Nothing in the EDL points into the partial directory.
    package=dict(timeline=x,request=b,render=meta,artifact=h,speech=cues)
    (root/"edit.json").write_text(json.dumps(package,ensure_ascii=False,indent=2))
    return dict(artifact=h,edl_hash=digest(x),media=meta,speech=cues,kind=video.name,segments=stats)


if __name__=="__main__":
    print(dumps(render(json.load(sys.stdin))))
