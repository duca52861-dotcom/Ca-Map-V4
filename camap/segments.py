"""Verified, reusable video-only previews. No path from an intake manifest is a cache path."""
from __future__ import annotations
from pathlib import Path
import json
import subprocess as sp

from .common import FFMPEG, Refused, digest, sha
from .inspect_media import probe
from .framing import fit
from .timeline import FPS


def previous(board,project):
    files={}
    for row in board.db.execute("SELECT outcome FROM task WHERE project=? AND op='preview' "
                                "AND state='closed' ORDER BY created DESC",(project,)):
        data=json.loads(row["outcome"])
        for ref in data.get("files",[]):
            file=Path(ref["path"])
            if file.name.startswith("v-") and file.suffix==".mp4" and file.resolve().is_relative_to(board.root/project):
                files.setdefault(file.stem[2:],ref)
    return files


def video_key(c,close,version):
    return digest(["portrait/540/v1",version,c["source_hash"],c["in_ms"],c["frames"],c["text"],close])


def assemble_segments(req,root,captions):
    b,edl=req["brief"],req["edl"]
    cached=req.get("segments",{})
    from . import titles
    version=digest([titles.preset(b),sha(titles.__file__),sha(Path(__file__).with_name("render.py")),sha(__file__),sha(Path(__file__).with_name("framing.py")),
                   str(FFMPEG),Path(FFMPEG).stat().st_mtime_ns,FPS])
    cuts=edl["cuts"]
    manifest=["ffconcat version 1.0"]
    stats={"created":[],"reused":[]}
    for i,c in enumerate(cuts):
        last=i==len(cuts)-1
        key=video_key(c,last,digest([version,c["line"]]))
        old=cached.get(key)
        if old and Path(old["path"]).is_file() and sha(old["path"])==old["sha256"]:
            video=Path(old["path"])
            stats["reused"].append(key)
        else:
            src=b["assets"][b["shots"][c["shot"]]["asset"]]["path"]
            cap=root/f"part-{i}.ass"
            captions([dict(c,at=0)],cap,close=last)
            video=root/("v-"+key+".mp4")
            vf=(f"setpts=PTS-STARTPTS,fps={FPS},trim=end_frame={c['frames']},"
                +fit(b["assets"][b["shots"][c["shot"]]["asset"]],540,960,i)+
                f",settb=1/{FPS},setpts=N,ass={cap.name}")
            sp.run([FFMPEG,"-nostdin","-v","error","-xerror","-n","-threads","2",
                    "-ss",str(c["in_ms"]/1000),"-t",str(c["frames"]/FPS+.1),"-i",src,
                    "-an","-filter_threads","2","-vf",vf,"-r",str(FPS),"-frames:v",str(c["frames"]),
                    "-c:v","libx264","-threads","4","-bf","0","-preset","veryfast","-crf","18",
                    "-pix_fmt","yuv420p","-video_track_timescale","30000",video],check=True,cwd=root,timeout=45)
            stats["created"].append(key)
        info=probe(video)
        if info["frames"]!=c["frames"] or info["width"]!=540 or info["height"]!=960:
            raise Refused("Đoạn xem thử sai mốc hoặc kích thước")
        if "\n" in str(video) or "\r" in str(video):
            raise Refused("Đường dẫn kho dựng không hợp lệ")
        escaped=str(video).replace("'","'\\''")
        manifest.append("file '"+escaped+"'")
        manifest.append(f"duration {c['frames']/FPS:.9f}")
    listing=root/"join.txt"
    listing.write_text("\n".join(manifest)+"\n")
    return listing,stats
