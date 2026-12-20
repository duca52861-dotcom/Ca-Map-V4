"""Storage attribution and reservation ceilings. No automatic removal of original or approved files."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import os
import time

from .common import GIB, MIB, RUNTIME, STATE, WEIGHTS, Wait

LIMITS={k:v*GIB for k,v in dict(models=80,memory=30,references=70,cache=100,working=80).items()}
CACHE_SUFFIXES={".jpg",".jpeg",".png",".wav",".ass",".npy",".npz",".vtt"}
METADATA_SUFFIXES={".json",".jsonl",".sqlite3",".sqlite3-wal",".sqlite3-shm",".log",".txt"}
JOBS={"preview":"working","export":"working","index":"memory","search":"memory",
      "measure":"cache","voice":"cache","audit":"cache","inspect":"cache","listen":"memory"}


def category(rel):
    if rel.parts[0]=="models":
        return "models"
    if rel.parts[0] in ("public-eval","sources"):
        return "references"
    if any(x.endswith(".partial") for x in rel.parts):
        return "working"
    if rel.suffix in METADATA_SUFFIXES:
        return "memory"
    if rel.suffix in CACHE_SUFFIXES or rel.name.startswith("v-"):
        return "cache"
    return "working"


def walk(root):
    if not root.exists():
        return
    if root.is_file():
        yield root
        return
    for base,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=[x for x in dirs if not (Path(base)/x).is_symlink()]
        for name in files:
            path=Path(base)/name
            if not path.is_symlink():
                yield path


def inventory(root=STATE,models=False):
    root=Path(root)
    sums=Counter()
    seen=set()
    folders=[root]
    if models:
        folders.extend([RUNTIME/"models",WEIGHTS])
    for folder in folders:
        for path in walk(folder):
            try:
                st=path.stat()
            except FileNotFoundError:
                continue
            if (st.st_dev,st.st_ino) in seen:
                continue
            seen.add((st.st_dev,st.st_ino))
            sums[category(path.relative_to(root)) if folder==root else "models"]+=st.st_size
    return {k:dict(bytes=sums[k],limit=limit,remaining=limit-sums[k])
            for k,limit in LIMITS.items() if models or k!="models"}


def check_quota(inventory,op,amount):
    bucket=JOBS.get(op,"memory")
    # A preview may produce both reusable segments and the assembled video.
    affected=[bucket]+(["cache"] if op in ("preview","export") else [])
    for name in affected:
        missing=amount-inventory[name]["remaining"]
        if missing>0:
            raise Wait(f"Kho {name} cần thu hồi {missing} byte trước khi làm {op}","wait_disk",retry=60)


class Reservations:
    def __init__(self,root):
        self.root=STATE if Path(root).is_relative_to(STATE) else Path(root)
        self.updated=-1e9
        self.snapshot=None

    def reserve(self,op,amount):
        # Check only at actual admission, not for every RAM/idle poll.
        if time.monotonic()-self.updated>15 or self.snapshot is None:
            self.snapshot=inventory(self.root)
            self.updated=time.monotonic()
        check_quota(self.snapshot,op,amount)
        self.snapshot[JOBS.get(op,"memory")]["remaining"]-=amount
        if op in ("preview","export"):
            self.snapshot["cache"]["remaining"]-=amount
