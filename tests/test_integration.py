import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from camap import audit,library,planning,research,service
from camap.agents import MODEL,SHA35
from camap.board import Board
from camap.common import ROOT,Refused,digest,sha,dumps
from camap.decisions import assess,authorize_export,deliverable,record_review,window
from camap.examples import tea,replay_order
from camap.pipeline import advance_production
from camap.timeline import assemble
from camap.sync import locate,RATE
import numpy as np


class Sandbox(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()
        self.b=Board(self.path,lock_path=self.path/"session.lock")
        self.addCleanup(self.b.close)


class AdmissionTests(Sandbox):
    def test_library_excludes_descendant_exports(self):
        (self.path/"a.mp4").write_bytes(b"a")
        nested=self.path/"archive"
        nested.mkdir()
        (nested/"old.mp4").write_bytes(b"b")
        self.assertEqual(library.source_files([self.path]),[self.path/"a.mp4"])

    def test_real_input_hash_and_duration(self):
        p=service.create(self.b,ROOT/"examples/teashell.json")
        cfg=json.loads(self.b.project(p)["brief"])
        self.assertEqual(sorted(r["duration_ms"] for r in cfg["assets"].values()),[30040,32800])
        self.assertEqual(p,service.create(self.b,ROOT/"examples/teashell.json"))
        self.assertEqual(self.b.one("SELECT count(*) FROM task")[0],3)

    def test_no_grade_for_empty_action(self):
        b=tea(voice=False)
        b["classes"]=audit.SKIN
        edl=assemble(b,replay_order())
        d=dict(artifact="test",media=dict(frames=450,width=540,height=960,audio="aac",audio_seconds=15),
               decoded=True,strips=[])
        result=assess(b,edl,"test",d,dict(artifact="test",ocr=[]),{}, {})
        self.assertIn("missing_visual_check",[x["code"] for x in result])

    def test_alternatives_survive_same_scores(self):
        brief=tea(voice=False)
        groups=planning.pools(brief,planning.candidates(brief,{}))
        first=[{brief["shots"][item["cuts"][0]["shot"]]["action"] for item in g.values()} for g in groups]
        self.assertTrue(first[0] and first[1] and first[0].isdisjoint(first[1]))

    def test_check_physical_waveform(self):
        ref=np.random.default_rng(42).normal(size=4000)
        mix=np.zeros(3*RATE)
        mix[RATE+30:RATE+30+len(ref)]=ref
        self.assertAlmostEqual(locate(mix,ref)["start"],1.0025)
        self.assertIsNone(locate(mix,np.zeros(4096)))

    def test_legacy_cache_byte_bound(self):
        refs=audit.legacy_evidence()
        self.assertEqual({x["code"] for x in refs.values()},{"A","B"})
        self.assertNotIn("changed",refs)

    def test_repair_is_idempotent(self):
        p=self.b.create({})
        for _ in range(5):
            self.b.allow_repair(p,1,"A","sync",request="render01")
        self.assertEqual(1,self.b.one("SELECT repairs FROM budget")[0])

    def test_director_rejects_fake_weights(self):
        x={"model":MODEL,"selected":"A","option_digest":digest({}),"options_digest":digest({"A":{}})}
        with self.assertRaises(Refused):
            planning.selected(x,{"A":{}})

    def test_no_release_without_signed_selection(self):
        b=self.b
        cfg=tea(voice=False)
        p=b.create(cfg)
        k=b.enqueue(p,1,"export",{"director":"none"})
        with self.assertRaises(Refused):
            authorize_export(b,b.task(k),{"director":"none"})
        self.assertIsNone(deliverable(b,p))


class SkillTests(Sandbox):
    def test_new_skill_requires_real_gates(self):
        b=self.b
        research.init(b)
        key=research.freeze(b,"brand","Ưu tiên chứng cứ",["train"],{"proof_weight":.3})
        with self.assertRaises(Refused):
            research.register_pair(b,key,"train",digest("a"),digest("b"),"A",True,False)
        with self.assertRaises(Refused):
            research.activate(b,key,owner=True)
        for i in range(20):
            research.register_pair(b,key,str(i),digest(["a",i]),digest(["b",i]),"B",True,False)
            for reviewer in range(3):
                research.ballot(b,key,str(i),str(reviewer),"B" if i<15 else "draw",[[4]*5,[4]*5])
        self.assertTrue(research.report(b,key)["eligible"])
        self.assertEqual(research.report(b,key)["draws"],5)
        with self.assertRaises(Refused):
            research.activate(b,key)
        # Bare hash pairs without deliverable receipts cannot be promoted.
        with self.assertRaises(Refused):
            research.activate(b,key,owner=True)
        from unittest.mock import patch
        with patch("camap.study.verify_experiments"):
            research.activate(b,key,owner=True)
        self.assertIsNone(research.current(b,"other"))
        self.assertEqual(research.current(b,"brand")["id"],key)
        research.quarantine(b,key,"Lỗi mới")
        self.assertIsNone(research.current(b,"brand"))

    def test_reject_untrusted_changes(self):
        research.init(self.b)
        with self.assertRaises(Refused):
            research.freeze(self.b,"x","run",["a"],{"shell":"run"})

    def test_insufficient_ratings_never_pass(self):
        b=self.b
        research.init(b)
        key=research.freeze(b,"brand","Đo",["train"],{"proof_weight":.3})
        for i in range(20):
            research.register_pair(b,key,str(i),digest(["a",i]),digest(["b",i]),"A",True,i==0)
            for reviewer in range(2):
                research.ballot(b,key,str(i),str(reviewer),"A",[[5]*5,[5]*5])
        self.assertFalse(research.report(b,key)["eligible"])
        self.assertEqual(research.report(b,key)["reviewed"],0)
