from copy import deepcopy
import unittest

from camap.examples import tea,replay_order
from camap.timeline import assemble,preflight
from camap.common import Refused
from camap.agents import parse_director


class TestTimeline(unittest.TestCase):
    def setUp(self):
        self.brief=tea(voice=False)
        self.edl=assemble(self.brief,replay_order())

    def codes(self):
        return [r["code"] for r in preflight(self.brief,self.edl,verify=False)]

    def test_replay_retimed_and_referenced(self):
        self.assertFalse(preflight(self.brief,self.edl))
        self.assertEqual(sum(c["frames"] for c in self.edl["cuts"]),450)
        self.assertGreaterEqual(self.edl["cuts"][0]["frames"],57)

    def test_no_shortening_action_to_fit(self):
        self.edl["cuts"][0]["frames"]=30
        self.assertIn("action_truncated",self.codes())
        self.assertIn("gap_or_overlap",self.codes())

    def test_veto_unapproved_copy(self):
        self.edl["cuts"][2]["text"]="Thấm nhanh, không bết dính"
        self.assertIn("unapproved_text",self.codes())

    def test_watch_for_source_overrun(self):
        self.edl["cuts"][1]["frames"]=92
        self.assertIn("source_overrun",self.codes())

    def test_lock_revision(self):
        self.brief["price"]="changed"
        self.assertIn("stale_request",self.codes())

    def test_no_end_slate_or_other_negative_example_in_cutaway(self):
        self.brief["direction_format"]=2
        self.brief["shots"]["K14"]["action"]="end_slate"
        self.edl=assemble(self.brief,replay_order())
        self.assertIn("unapproved_visual",self.codes())

    def test_wrong_timing(self):
        a=self.edl["cuts"][1]
        a.update(line="spread",text=self.brief["lines"]["spread"]["text"])
        self.assertIn("word_action",self.codes())

    def test_story_order(self):
        order=replay_order()
        order[1],order[2]=order[2],order[1]
        self.edl=assemble(self.brief,order)
        self.assertIn("action_sequence",self.codes())

    def test_false_winner(self):
        with self.assertRaises(Refused):
            parse_director(b"B | chose it",{"A":{}})
        with self.assertRaises(Refused):
            parse_director(b"A | correct\nB | incorrect",{"A":{}})
        self.assertEqual(parse_director(b"A | selected",{"A":{}})["selected"],"A")
