import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from camap.board import Board, Refused, Wait
from camap.common import MIB, GIB
from camap.governor import Sample, Load, Governor, disk_policy, model_load, cold_denial
from camap.worker import Worker, Job


def sample(at=0, **kw):
    return Sample(**{**dict(at=at,available=9*GIB,group=120*MIB,swap=100*MIB,
                 pressure=1,thermal=0,ac=True,idle=700,disk=600*GIB),**kw})


class GovernorTest(unittest.TestCase):
    def setUp(self):
        self.g=Governor()
        for t in range(61):
            self.g.observe(sample(t))

    def check(self,load,**kw):
        return self.g.check(self.g.observe(sample(61,**kw)),load,starting=True)

    def test_memory_group_and_machine(self):
        self.assertEqual(self.check(model_load("35B",2048),available=int(5.5*GIB)),"normal")
        with self.assertRaises(Wait):
            self.check(model_load("35B",2049),available=int(5.5*GIB))
        with self.assertRaises(Wait):
            self.check(model_load("4B",8192),group=GIB//2)
        with self.assertRaises(Wait):
            self.check(model_load("4B",2048),available=int(6.5*GIB))

    def test_electricity_and_return(self):
        for cond in ({"idle":599},{"ac":False},{"thermal":2},{"pressure":2},{"pressure":4}):
            with self.subTest(cond), self.assertRaises(Wait):
                self.g.check(sample(**cond),Load(4,"deep"))

    def test_swap_window(self):
        with self.assertRaises(Wait):
            self.check(Load(1,"edit"),swap=356*MIB)
        self.assertIsNone(self.g.normal_since)
        with self.assertRaises(Wait):
            self.g.check(self.g.observe(sample(125,swap=356*MIB)),Load(1,"edit"),starting=True)

    def test_disk_policy(self):
        self.assertEqual(disk_policy(sample(),Load(.1,"light",160*MIB,True),900*MIB),"skip_optional")
        self.assertEqual(disk_policy(sample(),Load(.1,"light",160*MIB),900*MIB),"mandatory_overage")
        self.assertEqual(disk_policy(sample(),Load(1,"edit",8*MIB,True,True),760*MIB),"skip_optional")
        with self.assertRaises(Wait):
            disk_policy(sample(disk=240*GIB),Load(.1,"light",1),0)

    def test_denial_vs_cache(self):
        self.assertTrue(cold_denial(1,"guarded cache froze at 0 expert slots"))
        self.assertFalse(cold_denial(0,"guarded cache froze at 321 expert slots"))
        self.assertFalse(cold_denial(1,"guarded cache froze at 321 expert slots"))


class TestBoard(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.at=1000.
        self.b=self.connect()
        self.p=self.b.create({"locks":["brand"]})

    def connect(self):
        board=Board(self.root,clock=lambda:self.at,lock_path=self.root/"test.lock")
        self.addCleanup(board.close)
        return board

    def test_dedup_order_dependency(self):
        b=self.b
        p=self.p
        other=b.create({"brand":"b"})
        first=b.enqueue(p,1,"index",{})
        self.assertEqual(first,b.enqueue(p,1,"index",{}))
        second=b.enqueue(p,1,"index",{"part":2})
        third=b.enqueue(other,1,"index",{})
        priority=b.enqueue(p,1,"audit",{},parents=[second])
        last=b.enqueue(other,1,"research",{})
        with b.machine():
            for k in [first,third,second,priority,last]:
                t=b.claim()
                self.assertEqual(t["id"],k)
                b.start(t)
                b.finish(t,{})
                self.at+=1

    def test_revocation(self):
        b=self.b
        k=b.enqueue(self.p,1,"export",{})
        with b.machine():
            t=b.claim()
            b.start(t)
            self.connect().revise(self.p,1,{"price":"new"})
            with self.assertRaises(Refused):
                b.finish(t,{"accepted":True})
            self.assertEqual(b.task(k)["state"],"revoked")
            with self.assertRaises(Refused):
                b.enqueue(self.p,2,"audit",{},parents=[k])

    def test_machine_mutex_and_recovery(self):
        b=self.b
        other=self.connect()
        k=b.enqueue(self.p,1,"export",{})
        with b.machine():
            t=b.claim()
            b.start(t,1000)
            with self.assertRaises(Wait),other.machine():
                self.fail("overlap")
        with other.machine():
            u=other.claim()
            self.assertEqual(u["id"],k)
            self.assertNotEqual(u["token"],t["token"])
            self.assertEqual(other.project(self.p)["aux"],1000)
            with self.assertRaises(Refused):
                other.finish(t,{})
            other.start(u)
            other.finish(u,{},aux=300)
        self.assertEqual(self.connect().project(self.p)["aux"],1300)

    def test_wait_for_unconfirmed_process_group_before_reusing_lease(self):
        from unittest.mock import patch
        b=self.b
        b.lock_path.write_text("43210")
        with patch("camap.board.os.killpg",side_effect=PermissionError):
            with self.assertRaises(Wait) as caught,b.machine():
                self.fail("Unknown process cannot lose the lease")
            self.assertEqual(caught.exception.state,"wait_turn")
        self.assertEqual(b.lock_path.read_text(),"43210")
        with patch("camap.board.os.killpg",side_effect=ProcessLookupError),b.machine():
            self.assertEqual(b.lock_path.read_text(),"")

    def test_expired_worker(self):
        self.b.enqueue(self.p,1,"index",{})
        with self.b.machine():
            t=self.b.claim(ttl=5)
            self.at+=6
            with self.assertRaises(Refused):
                self.b.start(t)

    def test_ram_denial_backoff(self):
        b=self.b
        key=b.enqueue(self.p,1,"direct",{})
        with b.machine():
            for delay in (15,60,0):
                t=b.claim()
                self.assertEqual(t["id"],key)
                b.start(t)
                b.finish(t,{},state="wait_ram",reason="hebrus_admission")
                self.assertIsNone(b.claim())
                self.at+=delay
            self.at+=3600
            self.assertIsNone(b.claim())
            b.pause(self.p,False)
            self.assertEqual(b.claim()["id"],key)

    def test_repair_bounds(self):
        b=self.b
        def take(cause,layout=False):
            b.allow_repair(self.p,1,"A",cause,layout=layout)
        take("sync",True)
        with self.assertRaises(Refused):take("story",True)
        take("sync")
        with self.assertRaises(Refused):take("sync")
        take("brand")
        take("mix")
        with self.assertRaises(Refused):take("other")

    def test_one_foreground_process_is_revoked(self):
        tmp=self.root
        b=self.b
        parent=self.p
        key=b.enqueue(parent,1,"measure",{})
        class Meter:
            def sample(self,pids):return sample(time.monotonic())
            def usage(self,pid):return [0,0,0]
        def handler(t,brief,payload,path):
            return (Job([sys.executable,"-c","import time; time.sleep(12)"],Load(.1,"light")),
                    lambda x:{})
        def emergency():
            control=Board(tmp,lock_path=tmp/"test.lock")
            control.pause(parent)
            control.close()
        breaker=threading.Timer(.15,emergency)
        breaker.start()
        now=time.monotonic()
        r=Worker(b,foreground=True,mac=Meter()).tick(handler)
        breaker.join()
        self.assertEqual(r["state"],"discarded")
        self.assertLess(time.monotonic()-now,5)
        self.assertEqual(b.task(key)["state"],"paused")
        self.assertIsNone(b.task(key)["outcome"])
