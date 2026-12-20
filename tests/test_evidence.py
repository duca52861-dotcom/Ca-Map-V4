"""No live project, reviewer vote or model decision is touched here."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from camap.board import Board
from camap.common import digest, sha, Refused, MIB
from camap.decisions import record_review
from camap.evidence import alignment, pair, request
from camap.web import app_for


class ProofTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        b=self.b=Board(self.root,lock_path=self.root/"machine")
        self.addCleanup(b.close)
        self.cfg=dict(mode="production",domain="skin",classes={"E":"wrist","F":"box"},
                      name="sample",assets={"h":{"path":"source.mp4"}})
        self.p=b.create(self.cfg)
        src=self.ref("source.jpg")
        preview=self.ref("preview.jpg")
        film=self.ref("test.mp4")
        w=dict(id="s",asset="h",start_ms=3000,end_ms=6000)
        images=self.close_task("inspect",{"windows":[w]},
                   dict(files=[src],samples=[dict(image=src["sha256"],window=w)]))
        observer=self.close_task("inspect",{"images":[src]},dict(seen={src["sha256"]:dict(code="E")}),[images])
        self.cfg.update(shots={"s":dict(w,action="E",basis=src["sha256"],observer=observer)})
        self.cut=dict(shot="s",source_hash="h",in_ms=3000,at=264,frames=90,
                      text="Sample",voice=dict(at=264,frames=39))
        edl=dict(cuts=[self.cut])
        key=self.close_task("preview",dict(brief=self.cfg,edl=edl),
                       dict(files=[film],artifact=film["sha256"],edl_hash=digest(edl)))
        measure=self.close_task("measure",{},dict(files=[preview],artifact=film["sha256"],
                       strips=[dict(start=8.8,end=10.1,sha256=preview["sha256"])]),[key])
        self.details=dict(edl=digest(edl),receipts=[measure],observations={preview["sha256"]:dict(code="F")},
                          findings=[dict(frame=264,code="word_action",severity="block")])
        self.render=b.task(key)
        record_review(b,self.render,self.details)

    def ref(self,name):
        f=self.root/name
        f.write_bytes(name.encode())
        return dict(path=str(f),sha256=sha(f),bytes=f.stat().st_size)

    def close_task(self,op,q,data,parents=()):
        b=self.b
        key=b.enqueue(self.p,1,op,q,parents=parents)
        with b.machine():
            t=b.claim()
            self.assertEqual(t["id"],key)
            b.start(t)
            b.finish(t,data)
        return key

    def test_matching_times_are_deduplicated_and_never_clear_blocker(self):
        b=self.b
        for _ in range(4):
            request(b,self.p,1,self.render,self.details)
        self.assertEqual(b.one("SELECT count(*) FROM task WHERE state='ready'")[0],1)
        q=alignment(self.cfg,self.cut)
        w=q["windows"][0]
        self.assertEqual((w["start_ms"],w["end_ms"]),(3000,4300))
        ref=self.ref("aligned.jpg")
        self.close_task("inspect",q,dict(files=[ref],samples=[dict(image=ref["sha256"],window=w)]))
        data,files=pair(b,self.p,self.render["id"],0)
        self.assertEqual(len(files),3)
        self.assertTrue(data["matched"])
        self.assertEqual(b.one("SELECT verdict FROM decision")[0],"blocked")
        self.assertEqual((data["editor"],data["critic"]),("E","F"))
        Path(files[-1]).write_bytes(b"tampered")
        with self.assertRaises(Refused):
            pair(b,self.p,self.render["id"],0)

    def test_research_and_diagnostics_cannot_turn_a_blocker_into_approval(self):
        from camap.service import snapshot
        b=self.b
        b.event(self.p,1,"held",{"reason":"held"},role="Critic")
        request(b,self.p,1,self.render,self.details)
        b.enqueue(self.p,1,"research",{"counts":{"word_action":2}})
        snap=snapshot(b,self.p,verify=True)
        self.assertEqual(snap["status"],"blocked")
        self.assertEqual(snap["preview"][0]["verdict"],"blocked")
        self.assertFalse(snap["master"])

    def test_omit_optional_diagnostics_under_budget_pressure(self):
        self.b.db.execute("UPDATE project SET aux=?",(768*MIB,))
        request(self.b,self.p,1,self.render,self.details)
        self.assertFalse(self.b.one("SELECT 1 FROM task WHERE state='ready'"))
        info,files=pair(self.b,self.p,self.render["id"],0)
        self.assertFalse(info["matched"])
        self.assertEqual(len(files),2)

    def test_cannot_open_arbitrary_files_or_cross_revision(self):
        client=app_for(self.root).test_client()
        path="http://127.0.0.1:8846/api/project/"+self.p+"/compare/"+self.render["id"]+"/0"
        self.assertEqual(client.get(path).json["source"],[3.,6.])
        self.assertEqual(client.get(path+"/aligned").status_code,404)
        self.assertEqual(client.get(path+"/other").status_code,404)
        with client.get(path+"/source") as r:
            self.assertEqual(r.data,b"source.jpg")
        self.b.revise(self.p,1,self.cfg)
        self.assertEqual(client.get(path).status_code,400)

    def test_reopen_preserves_versions_and_change_makes_distinct_project(self):
        b=self.b
        brief=json.loads(b.project(self.p)["brief"])
        new=dict(brief,catalog_revision="siglip2-q8/4",direction_format=2)
        self.assertEqual(self.p,b.create(new,reuse=True))
        self.assertEqual(brief,json.loads(b.project(self.p)["brief"]))
        self.assertNotEqual(self.p,b.create(dict(new,goal="different"),reuse=True))
        self.assertNotEqual(self.p,b.create(new))

    def test_diagnostic_prompt_removed_on_worker_failure(self):
        from camap.worker import Worker,Job
        from camap.governor import Load
        from unittest.mock import patch
        b=self.b
        b.enqueue(self.p,1,"brief",{})
        worker=Worker(b)
        def handler(t,cfg,q,tmp):
            (tmp/"ask.txt").write_text("test")
            return Job(["not-used"],Load(.1,"light")),json.loads
        with patch.object(worker,"ready",return_value="normal"),patch.object(worker,"_controlled",side_effect=Refused("failed")):
            result=worker.tick(handler)
        self.assertEqual(result["state"],"blocked")
        self.assertFalse(list(self.root.rglob("ask.txt")))

    def test_held_export_is_diagnostic_only(self):
        from camap.decisions import accept_master, confirm_observations
        b=self.b
        draft=self.render
        q=json.loads(draft["payload"])
        out=json.loads(draft["outcome"])
        key=self.close_task("export",q,out,[draft["id"]])
        client=app_for(self.root).test_client()
        base="http://127.0.0.1:8846/media/"+self.p+"/"
        self.assertEqual(client.get(base+key).status_code,404)
        record_review(b,b.task(key),self.details)
        with client.get(base+key) as resp:
            self.assertEqual(resp.data,b"test.mp4")
            self.assertIn("chua-duyet",resp.headers["Content-Disposition"])
        self.assertEqual(pair(b,self.p,key,0)[0]["critic"],"F")
        self.assertEqual(client.get(base+"master").status_code,404)
        with self.assertRaises(Refused):
            accept_master(b,self.p,1,out["artifact"])
        with self.assertRaises(Refused):
            confirm_observations(b,self.p,1,key,out["artifact"],digest(self.details),"test only")
        b.revise(self.p,1,self.cfg)
        self.assertEqual(client.get(base+key).status_code,404)

    def test_no_source_outside_shot(self):
        with self.assertRaises(Refused):
            alignment(self.cfg,dict(self.cut,in_ms=5800))
