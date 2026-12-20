"""Deterministic media geometry and end-result rules, without models or video rendering."""
from unittest import TestCase
from unittest.mock import patch

from camap import decisions, library, planning, timeline
from camap.common import Refused
from camap.framing import display_size
from camap.inspect_media import foreground_box


def brief():
    assets = {
        k: dict(sha256=k, duration_ms=15047, media=dict(width=720, height=480))
        for k in "ab"
    }
    shots = {
        k + str(i): dict(asset=k, start_ms=i * 3750, end_ms=(i + 1) * 3750,
                         action=action, confidence="verified", score=.5)
        for k in assets for i, action in enumerate("ABAB")
    }
    lines = {k: dict(text=k, actions=actions, min_frames=30)
             for k, actions in (("hook", "AB"), ("demo", "A"), ("name", "B"), ("cta", "B"))}
    return dict(assets=assets, frames=360, shots=shots, lines=lines,
                required=list(lines), classes={"A": "pour", "B": "cup"},
                hook="hook", cta="cta", ordered=[], cut_count=[4, 4],
                direction_format=2, picture_check=True,
                sequence=dict(min_sources=2, forward=True, compare_last=True, result_at_end=True))


class TailComparison(TestCase):
    def test_result_requires_two_sources_in_order(self):
        b = brief()
        for arg in ({"min_sources": 1}, {"forward": False}, {"compare_last": False},
                    {"result_at_end": "yes"}):
            with self.subTest(arg=arg), self.assertRaises(Refused):
                library.sequence_rules({"sequence": dict(b["sequence"], **arg)}, b["assets"], 15)
        self.assertEqual(library.sequence_rules(b, b["assets"], 15)["sequence"], b["sequence"])

    def test_planner_anchors_actual_rendered_tails(self):
        b = brief()
        candidates = planning.candidates(b, {})
        self.assertEqual(len(planning.pools(b, candidates)), 2)
        for x in candidates:
            self.assertFalse(timeline.preflight(b, x, verify=False))
            close = x["cuts"][-2:]
            self.assertEqual({c["source_hash"] for c in close}, {"a", "b"})
            for c in close:
                shot = b["shots"][c["shot"]]
                # The source window is 3.75 s, but the selected excerpt is only 3 s.
                self.assertLess(c["frames"] * 1000, (shot["end_ms"] - shot["start_ms"]) * 30)
                stop = c["in_ms"] * 30 + c["frames"] * 1000
                self.assertLessEqual(stop, shot["end_ms"] * 30)
                self.assertLess(shot["end_ms"] * 30 - stop, 1000)

    def test_rounding_and_out_of_order_manifest_preserve_tail(self):
        b = brief()
        b["frames"] = 363
        b["required"] = ["cta", "demo", "name", "hook"]
        b["assets"]["a"]["duration_ms"] = 15250
        x = timeline.assemble(b, [("a0", "hook"), ("b0", "demo"), ("a3", "name"), ("b3", "cta")])
        self.assertFalse(timeline.preflight(b, x, verify=False))
        self.assertEqual(x["cuts"][0]["in_ms"], 0)
        for cut in x["cuts"][-2:]:
            gap = (15000 - cut["in_ms"]) * 30 - 1000 * cut["frames"]
            self.assertGreaterEqual(gap, 0)
            self.assertLess(gap, 30)  # less than 1 ms of rounding, never past EOF

    def test_only_window_reaches_last_frame_is_insufficient(self):
        b = brief()
        x = timeline.assemble(b, list(zip(("a0", "b0", "a3", "b3"), b["required"])))
        # The same verified window still reaches the source tail, the excerpt does not.
        x["cuts"][-2]["in_ms"] = b["shots"]["a3"]["start_ms"]
        findings = timeline.preflight(b, x, verify=False)
        self.assertTrue(any(f["code"] == "result_not_at_end" and f["frame"] == x["cuts"][-2]["at"]
                            for f in findings))

    def test_explicit_action_onset_cannot_be_cropped_out(self):
        b = brief()
        b["shots"]["a3"]["onset_ms"] = 11300
        x = timeline.assemble(b, list(zip(("a0", "b0", "a3", "b3"), b["required"])))
        x["cuts"][-2]["in_ms"] = 12000
        self.assertIn("action_truncated", {f["code"] for f in timeline.preflight(b, x, verify=False)})

    def test_no_unseen_end_accepted_even_if_other_source_is_complete(self):
        b = brief()
        b["assets"]["a"]["duration_ms"] = 15251
        self.assertEqual(planning.candidates(b, {}), [])


class PictureReceipt(TestCase):
    def test_landscape_rotation_and_legacy_portrait(self):
        self.assertEqual(foreground_box(540, 960, (720, 480)), [0, 252, 540, 360])
        self.assertEqual(foreground_box(1080, 1920, (720, 480)), [0, 504, 1080, 720])
        rotated = display_size(dict(width=1920, height=1080, rotation=-90))
        self.assertIsNone(foreground_box(540, 960, rotated))
        with self.assertRaises(ValueError):
            foreground_box(540, 960, (0, 480))

    def review(self, final=False, change=None):
        b = brief()
        b["sequence"].pop("result_at_end")
        x = timeline.assemble(b, list(zip(("a0", "b0", "a3", "b3"), b["required"])))
        width, height = (1080, 1920) if final else (540, 960)
        box = foreground_box(width, height, (720, 480))
        seen, rows = {}, []
        for i, cut in enumerate(x["cuts"]):
            start, end = decisions.window(cut)
            row = dict(start=start, end=end, sha256=f"canvas-{i}", picture=f"subject-{i}", box=box)
            seen[row["picture"]] = dict(code=b["shots"][cut["shot"]]["action"])
            seen[row["sha256"]] = dict(code="X")
            rows.append(row)
        measure = dict(decoded=True, artifact="film", strips=rows,
                       media=dict(width=width, height=height, frames=360, seconds=12, fps="30/1", video="h264"))
        if change:
            change(measure, seen)
        with patch("camap.timeline.check_assets"):
            return decisions.assess(b, x, "film", measure, dict(artifact="film", ocr=[{}] * 4),
                                    seen, {}, final=final)

    def test_observer_reads_the_actual_picture_at_both_resolutions(self):
        self.assertFalse(self.review())
        self.assertFalse(self.review(final=True))

    def test_wrong_geometry_missing_crop_and_reused_preview_are_blocked(self):
        for mutation in ({"box": [0, 200, 540, 360]}, {"picture": None},
                         {"box": [0, 252, 540, 360]}):
            def alter(m, seen):
                m["strips"][0].update(mutation)
            with self.subTest(change=mutation):
                r = self.review(final=True, change=alter)
                self.assertTrue(any(f["severity"] == "block" and f["code"] == "invalid_picture_check"
                                    for f in r))

    def test_failed_decode_and_window_mismatch_are_blockers(self):
        def alter(m, seen):
            m["decoded"] = False
            m["strips"][1]["start"] += .1
        result = self.review(change=alter)
        self.assertEqual({f["code"] for f in result if f["severity"] == "block"},
                         {"invalid_media", "unexpected_window"})

    def test_missing_focused_observation_never_uses_canvas_as_substitute(self):
        def alter(m, seen):
            del seen["subject-0"]
            seen["canvas-0"]["code"] = "A"
        r = self.review(change=alter)
        self.assertIn("uncertain_action", {f["code"] for f in r})
