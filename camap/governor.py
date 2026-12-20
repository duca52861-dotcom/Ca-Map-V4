"""Mac telemetry and testable admission/interrupt rules. No global OS changes."""
from __future__ import annotations

import ctypes as C
from collections import deque
from dataclasses import dataclass, asdict
import os
import re
import shutil
import subprocess as sp
import time

from .common import GIB, MIB, Wait


@dataclass(frozen=True)
class Sample:
    at: float
    available: int
    group: int
    swap: int
    pressure: int
    thermal: int
    ac: bool
    idle: float
    disk: int


@dataclass(frozen=True)
class Load:
    gib: float
    mode: str
    write: int = 0
    optional: bool = False
    bulk: bool = False
    research: bool = False

    @property
    def ceiling(self):
        return int({"idle": .5, "light": 1.5, "edit": 6, "deep": 8}[self.mode] * GIB)


def model_load(model, input_tokens):
    if input_tokens <= 0 or input_tokens > 8192:
        raise ValueError("Tách yêu cầu dài trước khi xét RAM")
    if model == "35B":
        return Load(4.0 if input_tokens <= 2048 else 4.5, "deep")
    if model == "4B":
        return Load(5.1 if input_tokens <= 2048 else 5.7, "edit")
    raise ValueError("Không có số đo cho model")


def disk_policy(s, load, used):
    remaining = s.disk - load.write - 240*GIB
    if remaining < 0:
        raise Wait(f"Cần thêm {-remaining} byte để giữ dự phòng", "wait_disk")
    total = used + load.write
    if total >= 768*MIB and (load.bulk or load.research):
        return "skip_optional"
    if total >= GIB:
        return "skip_optional" if load.optional else "mandatory_overage"
    return "minimal" if total >= 768*MIB else "normal"


class Governor:
    def __init__(self):
        self.samples = deque(maxlen=512)
        self.normal_since = None

    def observe(self, s):
        if self.samples and s.at < self.samples[-1].at:
            raise ValueError("non-monotonic telemetry")
        if self.samples and s.at - self.samples[-1].at > 2.5:
            self.normal_since = None
        self.samples.append(s)
        while self.samples and self.samples[0].at < s.at-60:
            self.samples.popleft()
        if s.pressure != 1 or s.thermal not in (0,1) or self.swap_growth(s) >= 256*MIB:
            self.normal_since = None
        elif self.normal_since is None:
            self.normal_since = s.at
        return s

    def swap_growth(self, s):
        return s.swap-min((x.swap for x in self.samples), default=s.swap)

    def check(self, s, load, *, starting=False, foreground=False, background=False, used=0):
        # Foreground is an explicit one-shot command. Never bypass memory,
        # power, thermal, swap, disk or lease limits.
        if s.pressure != 1 or s.thermal not in (0,1) or self.swap_growth(s)>=256*MIB:
            raise Wait("Áp lực RAM, swap hoặc nhiệt độ", retry=60)
        if s.group >= load.ceiling:
            raise Wait("Đã chạm trần cả nhóm", retry=60)
        if load.mode in ("edit","deep"):
            if not s.ac:
                raise Wait("Chờ cắm điện", "wait_idle", retry=15)
            if (load.research or not foreground) and s.idle < (600 if load.mode=="deep" else 180):
                raise Wait("Đang dùng máy", "wait_idle", retry=15)
            if starting and (self.normal_since is None or s.at-self.normal_since < 60):
                raise Wait("Chưa đủ 60 giây ổn định", "wait_idle", retry=max(1,60-(s.at-self.normal_since)) if self.normal_since is not None else 60)
        elif load.mode=="light" and not (background or foreground):
            raise Wait("Chưa bật chạy nhẹ", "wait_idle")
        if starting:
            if s.available < (load.gib+1.5)*GIB or s.group + load.gib*GIB > load.ceiling:
                raise Wait(f"Cần {load.gib+1.5:g} GiB RAM khả dụng, gồm 1,5 GiB dự phòng, và đủ trần nhóm", retry=15)
            return disk_policy(s,load,used)
        if s.disk < 240*GIB:
            raise Wait("Chạm dự phòng SSD", "wait_disk")


class Mac:
    """Host VM counters and task footprints in bytes, monotonic timestamps."""
    def __init__(self, root):
        self.root = root
        self.lib = C.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        self.host = self.lib.mach_host_self()
        self.pagesize = os.sysconf("SC_PAGE_SIZE")
        self.quartz = C.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        self.idle = self.quartz.CGEventSourceSecondsSinceLastEventType
        self.idle.argtypes = [C.c_int, C.c_uint32]
        self.idle.restype = C.c_double
        self.foundation = C.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        self.objc = C.CDLL("/usr/lib/libobjc.A.dylib")
        ptr = C.c_void_p
        for name in ("objc_getClass", "sel_registerName"):
            fn = getattr(self.objc,name)
            fn.restype = ptr
            fn.argtypes = [C.c_char_p]
        self.objc.objc_msgSend.argtypes = [ptr,ptr]
        self.objc.objc_msgSend.restype = ptr
        self.info = self.objc.objc_msgSend(self.objc.objc_getClass(b"NSProcessInfo"),
                                            self.objc.sel_registerName(b"processInfo"))
        self.thermal_sel = self.objc.sel_registerName(b"thermalState")
        self.vm_size = self.sysctl("hw.memsize", C.c_uint64).value
        self.ac = False
        self.last_power = -100

    def sysctl(self,key,typ):
        val = typ()
        length = C.c_size_t(C.sizeof(val))
        if self.lib.sysctlbyname(key.encode(),C.byref(val),C.byref(length),None,0):
            raise OSError(C.get_errno(), key)
        return val

    def usage(self,pid):
        data = (C.c_uint64*64)()
        if self.lib.proc_pid_rusage(pid,2,C.byref(data)) != 0:
            return (0,0,0)
        return data[9],data[18],data[19]

    def sample(self, pids=()):
        now=time.monotonic()
        if now-self.last_power>=1:
            power=sp.check_output(["/usr/bin/pmset","-g","batt"],timeout=2)
            self.ac = b"AC Power" in power.splitlines()[0]
            self.last_power=now
        vm = (C.c_uint32*38)()
        n=C.c_uint32(38)
        if self.lib.host_statistics64(self.host,4,C.byref(vm),C.byref(n)) or n.value<36:
            raise OSError("Không đọc được bộ nhớ Mac")
        # Speculative pages already included in free. No double-counting of purgeable pages.
        available = max(0, self.vm_size - (vm[3]+vm[32]+vm[35])*self.pagesize)
        group = sum(self.usage(pid)[0] for pid in {os.getpid(),*pids})
        pressure=self.sysctl("kern.memorystatus_vm_pressure_level",C.c_int).value
        swap=self.sysctl("vm.swapusage",C.c_uint64*4)[2]
        if not self.info or not self.thermal_sel:
            raise OSError("Chưa đọc được nhiệt độ")
        thermal=self.objc.objc_msgSend(self.info,self.thermal_sel) or 0
        idle=self.idle(1,0xffffffff)
        return Sample(now,available,group,swap,pressure,thermal,self.ac,idle,shutil.disk_usage(self.root).free)


def process_group(pgid):
    lines=sp.check_output(["/bin/ps","-ax","-o","pid=,pgid="],timeout=2,text=True).splitlines()
    return {int(pair[0]) for row in lines if len(pair:=row.split())==2 and pair[1]==str(pgid)}


def cold_denial(code, stderr):
    return bool(code and re.search(r"guarded cache froze at 0 expert slots|slab admission decision=deny .*current_cache=0\.00 GiB",stderr))
