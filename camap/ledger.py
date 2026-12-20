"""Per-project accounting. Files retained, billed logical bytes and I/O samples are separate."""
from collections import Counter, defaultdict
import datetime
import json
import os
from pathlib import Path

from .common import GIB
from .decisions import output


def usage(b,p):
    project=b.project(p)
    root=b.root/p
    kept=Counter()
    seen=set()
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            st=path.stat()
        except FileNotFoundError:
            continue
        if (st.st_dev,st.st_ino) in seen:
            continue
        seen.add((st.st_dev,st.st_ino))
        group=("partial" if any(seg.endswith(".partial") for seg in path.parts) else
               "master" if path.name=="master.mp4" else "segments" if path.name.startswith("v-") else "preview" if path.name=="preview.mp4"
               else "sound" if path.suffix==".wav" else "images" if path.suffix in (".jpg",".png") else "metadata")
        kept[group]+=st.st_size
    days=defaultdict(Counter)
    samples=[]
    seen_events=set()
    for e in b.db.execute("SELECT at,kind,data,task FROM event WHERE project=? ORDER BY seq",(p,)):
        d=json.loads(e["data"])
        date=datetime.datetime.fromtimestamp(e["at"]).date().isoformat()
        day=days[date]
        if e["kind"]=="running":
            day["reserved"]+=d.get("reserved",0)
        if e["kind"]=="recovered":
            day["interruption_estimate"]+=d["charged_estimate"]
        for k in ("aux","kept","observed"):
            day[k]+=d.get(k,0)
        if d.get("metrics"):
            samples.append(d["metrics"])
            seen_events.add(e["task"])
        if e["kind"]=="reused":
            day["reused"]+=1
    tasks=b.db.execute("SELECT * FROM task WHERE project=?",(p,)).fetchall()
    for t in tasks:
        if t["id"] not in seen_events and output(t).get("metrics"):
            samples.append(output(t)["metrics"])
    total=project["aux"]
    return dict(project=p,revision=project["rev"],retained_bytes=dict(kept),retained_total=sum(kept.values()),
        aux_charged=total,final_charged=project["kept"],observed_writes=project["observed"],
        observed_reads=sum(m.get("observed_reads",0) for m in samples),
        peak_group=max([m.get("peak_group",0) for m in samples]+[0]),
        peak_swap_growth=max([m.get("peak_swap_growth",0) for m in samples]+[0]),
        wall_sampled_s=round(sum(m.get("wall_s",0) for m in samples),3),
        above_budget=max(0,total-GIB),daily=dict(days),
        notes=["Byte tệp phụ gồm cả phần lỗi và dự trù phục hồi, chưa phân bổ SQLite dùng chung.",
               "I/O lấy mẫu theo tiến trình có thể thiếu lượt ngắn và dữ liệu trước khi bật lưu mẫu.",
               "Không cộng các số này với nhau hoặc quy đổi thành độ mòn SSD."])
