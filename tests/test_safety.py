from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import re

from camap import audit,bench,decisions,editor,pipeline,repair,service
from camap.board import Board
from camap.common import Refused,sha,dumps,digest
from camap.examples import tea,replay_order
from camap.segments import video_key
from camap.timeline import assemble
from camap.web import app_for


class Safety(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir=Path(temp.name).resolve()
        self.b=Board(self.dir,lock_path=self.dir/"lock")
        self.addCleanup(self.b.close)
        self.cfg=dict(tea(voice=False),mode="production",scope="local",goal="test")
        self.p=self.b.create(self.cfg)

    def close_task(self,op,data,result):
        b=self.b
        key=b.enqueue(self.p,b.project(self.p)["rev"],op,data)
        with b.machine():
            t=b.claim()
            self.assertEqual(t["id"],key)
            b.start(t)
            b.finish(t,result)
        return b.task(key)

    def review(self,issues):
        f=self.dir/"draft.mp4"
        f.write_bytes(b"simulated")
        h=sha(f)
        edl=assemble(self.cfg,replay_order())
        t=self.close_task("preview",dict(edl=edl,brief=self.cfg),
                          dict(artifact=h,edl_hash=digest(edl),files=[dict(path=str(f),sha256=h)]))
        details=dict(findings=issues,edl=digest(edl))
        decisions.record_review(self.b,t,details)
        return [self.b,self.p,1,t["id"],h,digest(details),"Tôi đã đối chiếu"]

    def test_owner_cannot_override_block_or_incomplete_check(self):
        args=self.review([dict(code="word_action",severity="block")])
        with self.assertRaises(Refused):
            decisions.confirm_observations(*args)
        self.assertFalse(decisions.owner_checkable(dict(findings=[dict(code="missing_visual_check",severity="unknown")])))

    def test_exact_digest_for_manual_evidence(self):
        args=self.review([dict(code="transcript_uncertain",severity="unknown")])
        wrong=list(args)
        wrong[-2]="bad"
        with self.assertRaises(Refused):
            decisions.confirm_observations(*wrong)
        decisions.confirm_observations(*args)
        self.assertEqual(self.b.one("SELECT verdict FROM decision")[0],"eligible")
        self.assertIsNone(decisions.deliverable(self.b,self.p))
        with self.assertRaises(Refused):
            decisions.confirm_observations(*args)

    def test_media_change_prevents_confirmation(self):
        args=self.review([dict(code="caption_uncertain",severity="unknown")])
        (self.dir/"draft.mp4").write_bytes(b"changed")
        with self.assertRaises(Refused):
            decisions.confirm_observations(*args)

    def test_revision_reuses_voice_except_changed_line(self):
        f=self.dir/"sound.wav"
        f.write_bytes(b"fixture")
        data=dict(line="cta",key="c1")
        t=self.close_task("voice",data,dict(key="c1",files=[dict(path=str(f),sha256=sha(f))]))
        self.b.revise(self.p,1,self.cfg)
        new=self.b.task(self.b.enqueue(self.p,2,"voice",data))
        self.assertEqual(decisions.output(new)["reused"],t["id"])
        fresh=self.b.task(self.b.enqueue(self.p,2,"voice",dict(line="cta",key="c2")))
        self.assertEqual(fresh["state"],"ready")
        f.write_bytes(b"changed")
        self.b.revise(self.p,2,self.cfg)
        self.assertEqual(self.b.task(self.b.enqueue(self.p,3,"voice",data))["state"],"ready")

    def test_segment_key_timing_and_caption(self):
        c=assemble(self.cfg,replay_order())["cuts"][0]
        base=video_key(c,False,"4.0")
        self.assertEqual(base,video_key(dict(c,at=15),False,"4.0"))
        for key,v in (("frames",1000),("in_ms",1580),("text","changed"),("source_hash","new")):
            self.assertNotEqual(base,video_key(dict(c,**{key:v}),False,"4.0"))
        self.assertNotEqual(base,video_key(c,True,"4.0"))

    def test_safe_retry_format_error_not_a_permanent_block(self):
        b=self.b
        k=b.enqueue(self.p,1,"brief",{"options":{"A":"ok"}})
        with b.machine():
            t=b.claim()
            b.start(t)
            b.finish(t,{},state="blocked",reason="Director trả mã sai")
        nxt=pipeline.ensure(b,self.p,1,"brief",{"options":{"A":"ok"}})
        self.assertEqual(decisions.payload(nxt)["prior"],k)
        self.assertNotEqual(service.snapshot(b,self.p)["status"],"blocked")
        with self.assertRaises(Refused):
            b.retry_failed(self.p,k)

    def test_local_repair_stays_inside_authorized_source(self):
        edl=assemble(self.cfg,replay_order())
        shot=self.cfg["shots"]["K15"]
        x=dict(self.cfg,shots=dict(self.cfg["shots"],newshot=dict(shot)))
        result=repair.substitute(self.cfg,edl,x,edl["cuts"][3]["at"])
        self.assertEqual(result["cuts"][3]["shot"],"newshot")
        self.assertEqual([c["text"] for c in result["cuts"]],[c["text"] for c in edl["cuts"]])

    def test_benchmark_never_promotes_on_simulated_perfect_score(self):
        cases=bench.dataset()
        samples={c["id"]:dict(observe=c["seen"],inspect=c["seen"]) for c in cases}
        r=bench.score(cases,samples)
        self.assertEqual(r["counts"]["correct"],60)
        self.assertFalse(r["can_promote"])

    def test_rates_use_reviewed_denominators_and_distinguish_correlated_errors(self):
        cases=[dict(id="1",domain="skin",ask="A",kind="match",seen="A"),
               dict(id="2",domain="skin",ask="A",kind="conflict",seen="B"),
               dict(id="3",domain="skin",ask="B",kind="unknown",seen="X"),
               dict(id="4",domain="skin",ask="B",kind="match",seen="B")]
        self.assertTrue(all(x is None for x in bench.score(cases,{})["rates"].values()))
        raw={"1":{"observe":"B","inspect":"C"},"2":{"observe":"A","inspect":"A"},
             "3":{"observe":"X","inspect":"X"}}
        report=bench.score(cases,raw)
        self.assertEqual(report["counts"]["pending"],1)
        self.assertEqual(report["rates"],dict(false_accept=.5,false_reject=1,uncertain=1/3,
                         both_wrong=2/3,identical_error=1/3))

    def test_loopback_checks_host_origin_and_token(self):
        client=app_for(self.dir).test_client()
        url="http://127.0.0.1:8846"
        self.assertEqual(client.get("/",base_url="http://elsewhere.local").status_code,403)
        home=client.get("/",base_url=url)
        self.assertEqual(home.status_code,200)
        token=re.search(r'name="ca-map" content="([^"]+)"',home.get_data(as_text=True))[1]
        route="/api/project/"+self.p+"/pause"
        for h in ({},{"X-Ca-Map":token,"Origin":"http://example.org"},{"X-Ca-Map":"bad","Origin":url}):
            self.assertEqual(client.post(route,base_url=url,json={"rev":1},headers=h).status_code,403)
        result=client.post(route,base_url=url,json={"rev":1},headers={"X-Ca-Map":token,"Origin":url})
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.b.project(self.p)["paused"],1)
