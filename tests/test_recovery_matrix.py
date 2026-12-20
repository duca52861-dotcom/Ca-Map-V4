"""Ten coordination faults. True process signals and SQLite, isolated media, simulated OS readings."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from camap.board import Board
from camap.common import Refused, Wait, GIB, MIB, sha
from camap.decisions import deliverable, file_ref
from camap.governor import Load, Sample
from camap.inspect_media import probe
from camap.worker import Job, Worker


class Meter:
    def __init__(self):
        self.fault={}
        self.space=600*GIB

    def sample(self,pids):
        fields=dict(available=9*GIB,group=40*MIB,pressure=1,thermal=0,swap=0,ac=True,idle=720,disk=self.space)
        if pids:
            fields.update(self.fault)
        return Sample(time.monotonic(),**fields)

    def usage(self,pid):
        return 0,0,0


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"mutex"
        self.b=Board(self.root,lock_path=self.path)
        self.addCleanup(self.b.close)
        self.p=self.b.create({"mode":"fault_injection"})
        self.mac=Meter()
        self.worker=Worker(self.b,background=True,mac=self.mac)
        self.worker.guard.normal_since=time.monotonic()-61

    def run_tool(self,code="import time;time.sleep(12)",op="preview",decode=json.loads):
        self.b.enqueue(self.p,1,op,{})
        def handler(t,b,q,tmp):
            return Job([sys.executable,"-B","-c",code],Load(.1,"edit",MIB),cwd=tmp),decode
        result=self.worker.tick(handler)
        self.assertFalse(self.b.one("SELECT 1 FROM task WHERE state IN ('claimed','running')"))
        self.assertIsNone(deliverable(self.b,self.p))
        self.assertEqual(self.path.read_text(),"")
        return result

    def test_01_return(self):
        self.mac.fault={"idle":0}
        result=self.run_tool()
        self.assertEqual(result["state"],"wait_idle")
        self.assertLess(result["metrics"]["wall_s"],5)

    def test_02_pressure(self):
        self.mac.fault={"pressure":4}
        self.assertEqual(self.run_tool()["state"],"wait_ram")
        self.assertIsNone(self.worker.guard.normal_since)

    def test_03_voice_failure(self):
        result=self.run_tool("raise SystemExit(11)","voice")
        self.assertEqual(result["state"],"blocked")
        self.assertIn("(11)",result["reason"])

    def test_04_source_changed(self):
        f=self.root/"source.mov"
        f.write_bytes(b"initial")
        h=sha(f)
        f.write_bytes(b"replacement")
        with self.assertRaises(Refused):
            file_ref(dict(files=[dict(sha256=h,path=str(f))]),h)

    def test_05_disk_reserve(self):
        self.mac.space=240*GIB
        r=self.run_tool()
        self.assertEqual(r["state"],"wait_disk")
        self.assertNotIn("wall_s",r["metrics"])

    def test_06_crashed_process(self):
        r=self.run_tool("from pathlib import Path;import os,signal;Path('master.mp4').write_bytes(b'bad');"
                        "os.kill(os.getpid(),signal.SIGKILL)","export")
        self.assertEqual(r["state"],"blocked")
        self.assertEqual(self.b.project(self.p)["aux"],3)
        self.assertTrue(list(self.root.rglob("*.partial/master.mp4")))
        self.b.retry_failed(self.p,r["id"])
        with self.b.machine():
            new=self.b.claim()
            self.assertEqual(new["id"],r["id"])
            self.b.start(new)
            self.b.finish(new,{},state="blocked",reason="end test")

    def test_07_bad_export(self):
        def check(raw):
            return probe(raw.decode().strip())
        r=self.run_tool("from pathlib import Path; f=Path('master.mp4'); f.write_bytes(b'broken'); print(f.resolve())",
                        "export",check)
        self.assertEqual(r["state"],"blocked")
        self.assertFalse(self.b.one("SELECT 1 FROM decision"))

    def test_08_duplicate(self):
        ids={self.b.enqueue(self.p,1,"preview",{"k":1}) for _ in range(30)}
        self.assertEqual(len(ids),1)
        self.assertEqual(self.b.one("SELECT count(*) FROM task")[0],1)

    def test_09_competition(self):
        other=Board(self.root/"other",lock_path=self.path)
        self.addCleanup(other.close)
        with self.b.machine():
            with self.assertRaises(Wait),other.machine():
                self.fail("Two workers acquired the machine")
        with other.machine():
            self.assertTrue(other.fd)

    def test_10_emergency(self):
        e=threading.Event()
        self.worker.external_stop=e
        interrupt=threading.Timer(.12,e.set)
        interrupt.start()
        r=self.run_tool()
        interrupt.join()
        self.assertEqual(r["state"],"ready")
        self.assertLess(r["metrics"]["wall_s"],5)
        self.assertEqual(self.b.task(r["id"])["reason"],"Người dùng dừng")
