import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import audit, service, regression, research
from .board import Board
from .common import STATE, RUNTIME, WEIGHTS, HEBRUS, Refused, Wait
from .governor import Mac


def emit(o):
    print(json.dumps(o,ensure_ascii=False,indent=2),flush=True)


def main():
    ap=argparse.ArgumentParser(prog="./ca-map",description="Cá Mập V4 · Bốn vai, một lượt tính toán nặng")
    commands=ap.add_subparsers(dest="action",required=True)
    commands.add_parser("storage",help="Dung lượng từng kho và trần của Cá Mập")
    commands.add_parser("doctor",help="Đọc điều kiện máy và đường dẫn công cụ")
    commands.add_parser("list",help="Liệt kê dự án")
    commands.add_parser("replay",help="Tạo ca dựng lại TeaShell tách biệt")
    bench_cmd=commands.add_parser("bench",help="Kiểm 60 dải hình trong kho riêng")
    bench_cmd.add_argument("--seconds",type=int,default=0,help="0 chỉ đọc kết quả đã có")
    bench_cmd.add_argument("--foreground",action="store_true")
    bench_cmd.add_argument("--gemma",action="store_true",help="Kho quan sát Gemma riêng, không chấm thay Critic")
    web=commands.add_parser("studio",help="Mở phòng duyệt trên máy")
    web.add_argument("--port",type=int,default=8846)
    web.add_argument("--open",action="store_true")
    recover=commands.add_parser("retry",help="Chạy lại một tác vụ bị lỗi tiến trình")
    recover.add_argument("project")
    recover.add_argument("task")
    add=commands.add_parser("create",help="Giao đề JSON")
    add.add_argument("file")
    add.add_argument("--repeat",action="store_true")
    update=commands.add_parser("revise")
    update.add_argument("project")
    update.add_argument("rev",type=int)
    update.add_argument("file")
    for action in ("pause","resume","show","history","evidence","stats","research","usage"):
        sub=commands.add_parser(action)
        sub.add_argument("project")
    audit_cmd=commands.add_parser("shadow",help="Kiểm một bản 3.1 mà không thay tệp")
    audit_cmd.add_argument("sample",choices=["tea","cover"])
    ev=commands.add_parser("evaluate",help="Nghiệm thu tự chủ trên 20 đề × 3 lượt")
    evs=ev.add_subparsers(dest="operation",required=True)
    evs.add_parser("register").add_argument("file")
    evs.add_parser("report")
    lab=commands.add_parser("study",help="Tạo thí nghiệm, chấm ẩn danh, duyệt hoặc hoàn tác")
    sub=lab.add_subparsers(dest="operation",required=True)
    freeze=sub.add_parser("freeze")
    freeze.add_argument("project")
    freeze.add_argument("weight",type=float)
    for what in ("start","collect","vote","report","activate","rollback"):
        x=sub.add_parser(what)
        x.add_argument("skill")
        if what=="start":
            x.add_argument("file")
        if what in ("collect","vote"):
            x.add_argument("product")
        if what=="vote":
            x.add_argument("judge")
            x.add_argument("preference",choices=["A","B","draw"])
            x.add_argument("scores",type=int,nargs=10)
        if what=="activate":
            x.add_argument("--owner-approve",action="store_true")
        if what=="rollback":
            x.add_argument("reason")
    run=commands.add_parser("run",help="Chạy hàng đợi, tự dừng khi hết việc")
    run.add_argument("--seconds",type=int,default=300)
    mode=run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--foreground",action="store_true",help="Chạy theo yêu cầu, vẫn giữ ngưỡng RAM và cấp điện")
    mode.add_argument("--background",action="store_true",help="Cho phép tác vụ nhẹ khi đang làm việc")
    run.add_argument("--observe",action="store_true",help="Đọc thêm dải hình ở bản đối chứng")
    args=ap.parse_args()
    a=args.action
    if a=="studio":
        from .web import serve
        return serve(args.port,args.open)
    if a=="bench":
        from . import bench,observer_trial
        suite=observer_trial if args.gemma else bench
        return emit(suite.execute(args.seconds,args.foreground))
    b=Board()
    try:
        if hasattr(args,"project"):
            p=service.short(b,args.project)
        if a=="evaluate":
            from . import autonomy
            return emit(autonomy.register(b,args.file) if args.operation=="register" else autonomy.report(b))
        if a=="study":
            from . import study
            study.init(b)
            op=args.operation
            if op=="freeze":
                return emit({"skill":study.freeze_proposal(b,p,args.weight)})
            key=args.skill
            if op=="start":
                return emit(study.start(b,key,args.file))
            if op=="collect":
                study.collect(b,key,args.product)
                return emit({"stage":"voting","viewer":"http://127.0.0.1:8846/study/"+key})
            if op=="vote":
                study.vote(b,key,args.product,args.judge,args.preference,[args.scores[:5],args.scores[5:]])
            if op=="activate":
                study.activate(b,key,args.owner_approve)
            if op=="rollback":
                research.quarantine(b,key,args.reason)
            return emit(research.report(b,key))
        if a=="storage":
            from .storage import inventory
            return emit(inventory(STATE,models=True))
        if a=="doctor":
            snap=asdict(Mac(STATE).sample())
            paths=[HEBRUS,WEIGHTS,RUNTIME/".vlm/bin/python",RUNTIME/"models/vlm4/model.safetensors",
                   RUNTIME/"models/ggml-small-q5_1.bin",RUNTIME/"bin/vision",
                   RUNTIME/"models/siglip/vision_model_quantized.onnx",RUNTIME/"models/vietnamese/runtime/bin/python"]
            from . import gemma
            emit(dict(system=snap,checks={str(path):path.is_file() for path in paths},
                      observers={"gemma":dict(verified=gemma.ready(),shadow_only=True,
                                     revision=gemma.MANIFEST["revision"])}))
        elif a=="retry":
            b.retry_failed(p,args.task)
            emit({"ready":args.task})
        elif a=="create":
            emit({"project":service.create(b,args.file,repeat=args.repeat)})
        elif a=="revise":
            service.update(b,p,args.rev,args.file)
            emit(service.snapshot(b,p))
        elif a=="list":
            emit([{k:v for k,v in service.snapshot(b,row["id"],verify=True).items()
                   if k in ("id","name","mode","rev","status","master")} for row in b.db.execute("SELECT id FROM project WHERE json_extract(brief,'$.study') IS NULL AND json_extract(brief,'$.evaluation') IS NULL ORDER BY created DESC")])
        elif a=="show":
            emit(service.snapshot(b,p,verify=True))
        elif a=="history":
            emit(b.history(p))
        elif a=="replay":
            emit({"project":regression.ensure_trial(b)})
        elif a=="shadow":
            emit({"project":service.shadow(b,args.sample)})
        elif a=="evidence":
            if json.loads(b.project(p)["brief"])["mode"]!="shadow":
                raise Refused("Dùng show để xem dự án dựng")
            emit(audit.audit_report(b,p))
        elif a=="usage":
            from .ledger import usage
            emit(usage(b,p))
        elif a=="stats":
            emit(research.counts(b,p))
        elif a=="research":
            emit({"task":research.propose(b,p,"Chỉ phân tích dữ liệu kiểm định")})
        elif a in ("pause","resume"):
            b.pause(p,a=="pause")
            emit({"project":p,"paused":bool(b.project(p)["paused"])})
        elif a=="run":
            if args.seconds<1:
                raise Refused("Thời gian chờ phải dương")
            rows=service.loop(b,foreground=args.foreground,background=args.background,
                              seconds=args.seconds,observe=args.observe,notify=emit)
            emit({"turns":len(rows)})
    finally:
        b.close()


if __name__=="__main__":
    try:
        main()
    except (Refused,Wait,OSError,ValueError,KeyError) as ex:
        print(str(ex),file=sys.stderr)
        sys.exit(2)
