"""Read-only source ingestion, ranked candidates and per-shot evidence."""
from __future__ import annotations
import json
from pathlib import Path
import re
import sys

from .common import ROOT, RUNTIME, STATE, Refused, Wait, MIB, digest, dumps, read, sha
from .audit import DOMAINS
from .editor import voice_revision
from .governor import Load
from .inspect_media import probe
from .worker import Job

ACCEPT={".mp4",".mov",".m4v",".mkv",".webm",".avi",".ogv"}
VOICES=("Adam","Trúc Ly","Thiện Minh","Mỹ Duyên","Quang Sơn","Ngọc Trân")


def text(v, n=110):
    if not isinstance(v,str) or not v.strip() or len(v)>n or re.search(r"[{}\\\x00-\x1f]|<\||\|>",v):
        raise Refused("Câu rỗng, quá dài hoặc chứa ký tự điều khiển")
    return v.strip()


def source_files(items):
    files=[]
    for item in items:
        p=Path(item).expanduser().resolve(strict=True)
        if p.is_dir():
            files.extend(sorted(x for x in p.iterdir() if x.is_file() and not x.is_symlink()
                                and x.suffix.lower() in ACCEPT and p in x.resolve().parents))
        elif p.is_file() and p.suffix.lower() in ACCEPT:
            files.append(p)
        else:
            raise Refused("Chưa hỗ trợ nguồn "+p.name)
    if not files:
        raise Refused("Chưa có clip gốc hợp lệ")
    return list(dict.fromkeys(files))


def sequence_rules(cfg,assets,limit):
    """Optional editorial constraints apply only to newly submitted briefs."""
    if "sequence" not in cfg:
        return {}
    rules=cfg["sequence"]
    if not isinstance(rules,dict) or set(rules)-{"min_sources","forward","compare_last","result_at_end"}:
        raise Refused("Quy tắc phối cảnh không hợp lệ")
    count=rules.get("min_sources",1)
    if type(count)!=int or count<1 or count>min(len(assets),limit):
        raise Refused("Không đủ clip gốc khác nhau cho số nguồn yêu cầu")
    if any(type(rules.get(k,False))!=bool for k in ("forward","compare_last","result_at_end")):
        raise Refused("Quy tắc thứ tự phải là đúng hoặc sai")
    if rules.get("compare_last") and count<2:
        raise Refused("Cần ít nhất hai nguồn để đối chiếu hai cảnh cuối")
    result=dict(min_sources=count,forward=rules.get("forward",False),
                compare_last=rules.get("compare_last",False))
    if rules.get("result_at_end"):
        if not result["compare_last"] or not result["forward"]:
            raise Refused("Cần so hai cảnh cuối và giữ trình tự nguồn")
        result["result_at_end"]=True
    return {"sequence":result}


def intake(cfg, base):
    """No shell fragments, graph picks or roles are accepted from an input manifest."""
    if not isinstance(cfg,dict) or not isinstance(cfg.get("sources"),list) or not cfg["sources"]:
        raise Refused("Chưa giao clip nguồn")
    if not isinstance(cfg.get("lines"),list) or not all(isinstance(line,dict) and
            {"id","actions","text"}<=line.keys() for line in cfg["lines"]):
        raise Refused("Thiếu lời hoặc dữ kiện hình cần kiểm")
    files=source_files([Path(base)/s for s in cfg["sources"]])
    assets={}
    for path in files:
        if path.resolve().is_relative_to(STATE/"public-eval"/"computational-only"):
            raise Refused("Tư liệu chỉ dành cho đo tải máy, không dùng để dựng quảng cáo")
        h=sha(path)
        if h in assets:
            continue
        m=probe(path)
        assets[h]=dict(path=str(path),sha256=h,duration_ms=int(m["seconds"]*1000),media=m)
    classes=cfg.get("classes",DOMAINS.get(cfg.get("domain")))
    if not isinstance(classes,dict) or not 2<=len(classes)<=12 or any(not re.fullmatch("[A-WYZ]",k) for k in classes):
        raise Refused("Cần từ 2 đến 12 mã hành động A–Z, X dành cho chưa rõ")
    classes={k:text(v,160) for k,v in classes.items()}
    lines={}
    for line in cfg["lines"]:
        k=text(line["id"],28)
        if k in lines or not re.fullmatch(r"[a-zA-Z][a-zA-Z_0-9]*",k):
            raise Refused("Mã câu sai hoặc trùng")
        actions=line["actions"]
        if not isinstance(actions,list) or not actions or not set(actions)<=classes.keys():
            raise Refused("Chưa có loại hình phù hợp cho "+k)
        words=text(line["text"],96)
        lower=max(30,int(line.get("min_frames",0)),round(len(words.split())*8.5))
        lines[k]=dict(text=words,actions=actions,min_frames=lower)
        if "at" in line:
            if type(line["at"])!=int or line["at"]<0:
                raise Refused("Mốc khóa thời gian cần là khung nguyên")
            lines[k]["at"]=line["at"]
    if not 2<=len(lines)<=12 or "cta" not in lines or "hook" not in lines:
        raise Refused("Cần câu mở hook và câu kết cta")
    lines["cta"]["min_frames"]=max(60,lines["cta"]["min_frames"])
    secs=cfg["seconds"]
    if type(secs)!=int or not 15<=secs<=30 or sum(x["min_frames"] for x in lines.values())>secs*30:
        raise Refused("Cần 15–30 giây và đủ khoảng để đọc các câu đã khóa")
    if sum(a["duration_ms"] for a in assets.values())<secs*1000:
        raise Refused("Tổng thời lượng nguồn khác nhau không đủ để dựng mà không lặp")
    if len(set(lines["hook"]["actions"]))<2:
        raise Refused("Cần cho phép hai kiểu hình khác nhau để mở hai phương án")
    # A lower bound independent of model decisions. Every locked line has to fit
    # in chronological order, even before speech durations are measured.
    ordered_lines=["hook",*(k for k in lines if k not in ("hook","cta")),"cta"]
    cursor=0
    for name in ordered_lines:
        line=lines[name]
        start=line.get("at",cursor)
        if start<cursor or (name=="hook" and start!=0):
            raise Refused("Các mốc chữ đã khóa xung đột")
        cursor=start+line["min_frames"]
    if cursor>secs*30:
        raise Refused("Không đủ thời gian sau mốc chữ đã khóa")
    voice=cfg.get("voice")
    if voice is not None and voice not in VOICES:
        raise Refused("Giọng chưa được xác nhận")
    ordered=cfg.get("ordered",[])
    if not isinstance(ordered,list) or any(not isinstance(c,list) or not set(c)<=classes.keys() for c in ordered):
        raise Refused("Chuỗi hành động ngoài từ điển")
    if not cfg.get("style","premium") in ("clean","premium","pop"):
        raise Refused("Phong cách không hợp lệ")
    if type(cfg.get("picture_check",False))!=bool:
        raise Refused("Thiếu cấu hình kiểm tra khung hình")
    product=text(cfg["product"],80)
    if not any(product.casefold() in v["text"].casefold() for v in lines.values()):
        raise Refused("Thiếu tên sản phẩm đã khóa trong các câu chữ")
    return dict(name=product,brand=text(cfg.get("brand",product),80),goal=text(cfg["goal"],300),
                domain=cfg.get("domain","custom"),scope="local",mode="production",assets=assets,
                lines=lines,classes=classes,ordered=ordered,shots={},frames=secs*30,
                hook="hook",cta="cta",required=list(lines),voice=voice,style=cfg.get("style","premium"),
                engine_version=voice_revision() if voice else None,music=bool(cfg.get("music",True)),
                cut_count=[len(lines),min(16,secs)],catalog_revision="siglip2-q8/4",direction_format=2,
                **({"picture_check":True} if cfg.get("picture_check") else {}),
                **sequence_rules(cfg,assets,min(16,secs)))


def parts(brief):
    for asset in brief.get("source_order",brief["assets"]):
        d=brief["assets"][asset]
        for start in range(0,d["duration_ms"],60000):
            yield dict(source=d["path"],sha256=asset,start_ms=start,
                       end_ms=min(start+60000,d["duration_ms"]),classes=brief["classes"],
                       version=brief["catalog_revision"])


def index_job(q,tmp):
    data=dict(q,mode="index",target=str(tmp))
    return Job([sys.executable,"-B","-m","camap.retrieval"],Load(.65,"light",write=1*MIB),
               stdin=dumps(data).encode(),cwd=ROOT),json.loads


def search_job(q,tmp):
    root=RUNTIME/"models/siglip"
    if any(not (root/x).is_file() for x in ("text_model_quantized.onnx","vision_model_quantized.onnx","tokenizer.json")):
        raise Wait("Chờ SigLIP 2","wait_model")
    return Job([sys.executable,"-B","-m","camap.retrieval"],Load(1.25,"edit",write=1*MIB),
               stdin=dumps(dict(q,mode="search",target=str(tmp))).encode(),cwd=ROOT),json.loads


def select_pool(rows,classes,limit=12):
    """Diversify the first pass by visual similarity and source, then expand coverage."""
    result=[]
    for key in classes:
        candidates=sorted(rows,key=lambda r:(-r["scores"][key],r["id"]))
        selected=[]
        for cap in (1,3,limit):
            for r in candidates:
                if len(selected)>=limit:
                    break
                if r in selected or sum(x["asset"]==r["asset"] for x in selected)>=cap:
                    continue
                if any((int(x["phash"],16)^int(r["phash"],16)).bit_count()<5 for x in selected):
                    continue
                selected.append(r)
        result.extend(x["id"] for x in selected)
    return list(dict.fromkeys(result))
