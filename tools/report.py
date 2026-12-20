"""Refresh private, verifiable test artifacts. Exclude source content, owner data and ballots."""
import json
from pathlib import Path
from collections import Counter

from camap import audit, autonomy, bench, ledger, observer_trial, service
from camap.board import Board
from camap.common import ROOT, STATE, digest, read, sha
from camap.decisions import output, payload, file_ref


def save(name,q):
    (ROOT/"docs"/name).write_text(json.dumps(q,ensure_ascii=False,indent=2)+"\n")


def public_measurements():
    data=read(STATE/"public-eval"/"index-report.json")
    b=Board(STATE/"public-queue")
    try:
        current={}
        for op in ("index","search"):
            tasks=b.db.execute("SELECT * FROM task WHERE op=? AND state='closed' AND "
               "json_extract(payload,'$.version')='siglip2-q8/4'",(op,)).fetchall()
            measurements=[output(t)["metrics"] for t in tasks]
            current[op]=dict(completed=len(tasks),
                source_count=len(set(payload(t)["sha256"] for t in tasks)),
                wall_s=round(sum(r["wall_s"] for r in measurements),3),
                peak_group_bytes=max((r["peak_group"] for r in measurements),default=0),
                maximum_swap_growth_bytes=max((r["peak_swap_growth"] for r in measurements),default=0),
                read_samples_bytes=sum(r["observed_reads"] for r in measurements),
                write_samples_bytes=sum(r["observed_writes"] for r in measurements))
        data["cohort_v4"]=current
        data["uncovered_ms"]=sum(r[2]-r[1] for r in data["uncovered"])
        data["all_versions_in_resources"]=True
        data["sqlite_bytes_at_snapshot"]=sum(f.stat().st_size for f in b.root.glob("queue.sqlite3*"))
        save("thu-50-clip.json",data)
    finally:
        b.close()


def production(b,p):
    details=[]
    for t in b.db.execute("SELECT * FROM task WHERE project=? AND state='closed' AND op IN ('preview','export') "
                          "ORDER BY created",(p,)).fetchall():
        out=output(t)
        file_ref(out,out["artifact"])
        row=b.one("SELECT * FROM decision WHERE task=?",(t["id"],))
        audit=b.one("SELECT outcome FROM task WHERE op='audit' AND project=? AND state='closed' "
               "AND json_extract(payload,'$.artifact')=?",(p,out["artifact"]))
        sync=output(audit) if audit else {}
        req=payload(t)
        edl=req["edl"]
        times=[dict(shot=c["shot"],source_id=c["source_hash"][:12],start_ms=c["in_ms"],
                    end_ms=c["in_ms"]+round(c["frames"]*1000/30),frame=c["at"],frames=c["frames"],
                    line=c["line"],action=req["brief"]["shots"][c["shot"]]["action"]) for c in edl["cuts"]]
        intervals={}
        for interval in times:
            intervals.setdefault(interval["source_id"],[]).append(interval)
        forward=all(all(x["end_ms"]<=y["start_ms"] for x,y in zip(seq,seq[1:])) for seq in intervals.values())
        details.append(dict(branch=t["branch"],revision=t["rev"],op=t["op"],task=t["id"],hash=out["artifact"],
                    source_count=len(intervals),chronological_by_source=forward,
                    parent=req.get("repair_of"),intervals=times,
                    verified_media=out["media"],findings=json.loads(row["details"])["findings"] if row else None,
                    verdict=row["verdict"] if row else "pending",speech=sync.get("heard"),
                    captions_checked=len(sync.get("ocr",[])),sync_issues=sync.get("issues")))
    return dict(project=p,usage=ledger.usage(b,p),films=details,
                status=service.snapshot(b,p,verify=True)["status"])


def main():
    public_measurements()
    startup=read(STATE/"return-tests"/"return.json")
    phase=STATE/"return-tests"/"phase.json"
    save("thu-nhuong-may.json",dict(startup=startup,measured_phase=read(phase) if phase.exists() else None))
    save("thu-khung-ngang.json",[{k:x[k] for k in ("media","artifact","metrics")}
         for x in read(STATE/"geometry"/"result.json")])
    save("thu-60-doan.json",bench.execute())
    save("thu-gemma.json",observer_trial.execute())
    b=Board()
    try:
        results=autonomy.report(b)
        results["tasks"]=[dict(r) for r in b.db.execute(
            "SELECT op,state,count(*) AS n FROM task JOIN challenge USING(project) GROUP BY op,state")]
        save("thu-tu-chu.json",results)
        tea=b.one("SELECT id FROM project WHERE json_extract(brief,'$.name')='TeaShell' AND "
                  "json_extract(brief,'$.mode')='production' ORDER BY created LIMIT 1")
        if tea:
            save("thu-teashell.json",production(b,tea[0]))
        latte=b.one("SELECT id FROM project WHERE json_extract(brief,'$.name')='Latte art' AND "
                    "json_extract(brief,'$.mode')='production' ORDER BY created LIMIT 1")
        if latte:
            save("thu-latte.json",production(b,latte[0]))
        duo=b.one("SELECT id FROM project WHERE json_extract(brief,'$.name')='Latte đôi' AND "
                  "json_extract(brief,'$.mode')='production' ORDER BY created LIMIT 1")
        if duo:
            save("thu-latte-doi.json",production(b,duo[0]))
        for domain,name,attr in (("teashell_product","thu-teashell-san-pham.json","TeaShell"),
                                    ("latte","thu-hai-ly-latte.json","Hai ly latte")):
            run=b.one("SELECT id FROM project WHERE json_extract(brief,'$.domain')=? AND "
                      "json_extract(brief,'$.name')=? AND json_extract(brief,'$.mode')='production' "
                      "AND json_extract(brief,'$.evaluation') IS NULL AND json_extract(brief,'$.study') IS NULL "
                      "ORDER BY created DESC LIMIT 1",(domain,attr))
            if run:
                save(name,production(b,run[0]))
        if (STATE/"reference-cut"/"report.json").exists():
            sample=read(STATE/"reference-cut"/"report.json")
            save("thu-doi-chieu-teashell.json",sample)
        controls={}
        for project in b.db.execute("SELECT id,brief FROM project WHERE json_extract(brief,'$.scope')='legacy'"):
            cfg=json.loads(project["brief"])
            if cfg.get("mode")=="shadow":
                x=audit.audit_report(b,project["id"])
                controls[cfg["name"]]={k:x[k] for k in ("status","artifact","issues","observations")}
        save("thu-doi-chung.json",controls)
        sources={}
        for r in b.db.execute("SELECT c.product,p.brief FROM challenge c JOIN project p ON p.id=c.project WHERE c.run=1"):
            cfg=json.loads(r["brief"])
            sources[r["product"]]=dict(assets=list(cfg["assets"]),seconds=sum(v["duration_ms"] for v in cfg["assets"].values())/1000,
                                     goal=cfg["goal"],voice=cfg["voice"])
        available={x["sha256"] for x in read(ROOT/"docs/nguon-clip.json") if "Objectron" not in x["source"]
                   and "C-UDA" not in x["license"]}
        used=[h for r in sources.values() for h in r["assets"]]
        if len(used)!=len(set(used)):
            raise ValueError("Hai đề khác nhau dùng trùng nguồn")
        save("de-tu-chu.json",dict(briefs=len(sources),unique_sources=len(used),public_sources=len(set(used)&available),
             total_seconds=round(sum(r["seconds"] for r in sources.values()),3),products=sources))
        print("integrity",b.one("PRAGMA quick_check")[0])
        print("results",results["registered"],results["passes"],results["tasks"])
    finally:
        b.close()


if __name__=="__main__":
    main()
