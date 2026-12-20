"""Exercise coordinator over real SQLite and hashes. All model receipts in this file are simulated."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from camap import agents, audit, pipeline, planning
from camap.board import Board
from camap.common import ROOT, Refused, digest, dumps, sha
from camap.decisions import (authorize_export, deliverable, output, payload,
                             record_review, file_ref, window)
from camap.examples import tea
from camap.timeline import preflight


class FlowTest(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.b=Board(self.root,lock_path=self.root/"lock")
        self.addCleanup(self.b.close)
        self.brief=tea(voice=False)
        self.brief.update(mode="production",scope="local",goal="test",classes={
            **audit.SKIN,"amber":"warm bottle","pack":"bottle","touch":"cap","logo":"logo"})
        self.p=self.b.create(self.brief)
        self.finished=[]
        self.edls={}
        self.inspected={}
        self.false_seen=False

    def artifact(self,tag):
        f=self.root/tag
        f.write_text(tag)
        return dict(path=str(f),sha256=sha(f),bytes=f.stat().st_size)

    def receipt(self,t):
        op=t["op"]
        q=payload(t)
        self.finished.append(op)
        if op in ("brief","direct","choose"):
            return agents.parse_director(b"A | fixture choice",q["options"])
        if op in ("preview","export"):
            if op=="export":
                authorize_export(self.b,t,q)
            self.assertFalse(preflight(q["brief"],q["edl"]))
            ref=self.artifact(t["id"])
            self.edls[ref["sha256"]]=q["edl"],op
            return dict(files=[ref],artifact=ref["sha256"],edl_hash=digest(q["edl"]))
        if op=="measure":
            x,kind=self.edls[q["sha256"]]
            w=1080 if kind=="export" else 540
            rows=[];files=[]
            for i,c in enumerate(x["cuts"]):
                a,b=window(c)
                f=self.artifact(t["id"]+"-"+str(i))
                files.append(f)
                code=self.brief["shots"][c["shot"]]["action"]
                self.inspected[f["sha256"]]=code
                rows.append(dict(start=a,end=b,sha256=f["sha256"]))
            return dict(files=files,strips=rows,decoded=True,artifact=q["sha256"],media=dict(
                width=w,height=w*16//9,frames=450,audio="aac",audio_seconds=15))
        if op=="audit":
            return dict(artifact=q["artifact"],issues=[],ocr=[["fixture"] for c in q["edl"]["cuts"] if c["text"]])
        if op=="observe":
            self.assertEqual(set(q),{"images","prompt"})
            seen={i["sha256"]:dict(code=self.inspected[i["sha256"]]) for i in q["images"]}
            if self.false_seen and t["branch"]=="B":
                next(iter(seen.values()))["code"]="X"
            return dict(seen=seen)
        raise AssertionError(op)

    def drive(self):
        b=self.b
        with patch("camap.pipeline.queue_sources",return_value=[]),patch("camap.pipeline.catalog",return_value=self.brief):
            for _ in range(80):
                state=pipeline.advance_production(b,self.p)
                if state=="owner_review":
                    return state
                with b.machine():
                    t=b.claim()
                    self.assertTrue(t,state)
                    b.start(t)
                    b.finish(t,self.receipt(t))
        self.fail("Loop never converged")

    def test_end_to_end_gates_and_tamper(self):
        self.assertEqual(self.drive(),"owner_review")
        self.assertEqual(self.finished.count("preview"),2)
        self.assertEqual(self.finished.count("export"),1)
        self.assertGreater(self.finished.index("choose"),self.finished.index("observe"))
        self.assertGreater(self.finished.index("export"),self.finished.index("choose"))
        master=Path(deliverable(self.b,self.p))
        self.assertTrue(master.is_file())
        self.assertEqual(self.drive(),"owner_review")
        master.write_bytes(b"modified")
        self.assertIsNone(deliverable(self.b,self.p))

    def test_skip_unresolved_branch_and_revoke(self):
        self.false_seen=True
        self.assertEqual(self.drive(),"owner_review")
        choice=self.b.one("SELECT * FROM task WHERE op='choose'")
        self.assertEqual(len(payload(choice)["refs"]),1)
        self.assertTrue(deliverable(self.b,self.p))
        self.b.revise(self.p,1,dict(self.brief,name="new"))
        self.assertIsNone(deliverable(self.b,self.p))
