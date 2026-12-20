from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from camap import gemma
from camap.common import Refused, Wait, dumps, sha
from camap.storage import inventory


class ObserverIsolation(TestCase):
    t=dict(role="Critic",op="observe")
    cfg=dict(mode="shadow_gemma")
    q=dict(images=[dict(path="test.jpg",sha256="digest")],prompt="visible action")

    def test_no_production_tool_and_no_expected_action(self):
        for t,cfg,q in [(self.t,dict(mode="production"),self.q),
                        (dict(self.t,role="Editor"),self.cfg,self.q),
                        (self.t,self.cfg,dict(self.q,answer="A")),
                        (self.t,self.cfg,dict(self.q,images=self.q["images"]*2))]:
            with self.assertRaises(Refused):
                gemma.shadow_job(t,cfg,q)
        with patch("camap.gemma.ready",return_value=False),self.assertRaises(Wait):
            gemma.shadow_job(self.t,self.cfg,self.q)

    def test_model_revision_and_footprint(self):
        with patch("camap.gemma.ready",return_value=True):
            job,decode=gemma.shadow_job(self.t,self.cfg,self.q)
        self.assertEqual(job.load.gib,5.7)
        self.assertEqual(job.argv[-1],"--gemma")
        self.assertEqual(job.stdin,dumps(self.q).encode())
        record=dict(code="X",revision=gemma.MANIFEST["revision"],model=gemma.MANIFEST["repo"])
        data=dict(seen={"digest":record})
        self.assertEqual(decode(dumps(data)),data)
        record["revision"]="other"
        with self.assertRaises(Refused):
            decode(dumps(data))

    def test_weight_signature_and_quota_classification(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            f=root/"models"/"model.safetensors"
            f.parent.mkdir()
            initial=inventory(root,models=True)["models"]["bytes"]
            f.write_bytes(b"abc")
            spec=dict(bytes=3,sha256=sha(f))
            self.assertTrue(gemma.verified(f,spec))
            self.assertEqual(inventory(root,models=True)["models"]["bytes"],initial+3)
            f.write_bytes(b"abd")
            self.assertFalse(gemma.verified(f,spec))

    def test_conservative_comparison_defers_disagreement_and_keeps_shared_errors(self):
        from camap.observer_trial import agreement
        cases=[dict(id=str(i),ask="B",domain="skin",kind="conflict",seen="C") for i in range(4)]
        q=dict(rows=[dict(id=str(i),critic=code) for i,code in enumerate("BBAA")])
        g={str(i):dict(observe=code) for i,code in enumerate("BCX")}
        result=agreement(cases,q,g)
        self.assertEqual(result["compared"],3)
        self.assertEqual(result["deferred"],2)
        self.assertEqual(result["primary"]["counts"]["false_accept"],2)
        self.assertEqual(result["both_required"]["counts"]["false_accept"],1)
        self.assertEqual(result["both_required"]["counts"]["uncertain"],2)
        self.assertFalse(result["can_promote"])
