"""Coverage, chronology and editorial choices must survive every repair."""
import unittest

from camap import library, planning, timeline
from camap.common import Refused


class SourceRules(unittest.TestCase):
    def setUp(self):
        # Two files contain a making-of shot and a finished view in each half.
        assets={a:dict(sha256=a,duration_ms=16000) for a in "ab"}
        shots={a+str(i):dict(asset=a,start_ms=i*4000,end_ms=(i+1)*4000,
               action=action,confidence="verified",score=.9 if a=="a" else .1)
               for a in assets for i,action in enumerate("ABAB")}
        lines={k:dict(text=k,actions=actions,min_frames=30)
               for k,actions in (("hook","AB"),("demo","A"),("name","B"),("cta","B"))}
        self.brief=dict(assets=assets,frames=450,shots=shots,lines=lines,required=list(lines),
                        hook="hook",cta="cta",direction_format=2,ordered=[],cut_count=[4,4],
                        sequence=dict(min_sources=2,forward=True,compare_last=True))

    def codes(self,ids):
        x=timeline.assemble(self.brief,list(zip(ids,self.brief["required"])))
        return {r["code"] for r in timeline.preflight(self.brief,x,verify=False)}

    def test_invalid_request(self):
        for rules in (None,[],{"forward":1},{"min_sources":True},{"min_sources":3},
                      {"compare_last":True},{"min_sources":0},{"unknown":1}):
            with self.subTest(rules=rules),self.assertRaises(Refused):
                library.sequence_rules({"sequence":rules},self.brief["assets"],15)
        self.assertEqual(library.sequence_rules({}, {},1),{})

    def test_chronology_per_file(self):
        self.assertFalse(self.codes(["a0","a2","a3","b1"]))
        self.assertIn("source_backtrack",self.codes(["a2","a0","a3","b1"]))

    def test_same_source_is_not_a_comparison(self):
        self.assertTrue({"source_coverage","comparison_missing"}<=self.codes(["a0","a2","a1","a3"]))
        result=self.codes(["a0","b0","b1","b3"])
        self.assertIn("comparison_missing",result)
        self.assertNotIn("source_coverage",result)

    def test_opener_alternatives_respect_limits_even_when_one_source_ranks_higher(self):
        options=planning.candidates(self.brief,{})
        self.assertEqual(len(planning.pools(self.brief,options)),2)
        for x in options:
            self.assertFalse(timeline.preflight(self.brief,x,verify=False))
            self.assertEqual(len({c["source_hash"] for c in x["cuts"]}),2)
            self.assertEqual(len({row["source"] for row in planning.describe(self.brief,x)}),2)
        self.assertEqual(options,planning.candidates(self.brief,{}))

    def test_missing_visual_evidence_cannot_be_filled_from_one_source(self):
        for shot in self.brief["shots"].values():
            if shot["asset"]=="b":
                shot["confidence"]="unknown"
        self.assertEqual(planning.candidates(self.brief,{}),[])
