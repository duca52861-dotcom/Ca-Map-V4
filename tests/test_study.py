"""All ballots and media in these tests live only in temporary SQLite databases."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from camap import pipeline, research, scorecard, service, study
from camap.board import Board
from camap.common import GIB, MIB, Refused, Wait, dumps, digest
from camap.examples import tea, replay_order
from camap.governor import Governor, Sample, Load
from camap.timeline import assemble
from camap.web import app_for


class StudyTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.b=b=Board(self.root,lock_path=self.root/"lock")
        self.addCleanup(b.close)
        cfg=dict(name="training",brand="test",mode="production",assets={"hash":{}})
        self.p=b.create(cfg)
        self.cfg=dict(cfg,name="unseen",assets={"new":{}})
        self.source=self.root/"project.json"
        self.source.write_text("{}")
        t=b.enqueue(self.p,1,"research",{})
        with b.machine():
            r=b.claim()
            b.start(r)
            b.finish(r,dict(hypothesis="Tester un réglage"))
        self.key=study.freeze_proposal(b,self.p,.34)
        self.files={}

    def pair(self):
        with patch("camap.study.library.intake",return_value=self.cfg):
            study.start(self.b,self.key,self.source)
        r=self.b.one("SELECT * FROM experiment")
        for name in ["base","candidate"]:
            path=self.root/(name+".mp4")
            path.write_bytes(name.encode())
            self.files[r[name]]=str(path)
        return r

    def test_distinct_holdout_and_priority(self):
        r=self.pair()
        t=self.b.task(self.b.enqueue(r["base"],1,"brief",{}))
        self.assertEqual(t["priority"],9)
        for cfg in (self.cfg,dict(self.cfg,name=" Training "),dict(self.cfg,brand="other"),
                    dict(self.cfg,name="different",assets={"hash":{}}),dict(self.cfg,name="another")):
            with self.subTest(cfg),patch("camap.study.library.intake",return_value=cfg),self.assertRaises(Refused):
                study.start(self.b,self.key,self.source)
        with patch("camap.study.library.intake",return_value=self.cfg),self.assertRaises(Refused):
            service.update(self.b,r["base"],1,self.source)

    def test_blind_interface_votes_and_tamper(self):
        r=self.pair()
        b=self.b
        with patch("camap.study.deliverable",side_effect=lambda _,p:self.files[p]):
            paths=study.collect(b,self.key,"UNSEEN")
            self.assertEqual(Path(paths["AB".index(r["side"])]).stem,"candidate")
            client=app_for(self.root).test_client()
            url="http://127.0.0.1:8846"
            route="/study/"+self.key
            landing=client.get(route,base_url=url)
            self.assertEqual(landing.status_code,200)
            page=landing.get_data(as_text=True)
            self.assertNotIn(r["candidate"],page)
            self.assertNotIn("proof_weight",page)
            self.assertNotIn(r["base"],client.get("/api/projects",base_url=url).get_data(as_text=True))
            self.assertEqual(client.get("/media/"+r["base"]+"/master",base_url=url).status_code,404)
            token=re.search('name="ca-map" content="([^"]+)"',page)[1]
            target=route+"/"+digest([self.key,"unseen"])
            with client.get(target+"/A",base_url=url,headers={"Range":"bytes=0-1"}) as media:
                self.assertEqual(media.status_code,206)
                self.assertIn("A.mp4",media.headers["Content-Disposition"])
            def vote(who,value=4):
                return client.post(target,base_url=url,headers={"Origin":url,"X-Ca-Map":token},
                    json=dict(judge=who,choice="draw",scores=[[value]*5,[4]*5]))
            self.assertEqual(vote("Agent").status_code,400)
            self.assertEqual(vote("tester",6).status_code,400)
            self.assertEqual(vote(" Tester ").status_code,200)
            self.assertEqual(vote("TESTER").status_code,400)
            self.assertEqual(b.one("SELECT COUNT(*) FROM vote")[0],1)
            self.assertFalse(research.report(b,self.key)["eligible"])
            Path(paths[0]).write_bytes(b"altered")
            self.assertEqual(vote("other").status_code,400)
            with self.assertRaises(Refused):
                study.activate(b,self.key,True)

    def test_cannot_collect_manual_edits(self):
        r=self.pair()
        self.b.event(r["candidate"],1,"human_evidence",{})
        with patch("camap.study.deliverable",side_effect=lambda _,p:self.files[p]),self.assertRaises(Refused):
            study.collect(self.b,self.key,"unseen")

    def test_quarantine_only_for_active_production(self):
        b=self.b
        b.db.execute("UPDATE skill SET stage='active',previous='builtin' WHERE id=?",(self.key,))
        p=b.create(dict(self.cfg,skill=self.key))
        self.assertFalse(study.rollback_if_needed(b,p))
        b.db.execute("INSERT INTO decision VALUES(?,?,?,?,?,?,?)",(p,1,"hash","t","file","blocked","{}"))
        self.assertTrue(study.rollback_if_needed(b,p))
        self.assertFalse(study.rollback_if_needed(b,p))
        self.assertIsNone(research.current(b,"test"))

    def test_repeated_errors_propose_once_and_keep_hold(self):
        b=self.b
        p=b.create(self.cfg)
        b.event(p,1,"held",{"reason":"x"},role="Critic")
        for i in range(2):
            b.db.execute("INSERT INTO decision VALUES(?,?,?,?,?,?,?)",
                         (p,1,i,i,"file","blocked",dumps(dict(findings=[dict(code="word_action")]))))
            pipeline.suggest_research(b,b.project(p))
        pipeline.suggest_research(b,b.project(p))
        self.assertEqual(b.one("SELECT count(*) FROM task WHERE project=? AND op='research'",(p,))[0],1)
        self.assertEqual(service.snapshot(b,p)["status"],"blocked")

    def test_research_never_bypasses_idle(self):
        guard=Governor()
        for t in range(62):
            s=guard.observe(Sample(t,10*GIB,40*MIB,0,1,0,True,550,600*GIB))
        with self.assertRaises(Wait) as exc:
            guard.check(s,Load(5.1,"deep",research=True),foreground=True,starting=True)
        self.assertEqual(exc.exception.state,"wait_idle")
        self.assertEqual(guard.check(s,Load(4,"deep"),foreground=True,starting=True),"normal")

    def test_scorecard_only_after_checks(self):
        cfg=tea(voice=False)
        edl=assemble(cfg,replay_order())
        report=dict(findings=[],edl=digest(edl),receipts=["verified"])
        card=scorecard.score(cfg,edl,report)
        self.assertEqual(sum(r["limit"] for r in card["axes"].values()),100)
        self.assertTrue(all(r["frames"] for r in card["axes"].values()))
        with self.assertRaises(Refused):
            scorecard.score(cfg,edl,dict(report,findings=[dict(code="word_action")]))
