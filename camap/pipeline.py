"""Resume by reconstructing decisions from immutable job receipts. No background threads own models."""
from __future__ import annotations
import json
from pathlib import Path
import sys

from . import agents, audit, editor, library, planning, regression, repair
from .common import ROOT, MIB, Refused, Wait, digest, dumps
from .governor import Load
from .decisions import (output, payload, file_ref, window, assess, record_review,
                        authorize_export, require_review, deliverable)
from .timeline import preflight
from .worker import Job


def handlers(b):
    def make(t,brief,q,tmp):
        op=t["op"]
        if brief.get("mode")=="shadow_gemma":
            from .gemma import shadow_job
            return shadow_job(t,brief,q)
        if op in ("brief","direct","choose"):
            if op=="choose":
                for ref in q["refs"].values():
                    require_review(b,t["project"],t["rev"],ref)
            return agents.director_job(t,q,tmp,seed=brief.get("seed",37))
        if op=="index":
            return library.index_job(q,tmp)
        if op=="search":
            return library.search_job(q,tmp)
        if op=="inspect":
            if q.get("images"):
                return audit.vision_job(q)
            return Job([sys.executable,"-B","-m","camap.retrieval"],
                       Load(.55,"light",write=MIB,optional=q.get("purpose")=="compare",bulk=q.get("purpose")=="compare"),stdin=dumps(dict(q,target=str(tmp),mode="slices")).encode(),
                       cwd=ROOT),json.loads
        if op=="voice":
            return editor.voice_job(brief,q,tmp)
        if op=="preview":
            return editor.render_job(t,q.get("brief",brief),q,tmp,board=b)
        if op=="export":
            authorize_export(b,t,q)
            return editor.render_job(t,q["brief"],q,tmp)
        if op=="audit":
            return audit.sync_job(q,tmp)
        if op in ("measure","listen","observe"):
            return audit.handler(t,brief,q,tmp)
        if op=="research":
            return agents.hypothesis_job(t,q)
        raise Refused("Không có quyền thực hiện "+op)
    return make


def ensure(b,p,rev,op,params,branch="main",parents=()):
    key=b.enqueue(p,rev,op,params,branch=branch,parents=parents)
    t=b.task(key)
    if op in ("brief","direct","choose"):
        for attempt in (1,2):
            if t["state"]!="blocked" or not (t["reason"] or "").startswith("Director trả mã"):
                break
            # A rejected response cannot become an approval. Keep the original receipt,
            # ask for the same decision under a stricter format and cap retries.
            params=dict(params,format_retry=attempt,prior=t["id"])
            key=b.enqueue(p,rev,op,params,branch=branch,parents=parents)
            t=b.task(key)
    return t


def complete(t):
    return bool(t and t["state"]=="closed")


def all_done(rows):
    return bool(rows) and all(complete(t) for t in rows)


def queue_sources(b,p,rev,brief):
    indexes=[ensure(b,p,rev,"index",q) for q in library.parts(brief)]
    searches=[]
    for t in indexes:
        if complete(t):
            q=dict(payload(t),windows=output(t)["windows"])
            if q["windows"]:
                searches.append(ensure(b,p,rev,"search",q,parents=[t["id"]]))
    if all_done(indexes) and not searches:
        raise Refused("Không đủ đoạn hình liền mạch. Xem khoảng chưa quét")
    if not all_done(indexes) or not all_done(searches):
        return None
    return searches


def catalog(b,p,rev,brief,searches,dispatch,*,extra=None):
    by_id={r["id"]:r for t in searches for r in output(t)["rows"]}
    shortlist=library.select_pool(list(by_id.values()),brief["classes"])
    order=shortlist+[k for k in sorted(by_id) if k not in shortlist]
    verified=dict(brief.get("shots",{}))
    if extra is not None:
        by_id={r["id"]:r for r in extra}
        order=list(by_id)
    for i in range(0,len(order),4):
        windows=[by_id[k] for k in order[i:i+4]]
        paths={r["asset"]:brief["assets"][r["asset"]]["path"] for r in windows}
        batch=ensure(b,p,rev,"inspect",dict(paths=paths,windows=windows),
                     parents=[t["id"] for t in searches if output(t)["source_hash"] in paths])
        if not complete(batch):
            return None
        samples=output(batch)
        imgs=[dict(path=file_ref(samples,r["image"]),sha256=r["image"]) for r in samples["samples"]]
        prompt=(audit.disambiguate if extra is not None else audit.evidence_prompt)(brief["classes"])
        images=ensure(b,p,rev,"inspect",dict(images=imgs,prompt=prompt),
                      parents=[batch["id"],dispatch["id"]])
        if not complete(images):
            return None
        for item in samples["samples"]:
            window_data=item["window"]
            obs=output(images)["seen"][item["image"]]
            action=obs["code"]
            if action not in brief["classes"]:
                continue
            # Keep the complete interval for proof. Establishing shots may spend
            # less time on screen. The Critic must check the actual trimmed cut.
            proof={a for chain in brief.get("ordered",[]) for a in chain}
            proof.update(a for k,l in brief["lines"].items()
                         if k not in ("hook","name","cta") for a in l["actions"])
            full_frames=(window_data["end_ms"]-window_data["start_ms"])*30//1000
            minimum=full_frames if action in proof else min(30,full_frames)
            row=dict(window_data,action=action,confidence="verified",basis=item["image"],
                     observer=images["id"],score=window_data["scores"][action],
                     description=brief["classes"][action],weight=1,
                     min_frames=minimum)
            verified[window_data["id"]]=row
    if not verified:
        raise Refused("Không có hình đã xác minh. Giữ lại vùng chưa rõ để kiểm tra")
    return dict(brief,shots=verified)


def nearby(brief,searches):
    """Probe both sides of ambiguous shot boundaries once. Never inherit a label."""
    from collections import Counter
    counts=Counter(x["action"] for x in brief["shots"].values())
    needed=list(dict.fromkeys(a for seq in brief["ordered"] for a in seq))
    needed.extend(a for item in brief["lines"].values() for a in item["actions"] if a not in needed)
    ranked=sorted(needed,key=lambda k:(counts[k],k))
    shots=[r for t in searches for r in output(t)["rows"] if r["end_ms"]-r["start_ms"]>=1900]
    result={}
    for k in ranked:
        for r in sorted(shots,key=lambda r:-r["scores"][k])[:4]:
            lo,hi=r["start_ms"],r["end_ms"]
            width=min(hi-lo-250,max(2000,round((hi-lo)*.68)))
            for a,z in ((hi-width,hi),(lo,lo+width)):
                key=digest([r["asset"],a,z])[:16]
                result[key]=dict(r,id=key,start_ms=a,end_ms=z,refines=r["id"])
    return list(result.values())[:32]


def review(b,p,rev,render,brief,edl):
    data=output(render)
    src=file_ref(data,data["artifact"])
    existing=b.one("SELECT * FROM decision WHERE project=? AND rev=? AND task=? AND artifact=?",
                   (p,rev,render["id"],data["artifact"]))
    if existing:
        details=json.loads(existing["details"])
        if render["op"]=="preview" and existing["verdict"]!="eligible":
            from . import evidence
            evidence.request(b,p,rev,render,details)
        return existing["verdict"],details
    ref=dict(source=src,sha256=data["artifact"])
    branch=render["branch"]
    def child(op,q):
        return ensure(b,p,rev,op,q,branch,[render["id"]])
    measurement=dict(ref,ranges=[list(window(c)) for c in edl["cuts"]])
    if brief.get("picture_check"):
        from .framing import display_size
        measurement["source_sizes"]=[list(display_size(brief["assets"][c["source_hash"]]["media"]))
                                     for c in edl["cuts"]]
    measure=child("measure",measurement)
    check=child("audit",dict(edl=edl,video=src,artifact=data["artifact"]))
    listen=child("listen",ref) if brief.get("voice") else None
    if not complete(measure) or not complete(check) or (listen and not complete(listen)):
        return None
    md=output(measure)
    rows=md["strips"]
    observers=[]
    for i in range(0,len(rows),4):
        hashes=[r.get("picture",r["sha256"]) for r in rows[i:i+4]]
        images=[dict(path=file_ref(md,h),sha256=h) for h in hashes]
        # Critic sees identical non-leading class definitions across all windows,
        # no expected labels, no EDL, no Editor confidence or Director preference.
        alternate=bool(payload(render).get("repair_of") or any("refines" in s for s in brief["shots"].values()))
        prompt=audit.evidence_prompt(brief["classes"])
        if alternate and brief["classes"]==audit.SKIN:
            prompt=[prompt[0].replace("B: a pipette dispenses liquid onto a wrist or forearm.",
                      "B: glass pipette dispensing liquid over a wrist without a full bottle in hand."),
                    audit.disambiguate(brief["classes"])]
        oq=dict(prompt=prompt,images=images)
        observers.append(ensure(b,p,rev,"observe",oq,branch,[measure["id"]]))
    if not all_done(observers):
        return None
    seen={k:v for t in observers for k,v in output(t)["seen"].items()}
    findings=assess(brief,edl,data["artifact"],md,output(check),seen,
                    output(listen) if listen else {},final=render["op"]=="export")
    details=dict(edl=digest(edl),findings=findings,observations=seen,
                 receipts=[t["id"] for t in [measure,check,listen,*observers] if t])
    verdict=record_review(b,render,details)
    if render["op"]=="preview" and verdict!="eligible":
        from . import evidence
        evidence.request(b,p,rev,render,details)
    if verdict=="blocked" and brief.get("skill") and not (brief.get("study") or brief.get("evaluation")):
        from .study import rollback_if_needed
        rollback_if_needed(b,p)
    return verdict,details


def repair_once(b,p,rev,branch,cause,render_id,*,layout=False):
    # Checkpoint each request only once, including after a process restart.
    return b.allow_repair(p,rev,branch,cause,request=render_id,layout=layout)


def localized(b,p,rev,brief,branch,render,assignment,details):
    issue=next((f for f in details["findings"] if f["code"]=="word_action" and f["severity"]=="block"),None)
    if not issue:
        return False
    searches=queue_sources(b,p,rev,brief)
    if not searches:
        return False
    q=payload(render)
    extra=repair.focus(brief,q["edl"],issue["frame"],searches)
    if not extra:
        return False
    enriched=catalog(b,p,rev,brief,searches,assignment,extra=extra)
    if enriched is None:
        return None
    trial=repair.substitute(brief,q["edl"],enriched,issue["frame"])
    if not trial:
        return False
    try:
        repair_once(b,p,rev,branch,issue["code"],"local-"+render["id"])
    except Refused:
        return False
    fixed=ensure(b,p,rev,"preview",dict(brief=enriched,edl=trial,director=q["director"],
                 repair_of=render["id"],cause=issue),branch,[render["id"]])
    if not complete(fixed):
        return None
    result=review(b,p,rev,fixed,enriched,trial)
    if not result:
        return None
    if result[0]=="eligible":
        return dict(render=fixed["id"],artifact=output(fixed)["artifact"],branch=branch,edl=trial,brief=enriched)
    return dict(waiting=True,issues=result[1]["findings"])


def branch_review(b,p,rev,brief,branch,pool,assignment):
    previous=[]
    deps=[assignment["id"]]
    while pool:
        opts={k:planning.describe(brief,x) for k,x in pool.items()}
        instruction=dict(planning.prompts(brief),direction=output(assignment)["reason"],
                         fixes=previous[-1:] if previous else [])
        request=dict(options=opts,context=instruction)
        t=ensure(b,p,rev,"direct",request,branch,deps)
        if not complete(t):
            return None
        code=planning.selected(output(t),opts)
        edl=pool[code]
        issues=preflight(brief,edl)
        if issues:
            raise Refused("Bị chặn trước khi dựng "+dumps(issues[:2]))
        render=ensure(b,p,rev,"preview",dict(brief=brief,edl=edl,director=t["id"]),branch,[t["id"]])
        if not complete(render):
            return None
        result=review(b,p,rev,render,brief,edl)
        if not result:
            return None
        verdict,details=result
        if verdict=="eligible":
            return dict(render=render["id"],artifact=output(render)["artifact"],branch=branch,edl=edl)
        if verdict=="unknown":
            return {"waiting":True,"issues":details["findings"]}
        fixed=localized(b,p,rev,brief,branch,render,assignment,details)
        if fixed is not False:
            return fixed
        blocks=[x for x in details["findings"] if x["severity"]=="block"]
        previous.append((blocks or details["findings"])[:2])
        pool={k:v for k,v in pool.items() if k!=code}
        bad={c["shot"] for c in edl["cuts"] if any(x.get("frame")==c["at"] and x["code"]=="word_action" for x in blocks)}
        pool={k:v for k,v in pool.items() if not any(c["shot"] in bad for c in v["cuts"])}
        if not pool:
            break
        try:
            repair_once(b,p,rev,branch,previous[-1][0]["code"],render["id"],layout=True)
        except Refused:
            break
        deps=[render["id"]]
    return {"waiting":True,"issues":previous}


def advance_production(b,p):
    pr=b.project(p)
    brief=json.loads(pr["brief"])
    rev=pr["rev"]
    if pr["paused"]:
        return "paused"
    assignment=ensure(b,p,rev,"brief",planning.initial(brief))
    searches=queue_sources(b,p,rev,brief)
    if not complete(assignment):
        return "waiting_director"
    planning.selected(output(assignment),payload(assignment)["options"])
    if searches is None:
        return "indexing"
    enriched=catalog(b,p,rev,brief,searches,assignment)
    if enriched is None:
        return "observing"
    voices={}
    if brief.get("voice"):
        mapping=editor.voice_requests(b,p,brief,rev)
        vt=[b.task(k) for k in mapping.values()]
        if not all_done(vt):
            return "voicing"
        voices=editor.voices_from(vt)
    choices=planning.candidates(enriched,voices)
    try:
        groups=planning.pools(enriched,choices)
    except Refused:
        retry=nearby(enriched,searches)
        if not retry:
            raise
        enriched=catalog(b,p,rev,enriched,searches,assignment,extra=retry)
        if enriched is None:
            return "refining"
        choices=planning.candidates(enriched,voices)
        groups=planning.pools(enriched,choices)
    branches=[branch_review(b,p,rev,enriched,k,group,assignment)
              for k,group in zip(("A","B"),groups)]
    if any(x is None for x in branches):
        return "reviewing"
    valid=[x for x in branches if not x.get("waiting")]
    if not valid:
        raise Refused("Cả hai phương án bị chặn hoặc chưa rõ, cần xem phiếu kiểm")
    valid.sort(key=lambda r:digest([p,r["artifact"]]))
    refs={k:{a:x[a] for a in ("render","artifact")} for k,x in zip("AB",valid)}
    from . import scorecard
    opts={}
    for k,x in zip("AB",valid):
        cfg=x.get("brief",enriched)
        card=scorecard.score(cfg,x["edl"],require_review(b,p,rev,refs[k]))
        opts[k]=dict(timeline=digest(x["edl"]),content=planning.describe(cfg,x["edl"]),
                     measurements=scorecard.summary(card))
    leader=ensure(b,p,rev,"choose",dict(context=planning.prompts(brief),options=opts,refs=refs),
                  parents=[x["render"] for x in valid])
    if not complete(leader):
        return "choosing"
    code=planning.selected(output(leader),opts)
    winner=valid["AB".index(code)]
    edl=winner["edl"]
    enriched=winner.get("brief",enriched)
    export=ensure(b,p,rev,"export",dict(director=leader["id"],brief=enriched,edl=edl,
                 approval=digest(edl)),winner["branch"],[leader["id"]])
    if not complete(export):
        return "exporting"
    result=review(b,p,rev,export,enriched,edl)
    if not result:
        return "checking_master"
    if result[0]!="eligible":
        raise Refused("Bản xuất chưa đạt, tạm giữ để sửa hoặc đối chiếu")
    if deliverable(b,p) is None:
        raise Refused("Chưa xác minh được tệp cuối")
    return "owner_review"


def suggest_research(b,pr):
    from . import research
    cfg=json.loads(pr["brief"])
    if (pr["paused"] or cfg.get("evaluation") or cfg.get("study") or not cfg.get("brand") or
        cfg.get("mode")!="production" or pr["aux"]>=768*MIB):
        return
    p=pr["id"]
    if b.one("SELECT 1 FROM task WHERE project=? AND rev=? AND op='research'",(p,pr["rev"])):
        return
    if max(research.counts(b,p).values(),default=0)>=2:
        try:
            research.propose(b,p,"Phân tích lỗi lặp lại")
        except Refused:
            return


def pending_reviews(b,pr):
    # A new repair route must never hide an existing, unevaluated render.
    rows=b.db.execute("""SELECT t.* FROM task t LEFT JOIN decision d ON d.task=t.id
        WHERE t.project=? AND t.rev=? AND t.state='closed' AND t.op IN ('preview','export')
        AND d.task IS NULL ORDER BY t.created""",(pr["id"],pr["rev"])).fetchall()
    for t in rows:
        req=payload(t)
        review(b,pr["id"],pr["rev"],t,req["brief"],req["edl"])


def reconcile(b,*,observe_shadow=False,project=None):
    states={}
    # A completed local turn invalidates just that project's planning state.
    # Startup and writes from other connections still cause a full reconciliation.
    if project is None:
        projects=b.db.execute("SELECT * FROM project WHERE paused=0 ORDER BY created").fetchall()
    else:
        projects=b.db.execute("SELECT * FROM project WHERE paused=0 AND id=?",(project,)).fetchall()
    for pr in projects:
        p=pr["id"]
        brief=json.loads(pr["brief"])
        try:
            if brief["mode"]=="production":
                pending_reviews(b,pr)
                states[p]=advance_production(b,p)
            elif brief["mode"]=="replay":
                states[p]="shadow" if regression.continue_trial(b,p) else "replay"
            elif brief["mode"]=="shadow" and observe_shadow:
                states[p]=audit.audit_report(b,p,queue_vision=True)["status"]
        except (Refused,OSError,ValueError) as e:
            states[p]="held"
            last=b.one("SELECT * FROM event WHERE project=? AND rev=? AND kind='held' ORDER BY seq DESC LIMIT 1",(p,pr["rev"]))
            data={"reason":str(e)}
            if not last or last["data"]!=dumps(data):
                b.event(p,pr["rev"],"held",data,role="Critic")
        if states.get(p) in ("held","owner_review"):
            suggest_research(b,pr)
    return states
