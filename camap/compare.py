"""Exact decoded stream comparisons without writing uncompressed media to disk."""
from .common import FFMPEG, sha, dumps, Refused
import json
import subprocess as sp
import sys


def fingerprint(ref):
    src=ref["path"]
    if sha(src)!=ref["sha256"]:
        raise Refused("Sai dấu đầu vào đối chứng")
    lines=sp.check_output([FFMPEG,"-nostdin","-v","error","-xerror","-threads","2","-i",src,
                            "-map","0:v:0","-map","0:a:0?","-c:v","rawvideo","-threads:v","1",
                            "-c:a","pcm_s16le","-f","streamhash","-hash","sha256","pipe:1"],timeout=45,text=True)
    if sha(src)!=ref["sha256"]:
        raise Refused("Đầu vào đổi giữa lượt")
    return {s.split(",")[1]:s.split("=")[1] for s in lines.strip().splitlines()}


if __name__=="__main__":
    a,b=map(fingerprint,json.load(sys.stdin)["compare"])
    print(dumps(dict(warm=a,full=b,identical=a==b and "v" in a and "a" in a)))
