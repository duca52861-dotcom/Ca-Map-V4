from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from camap import titles
from camap.common import Refused
from camap.render import stamp
from tools.reference_cut import options


class TestTitles(TestCase):
    def test_reference_never_has_production_rights(self):
        cfg,edls=options()
        self.assertEqual(cfg["scope"],"development")
        self.assertEqual(cfg["mode"],"guided_reference")
        self.assertEqual(len({x["cuts"][0]["shot"] for x in edls.values()}),2)
        for e in edls.values():
            self.assertEqual(sum(c["frames"] for c in e["cuts"]),450)
            self.assertEqual(len(set(c["source_hash"] for c in e["cuts"])),2)

    def test_approved_text_and_control_escapes(self):
        with TemporaryDirectory() as td:
            dst=Path(td)/"titles.ass"
            cut=dict(at=0,frames=75,text="Serum đặc hay lỏng?",line="hook")
            titles.write([cut],dst,stamp)
            file=dst.read_text()
            self.assertEqual(file.count(cut["text"]),1)
            self.assertIn("0:00:02.50,Title",file)
            self.assertNotIn("TeaShell",file)
            for s in ("A\nB","{\\pos(1,1)}","A\\NB","! "*50):
                with self.assertRaises(Refused):
                    titles.write([dict(cut,text=s)],dst,stamp)

    def test_preset_does_not_mutate_legacy(self):
        self.assertEqual(titles.preset({"style":"premium"}),"legacy")
        self.assertEqual(titles.preset({"style":"premium","picture_check":True}),"premium-v2")
