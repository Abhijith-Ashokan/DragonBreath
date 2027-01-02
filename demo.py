"""Simulated EC for the offline UI and tests. No device file is used."""
import math
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import controller as core

class Dummy:
    def __init__(self):
        self.mem=bytearray(256)
        self.record=None
        self.log=[]
        for a,b in [(0xa0,core.FW),(0x6a,core.CPU_T),(0x82,core.GPU_T),(0x72,core.CPU),
                    (0x8a,core.GPU),(0xf4,[core.AUTO]),(0x98,[6]),(0x68,[41]),(0x80,[38]),
                    (0x7a,core.hardware.CPU_MARGINS),(0x92,core.hardware.GPU_MARGINS)]:
            self.mem[a:a+len(b)]=bytes(b)
    def get(self,a,n=1):
        return bytes(self.mem[a:a+n])
    def put(self,a,v):
        self.log.append((a,v))
        self.mem[a]=v
    def put_margin(self,restoring):
        self.put(0x7a,10 if restoring else 7)
    def verify_gate(self):
        pass
    def saved(self):
        return self.record
    def save(self,data):
        self.record=data
    def rpm(self,a,r):
        self.mem[a:a+2]=(int(478000/r) if r else 0).to_bytes(2,'big')

class Sim(Dummy):
    def put(self,a,v):
        if a==core.MODE and v==core.ADV:
            self.start=time.monotonic()
        super().put(a,v)

    def get(self,a,n=1):
        t=time.monotonic()
        boost=self.mem[0x98]&128
        auto=self.mem[0xf4]==core.AUTO
        if (not auto and self.record and self.record['kind']=='apply'
                and self.record.get('policy')=='quiet-stop'):
            # Model the EC stepping to 40% on its own for a brief burst.
            age = (t-self.start) % 160
            if 1 <= age < 3:
                self.mem[0x68] = 48  # A short mild rise should leave Quiet at rest.
            else:
                self.mem[0x68] = 52 if 5 <= age < 6.5 or 78 <= age < 86 else 36
        elif self.record and (self.record['kind']=='calibrate' or self.record.get('policy')=='quiet-stop'):
            self.mem[0x68]=round(39+2*math.sin(t/6))
        elif auto:
            self.mem[0x68]=round(41+3*math.sin(t/6))
        else:
            age=(t-self.start)%200
            self.mem[0x68]=60 if 10<=age<16 else 52 if 5<=age<22 else round(39+2*math.sin(t/6))
        self.mem[0x80]=round(39+2*math.cos(t/9))
        speed=self.mem[0x72+sum(self.mem[0x68]>b for b in core.CPU_T)]
        if auto:
            speed=40 if self.mem[0x68]>41 else 0
        self.mem[0x71] = speed
        self.mem[0x89] = self.mem[0x8a]
        self.rpm(0xcc,5850 if boost else speed*57)
        self.rpm(0xca,5680 if boost else self.mem[0x8a]*55)
        return super().get(a,n)

class SimTurbo:
    allowed = True

    def enabled(self):
        return self.allowed

    def set_enabled(self, enabled):
        self.allowed = enabled

    def boot_id(self):
        return 'simulation'


if __name__=='__main__':
    core.serve(core.Controller(Sim(), turbo=SimTurbo()),True)
