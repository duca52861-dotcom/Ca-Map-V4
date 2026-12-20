"""Offline adapter. A verified immutable model goes to Hebrus AUTO, no second LLM."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .agents import SHA35
from .common import HEBRUS, WEIGHTS, RUNTIME, sha


def main(payload):
    tokenizer=RUNTIME/"models/vlm4/tokenizer.json"
    prompt=payload["prompt"]
    n=int(subprocess.check_output([RUNTIME/".vlm/bin/python","-s","-B","-c",
        "from tokenizers import Tokenizer;import sys;"
        "print(len(Tokenizer.from_file(sys.argv[1]).encode(sys.stdin.read(),add_special_tokens=False).ids))",
        tokenizer],input=prompt.encode(),timeout=25))
    if n>8192:
        raise ValueError("Tách đề lớn trước khi chạy 35B")
    state=WEIGHTS.stat()
    identity=f"{state.st_dev}-{state.st_ino}-{state.st_size}-{state.st_mtime_ns}-{state.st_ctime_ns}"
    cache=Path.home()/"Library/Caches/CaMap-V4"
    cache.mkdir(mode=0o700,parents=True,exist_ok=True)
    record=cache/"verified-35B"
    if not record.exists() or record.read_text()!=identity+SHA35:
        if sha(WEIGHTS)!=SHA35 or WEIGHTS.stat().st_mtime_ns!=state.st_mtime_ns:
            raise ValueError("Trọng số không đúng dấu kiểm")
        record.write_text(identity+SHA35)
    # Replace the adapter in-place so a stop signal targets Hebrus directly.
    # The supervisor owns the temporary prompt and unlinks it on process exit.
    prompt_file=Path(payload["workspace"])/"ask.txt"
    budget=payload["budget"]
    prompt_file.write_text(prompt,encoding="utf-8")
    os.chdir(HEBRUS.parent)
    os.execv(HEBRUS,[HEBRUS,"-m",WEIGHTS,"--nothink","--temp","0","--seed",str(payload.get("seed",37)),
        "--ctx",str(n+budget+1),"--prompt-file",prompt_file,"-n",str(budget)])


if __name__=="__main__":
    sys.exit(main(json.load(sys.stdin)))
