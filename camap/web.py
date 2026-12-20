"""A loopback-only review room. Its API never accepts an executable or a file to serve."""
from __future__ import annotations
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess as sp
import threading
import webbrowser

from flask import Flask, abort, g, jsonify, render_template, request, send_file
from werkzeug.serving import make_server

from . import audit, autonomy, control, library, regression, research, service, study
from .board import Board
from .common import Refused, Wait, STATE, GIB, ROOT, sha, dumps
from .decisions import deliverable, file_ref, output, payload, confirm_observations, accept_master
from .governor import Mac


DISPLAY={
    "skin":{"A":"Tán trên da","B":"Nhỏ lên tay","C":"Nhấc ống","D":"Cầm hộp","E":"Chai cạnh cổ tay",
            "F":"Chai và hộp","G":"Nhỏ vào chai"},
    "auto":{"A":"Nhấc góc tấm phủ","B":"Trải trên kính","C":"Bọc gương","D":"Cất vào cốp",
            "E":"Cạo tuyết","F":"Xe đã phủ","G":"Giũ tuyết","H":"Gài vào cửa"}}


def timeline_for(b,t):
    req=payload(t)
    cfg=req.get("brief") or json.loads(b.project(t["project"])["brief"])
    labels=DISPLAY.get(cfg.get("domain"),{})
    def name(c):
        s=cfg["shots"][c["shot"]]
        return labels.get(s["action"],s.get("description","Cảnh minh họa"))
    return [dict(start=c["at"]/30,end=(c["at"]+c["frames"])/30,
                 name=c["text"] or name(c),visual=name(c),source=c["source_hash"][:12]) for c in req["edl"]["cuts"]]


def app_for(root=STATE,port=8846):
    app=Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"]=128*1024
    app.json.ensure_ascii=False
    session_token=secrets.token_urlsafe(32)
    busy=threading.Lock()
    stop=threading.Event()
    process={"error":None,"thread":None}
    host=f"127.0.0.1:{port}"
    sysinfo=Mac(root)

    @app.before_request
    def verify():
        if request.host!=host or request.remote_addr!="127.0.0.1":
            abort(403)
        if request.method!="GET" and (
            request.headers.get("Origin")!="http://"+host
            or not secrets.compare_digest(request.headers.get("X-Ca-Map",""),session_token)):
            abort(403)
        g.b=Board(root)
        p=(request.view_args or {}).get("p")
        if p and any(json.loads(g.b.project(p)["brief"]).get(k) for k in ("study","evaluation")):
            abort(404)

    @app.after_request
    def protect(resp):
        resp.headers["Content-Security-Policy"]=("default-src 'self'; object-src 'none'; base-uri 'none'; "
              "frame-ancestors 'none'; form-action 'self'; style-src 'self'; media-src 'self'")
        resp.headers["X-Content-Type-Options"]="nosniff"
        resp.headers["Cache-Control"]="no-store"
        return resp

    @app.teardown_request
    def close(exc):
        if "b" in g:
            g.b.close()

    def fail(e):
        return jsonify(error=str(e)),400
    for err in (ValueError,TypeError,KeyError,OSError,Refused,Wait,sp.SubprocessError):
        app.register_error_handler(err,fail)

    @app.get("/")
    def room():
        return render_template("index.html",token=session_token,voices=library.VOICES)

    def trials(key):
        study.init(g.b)
        rows=g.b.db.execute("""SELECT e.product FROM experiment e JOIN skill s ON e.skill=s.id
                WHERE e.skill=? AND e.stage='voting' AND s.stage='frozen' ORDER BY e.product""",(key,)).fetchall()
        if not rows:
            abort(404)
        from .common import digest
        return {digest([key,r["product"]]):r["product"] for r in rows}

    @app.get("/study/<key>")
    def ballot_page(key):
        listing=trials(key)
        return render_template("study.html",token=session_token,pairs=listing,key=key)

    @app.get("/study/<key>/<pair>/<side>")
    def blind_video(key,pair,side):
        product=trials(key).get(pair)
        if not product or side not in ("A","B"):
            abort(404)
        path=study.collect(g.b,key,product)["AB".index(side)]
        return send_file(path,mimetype="video/mp4",conditional=True,download_name=side+".mp4",
                         etag=False,last_modified=0)

    @app.post("/study/<key>/<pair>")
    def ballot(key,pair):
        product=trials(key).get(pair)
        if not product:
            abort(404)
        q=request.json
        if not isinstance(q,dict) or not isinstance(q.get("judge"),str):
            raise Refused("Thiếu phiếu đánh giá")
        study.vote(g.b,key,product,q["judge"],q["choice"],q["scores"])
        return jsonify(ok=True)

    @app.get("/evaluate")
    def rating_page():
        autonomy.freeze_ready(g.b)
        tokens=[x[0] for x in g.b.db.execute("SELECT token FROM challenge WHERE status='voting' ORDER BY token")]
        return render_template("evaluate.html",token=session_token,films=tokens)

    @app.route("/evaluate/<token>",methods=["GET","POST"])
    def rate_film(token):
        autonomy.init(g.b)
        if request.method=="GET":
            return send_file(autonomy.locked(g.b,token),mimetype="video/mp4",conditional=True,
                             download_name="film.mp4",etag=False,last_modified=0)
        q=request.json
        if not isinstance(q,dict) or not isinstance(q.get("judge"),str):
            raise Refused("Thiếu phiếu đánh giá")
        autonomy.rate(g.b,token,q["judge"],q["scores"],q["violation"])
        return jsonify(ok=True)

    @app.get("/api/projects")
    def projects():
        b=g.b
        items=[]
        for pr in b.db.execute("SELECT * FROM project ORDER BY created DESC").fetchall():
            p=pr["id"]
            brief=json.loads(pr["brief"])
            if brief.get("study") or brief.get("evaluation"):
                continue
            snap=service.snapshot(b,p,verify=True)
            if brief["mode"]=="shadow":
                snap["name"]={"tea":"TeaShell · Bản cũ","cover":"Tấm phủ kính ô tô"}.get(brief["name"],brief["name"])
                snap["view"]="/media/"+p+"/source"
            else:
                snap["view"]=None
            for t in b.db.execute("SELECT t.*,d.verdict,d.details FROM task t JOIN decision d ON t.id=d.task "
                         "WHERE t.project=? AND t.rev=? AND t.op='export' AND t.state='closed' "
                         "AND d.project=t.project AND d.rev=t.rev AND d.artifact=json_extract(t.outcome,'$.artifact') "
                         "AND d.verdict IN ('blocked','unknown') ORDER BY t.created",(p,pr["rev"])):
                from .decisions import owner_checkable,digest
                details=json.loads(t["details"])
                check=digest(details) if t["verdict"]=="unknown" and owner_checkable(details) else None
                # Keep timestamps attached to the file that was actually assessed.
                snap["issues"]=[issue for issue in snap["issues"] if issue not in details["findings"]]
                snap["preview"].append(dict(id=t["id"],hash=output(t)["artifact"],branch=t["branch"],
                    check=check,issues=details["findings"],verdict=t["verdict"],is_export=True))
            for media in snap["preview"]:
                media.pop("path",None)
                media["timeline"]=timeline_for(b,b.task(media["id"]))
                for issue in media["issues"]:
                    if issue.get("code")=="word_action" and " / " in issue.get("detail",""):
                        x,y=issue["detail"].split(" / ",1)
                        labels=DISPLAY.get(brief.get("domain"),brief.get("classes",{}))
                        issue["detail"]=f'Dựng phim thấy “{labels.get(x,x)}”. Kiểm định thấy “{labels.get(y,y)}”.'
                media["url"]="/media/"+p+"/"+media["id"]
            if snap["master"]:
                snap["view"]="/media/"+p+"/master"
                snap["master_hash"]=sha(snap["master"])
                snap["master"]=True
            elif snap["preview"]:
                snap["view"]=snap["preview"][-1]["url"]
            snap["goal"]=brief.get("goal","Đối chiếu hình, lời và thời điểm chuyển cảnh trên bản xuất.")
            if brief["mode"]=="production":
                snap["editable"]=dict(voice=brief["voice"],lines=[dict(id=k,text=brief["lines"][k]["text"])
                                      for k in brief["required"]])
            snap["seconds"]=brief.get("frames",450)/30
            snap["assets"]=len(brief.get("assets",{}))
            snap["timeline"]=[]
            snap["ranges"]=[]
            if snap["preview"]:
                snap["timeline"]=snap["preview"][-1]["timeline"]
                if snap["master"]:
                    master=b.one("SELECT t.payload FROM decision d JOIN task t ON t.id=d.task "
                                 "WHERE d.project=? AND d.rev=? AND t.op='export' AND d.verdict='eligible' "
                                 "ORDER BY t.created DESC LIMIT 1",(p,pr["rev"]))
                    if master:
                        snap["timeline"]=[dict(start=c["at"]/30,end=(c["at"]+c["frames"])/30,
                               name=c["text"] or c["shot"]) for c in json.loads(master[0])["edl"]["cuts"]]
            elif brief["mode"]=="shadow":
                snap["timeline"]=[dict(start=c["start"],end=c["end"],name=c["text"]) for c in brief["cues"]]
            snap["stats"]=research.counts(b,p)
            if brief["mode"]=="shadow":
                sample=b.one("SELECT outcome FROM task WHERE project=? AND op='measure' AND state='closed'",(p,))
                if sample:
                    snap["seconds"]=round(json.loads(sample[0])["media"]["seconds"],2)
            snap["findings"]=[{"kind":t["op"],"detail":output(t).get("reason",output(t).get("hypothesis"))}
                for t in b.db.execute("SELECT * FROM task WHERE project=? AND rev=? AND state='closed' AND "
                                      "op IN ('brief','direct','choose','research')",(p,pr["rev"]))]
            items.append(snap)
        s=sysinfo.sample()
        autonomy.init(b)
        trials=b.one("""SELECT count(*) AS runs, count(DISTINCT product) AS products,
                coalesce(sum(CASE WHEN status='voting' THEN 1 ELSE 0 END),0) AS voting
                FROM challenge""")
        tests=dict(trials)
        tests["active"]=b.one("""SELECT count(DISTINCT c.project) FROM challenge c JOIN task t
              ON t.project=c.project WHERE t.state IN ('running','claimed')""")[0]
        tests["waiting"]=b.one("""SELECT count(DISTINCT c.project) FROM challenge c JOIN task t
              ON t.project=c.project WHERE t.state='wait_ram'""")[0]
        tests["studies"]=[dict(r) for r in b.db.execute("""SELECT e.skill,COUNT(*) AS pairs
             FROM experiment e JOIN skill s ON s.id=e.skill WHERE e.stage='voting' AND s.stage='frozen'
             GROUP BY e.skill""")]
        return jsonify(items=items,tests=tests,ram=round(s.available/GIB,1),disk=round(s.disk/GIB),
                       pressure=s.pressure,ac=s.ac,busy=busy.locked() or control.active(root),error=process["error"])

    @app.get("/media/<p>/<key>")
    def video(p,key):
        b=g.b
        pr=b.project(p)
        brief=json.loads(pr["brief"])
        path=None
        if key=="source" and brief["mode"]=="shadow":
            if sha(brief["source"])==brief["sha256"]:
                path=brief["source"]
        elif key=="master":
            path=deliverable(b,p)
        else:
            t=b.task(key)
            if t and t["op"] in ("preview","export") and t["state"]=="closed" and t["project"]==p and t["rev"]==pr["rev"]:
                if t["op"]=="export" and not b.one("SELECT 1 FROM decision WHERE task=? AND project=? AND rev=? "
                         "AND artifact=? AND verdict IN ('unknown','blocked')",(key,p,pr["rev"],output(t)["artifact"])):
                    abort(404)
                d=output(t)
                path=file_ref(d,d["artifact"])
        if not path:
            abort(404)
        label="Ca-Map.mp4" if key=="master" else "Ca-Map-chua-duyet.mp4"
        return send_file(path,mimetype="video/mp4",conditional=True,download_name=label)

    @app.post("/api/project/<p>/<action>")
    def change(p,action):
        b=g.b
        pr=b.project(p)
        if request.json.get("rev")!=pr["rev"]:
            raise Refused("Phiên bản đã thay đổi. Tải lại trước khi tiếp tục.")
        if action in ("pause","resume"):
            b.pause(p,action=="pause")
        elif action=="revise":
            service.revise_copy(b,p,pr["rev"],request.json["changes"])
        elif action=="confirm":
            q=request.json
            confirm_observations(b,p,pr["rev"],q["task"],q["hash"],q["check"],q["note"])
        elif action=="accept":
            accept_master(b,p,pr["rev"],request.json["hash"])
        elif action=="research":
            research.propose(b,p,"Phân tích phiếu kiểm")
        else:
            abort(404)
        return jsonify(ok=True)

    @app.get("/api/project/<p>/compare/<key>/<int:index>")
    @app.get("/api/project/<p>/compare/<key>/<int:index>/<side>")
    def compare(p,key,index,side=None):
        from .evidence import pair
        if side not in (None,"source","preview","aligned"):
            abort(404)
        info,files=pair(g.b,p,key,index)
        if side:
            n=("source","preview","aligned").index(side)
            if n>=len(files):
                abort(404)
            return send_file(files[n],mimetype="image/jpeg",etag=False)
        cfg=json.loads(g.b.project(p)["brief"])
        labels=DISPLAY.get(cfg.get("domain"),cfg["classes"])
        for who in ("editor","critic"):
            info[who]=labels.get(info[who],"Chưa xác định")
        return jsonify(info)

    @app.get("/api/project/<p>/edit/<key>")
    def edit(p,key):
        b=g.b
        t=b.task(key)
        if not t or t["project"]!=p or t["rev"]!=b.project(p)["rev"] or t["state"]!="closed" or t["op"] not in ("preview","export"):
            abort(404)
        data=output(t)
        file_ref(data,data["artifact"])
        ref=next((f for f in data["files"] if Path(f["path"]).name=="edit.json"),None)
        if not ref:
            abort(404)
        return send_file(file_ref(data,ref["sha256"]),as_attachment=True,download_name=f"Ca-Map-{t['branch']}-{key[:6]}.json")

    @app.post("/api/create")
    def add():
        cfg=request.json
        if not isinstance(cfg,dict) or not isinstance(cfg.get("sources"),list) or not cfg["sources"]:
            raise Refused("Cần chọn nguồn cục bộ")
        if any(not Path(s).expanduser().is_absolute() for s in cfg["sources"]):
            raise Refused("Cần đường dẫn đầy đủ trên máy")
        brief=library.intake(cfg,ROOT)
        research.init(g.b)
        active=research.current(g.b,brief["brand"])
        if active:
            brief.update(json.loads(active["change"]),skill=active["id"])
        p=g.b.create(brief,reuse=True)
        return jsonify(id=p)

    @app.post("/api/pick")
    def pick():
        script='POSIX path of (choose folder with prompt "Chọn thư mục chứa các clip sản phẩm")'
        proc=sp.run(["/usr/bin/osascript","-e",script],text=True,capture_output=True,timeout=120)
        return jsonify(folder=proc.stdout.strip() if not proc.returncode else "")

    @app.post("/api/queue/<mode>")
    def queue(mode):
        if mode=="stop":
            stop.set()
            control.active(root,halt=True)
            return jsonify(ok=True)
        if mode not in ("foreground","background"):
            abort(404)
        if control.active(root) or not busy.acquire(blocking=False):
            raise Refused("Đã có lượt chạy")
        process["error"]=None
        stop.clear()
        def go():
            b=None
            try:
                b=Board(root)
                service.loop(b,foreground=mode=="foreground",background=mode=="background",
                             seconds=1800,stop=stop,observe=True)
            except Exception as exc:
                process["error"]=str(exc)[:400]
            finally:
                if b is not None:
                    b.close()
                busy.release()
        process["thread"]=threading.Thread(target=go,name="Cá Mập",daemon=False)
        process["thread"].start()
        return jsonify(ok=True)

    app.shutdown_event=stop
    return app


def serve(port,open_page=False):
    if not 1024<=port<=65535:
        raise Refused("Cổng phải từ 1024 đến 65535")
    STATE.mkdir(parents=True,exist_ok=True)
    app=app_for(STATE,port)
    httpd=make_server("127.0.0.1",port,app,threaded=True)
    url=f"http://127.0.0.1:{port}/"
    print(url,flush=True)
    if open_page:
        webbrowser.open(url)
    def exit_server(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,exit_server)
    try:
        httpd.serve_forever()
    finally:
        app.shutdown_event.set()
        httpd.server_close()
