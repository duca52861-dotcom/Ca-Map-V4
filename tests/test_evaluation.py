"""Temporary acceptance ledgers. Test ratings never reach the local project store."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from camap import autonomy, control, library, pipeline
from camap.board import Board
from camap.common import ROOT, Refused, read
from camap.web import app_for
from tools.impossible import run


class Evaluation(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.b=Board(self.root,lock_path=self.root/"machine")
        self.addCleanup(self.b.close)
        self.src=ROOT/"examples/teashell.json"

    def test_invalid_briefs(self):
        result=run()
        self.assertEqual(result["stopped_correctly"],10)

    def test_controller_is_unique_and_stop_is_scoped(self):
        self.assertFalse(control.active(self.root))
        with control.supervise(self.root) as first:
            self.assertTrue(control.active(self.root))
            with self.assertRaises(Refused),control.supervise(self.root):
                self.fail("duplicate")
            self.assertFalse(first.is_set())
            self.assertTrue(control.active(self.root,halt=True))
            self.assertTrue(first.is_set())
        with control.supervise(self.root) as second:
            self.assertFalse(second.is_set())
        self.assertFalse(control.active(self.root))

    def test_computational_sources_not_available_to_ads(self):
        files=self.root/"public-eval/computational-only"
        files.mkdir(parents=True)
        src=files/"input.MOV"
        src.write_bytes(b"fixture")
        cfg=dict(read(self.src),sources=[str(src)])
        with patch("camap.library.STATE",self.root),self.assertRaisesRegex(Refused,"đo tải máy"):
            library.intake(cfg,self.root)

    def test_scoped_reconciliation_only_visits_the_changed_project(self):
        b=self.b
        autonomy.register(b,self.src)
        ids=[x[0] for x in b.db.execute("SELECT id FROM project ORDER BY created")]
        result=pipeline.reconcile(b,project=ids[0])
        self.assertEqual(list(result),ids[:1])
        self.assertEqual({x[0] for x in b.db.execute("SELECT project FROM task")},{ids[0]})
        b.pause(ids[1])
        self.assertFalse(pipeline.reconcile(b,project=ids[1]))
        self.assertEqual(set(pipeline.reconcile(b)),{ids[0],ids[2]})

    def test_seeds_hidden_and_no_duplicate_product(self):
        b=self.b
        autonomy.register(b,self.src)
        self.assertEqual(autonomy.report(b)["attempts"],3)
        with self.assertRaises(Refused):
            autonomy.register(b,self.src)
        configs=[json.loads(r[0]) for r in b.db.execute("SELECT brief FROM project ORDER BY created")]
        self.assertEqual(len({cfg["seed"] for cfg in configs}),3)
        self.assertNotEqual(configs[0]["source_order"],configs[1]["source_order"])
        self.assertEqual([q["sha256"] for q in library.parts(configs[0])],configs[0]["source_order"])
        pipeline.reconcile(b)
        self.assertEqual(b.one("SELECT min(priority) FROM task")[0],8)
        client=app_for(self.root).test_client()
        url="http://127.0.0.1:8846"
        self.assertFalse(client.get("/api/projects",base_url=url).json["items"])
        self.assertIn("Chưa có bản đủ điều kiện",client.get("/evaluate",base_url=url).get_data(as_text=True))

    def test_no_denominator_loss_no_repeat_and_no_changed_file(self):
        b=self.b
        autonomy.register(b,self.src)
        runs=b.db.execute("SELECT * FROM challenge ORDER BY run").fetchall()
        files={}
        for r in runs[:2]:
            f=self.root/r["project"]
            f.write_bytes(r["project"].encode())
            files[r["project"]]=str(f)
        b.event(runs[2]["project"],1,"held",dict(reason="missing evidence"))
        with patch("camap.autonomy.deliverable",side_effect=lambda _,p:files.get(p)):
            result=autonomy.report(b)
            self.assertEqual(result["attempts"],3)
            self.assertEqual(result["passes"],0)
            for r in runs[:2]:
                for i in range(3):
                    autonomy.rate(b,r["token"],"test "+str(i),[5,4,4,5,5],False)
                with self.assertRaises(Refused):
                    autonomy.rate(b,r["token"],"Test  1",[4]*5,False)
            result=autonomy.report(b)
            self.assertEqual(result["products_passed"],1)
            self.assertEqual(result["passes"],2)
            self.assertFalse(result["candidate_for_review"])
            Path(files[runs[0]["project"]]).write_bytes(b"changed")
            self.assertEqual(autonomy.report(b)["passes"],1)
            with self.assertRaises(Refused):
                autonomy.locked(b,runs[0]["token"])

    def test_one_reported_blocker_prevents_pass(self):
        b=self.b
        autonomy.register(b,self.src)
        r=b.one("SELECT * FROM challenge")
        src=self.root/"fixture.mp4"
        src.write_bytes(b"synthetic")
        with patch("camap.autonomy.deliverable",return_value=str(src)):
            autonomy.freeze_ready(b)
            for i in range(3):
                autonomy.rate(b,r["token"],"test "+str(i),[5]*5,i==1)
            self.assertEqual(autonomy.report(b)["passes"],0)
    def test_revise_copy_revokes_leases_and_preserves_locks(self):
        from camap import service
        b=self.b
        p=service.create(b,self.src)
        cfg=json.loads(b.project(p)["brief"])
        change=dict(lines={k:v["text"] for k,v in cfg["lines"].items()},voice=cfg["voice"],goal=cfg["goal"])
        with self.assertRaises(Refused):
            service.revise_copy(b,p,1,change)
        change["lines"]["cta"]="Nhắn tin để hỏi thêm"
        service.revise_copy(b,p,1,change)
        latest=json.loads(b.project(p)["brief"])
        self.assertEqual(b.project(p)["rev"],2)
        self.assertEqual(cfg["ordered"],latest["ordered"])
        self.assertEqual(cfg["assets"],latest["assets"])
        self.assertEqual(latest["lines"]["cta"]["text"],change["lines"]["cta"])
        self.assertFalse(b.one("SELECT 1 FROM task WHERE rev=1 AND state!='revoked'"))
        change["lines"]["cta"]="Tôi đã thay đổi"
        with self.assertRaises(Refused):
            service.revise_copy(b,p,1,change)

    def test_admission_waits_without_rewriting_unchanged_queue(self):
        from camap.governor import Load, Sample
        from camap.worker import Worker, Job
        from camap.common import GIB, MIB
        import sys,time
        class Meter:
            available=4*GIB
            def sample(self,pids):
                return Sample(time.monotonic(),self.available,20*MIB,0,1,0,True,601,600*GIB)
            def usage(self,pid):
                return (0,0,0)
        mac=Meter()
        b=self.b
        p=b.create(dict(mode="diagnostic"))
        key=b.enqueue(p,1,"brief",{})
        w=Worker(b,mac=mac,foreground=True)
        w.guard.normal_since=time.monotonic()-61
        def build(*args):
            return Job([sys.executable,"-c","print('{}')"],Load(4,"deep")),json.loads
        self.assertEqual(w.tick(build)["state"],"wait_ram")
        b.db.execute("UPDATE task SET wake=1 WHERE id=?",(key,))
        for i in range(3):
            w.sample()
            self.assertIsNone(w.tick(build))
        self.assertEqual(b.task(key)["attempt"],1)
        mac.available=7*GIB
        w.sample()
        self.assertEqual(w.tick(build)["state"],"closed")
        self.assertEqual(b.task(key)["attempt"],2)
    def test_storage_buckets_dedup_and_reservation(self):
        from camap.storage import inventory, check_quota
        from camap.common import Wait
        import os
        a=self.root/"a.wav"
        a.write_bytes(b"abc")
        os.link(a,self.root/"other.wav")
        (self.root/"public-eval").mkdir()
        (self.root/"public-eval"/"original.mp4").write_bytes(b"orig")
        (self.root/"retry.partial").mkdir()
        (self.root/"retry.partial"/"x.jpg").write_bytes(b"failed")
        sums=inventory(self.root)
        self.assertEqual(sums["cache"]["bytes"],3)
        self.assertEqual(sums["references"]["bytes"],4)
        self.assertEqual(sums["working"]["bytes"],6)
        sums["cache"]["remaining"]=4
        with self.assertRaises(Wait):
            check_quota(sums,"preview",5)
        check_quota(sums,"voice",4)
        self.assertTrue(a.exists())
