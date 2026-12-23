#!/usr/bin/python3 -I
"""DragonBreath • single-model EC helper. All hardware access is confined to this file.
Installed root-owned. The GUI runs separately as the desktop user.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

FW = b"16P6EMS1.104"
CPU_T, GPU_T = (50,57,64,71,78,85), (55,60,65,70,75,80)
CPU, GPU = (0,40,47,54,61,68,75), (0,53,59,65,71,77,83)
AUTO, ADV = 0x0c, 0x8c
MODE, BOOST = 0xf4, 0x98
PARAM = Path('/sys/module/ec_sys/parameters/write_support')
DEVICE = '/sys/kernel/debug/ec/ec0/io'
STATE = Path('/var/lib/gl63-fans')
# Only these bytes may ever be changed. Preserve all unrelated boost flags.
ALLOW = {MODE, BOOST, *range(0x72,0x79), *range(0x8a,0x91)}
clock = lambda: time.clock_gettime(time.CLOCK_BOOTTIME)

def check(condition, msg):
    if not condition:
        raise ValueError(msg)

def check_machine():
    for key, expected in [('product_name','GL63 8RC'),('board_name','MS-16P6')]:
        check((Path('/sys/class/dmi/id')/key).read_text().strip()==expected,
              'This edition requires the MSI GL63 8RC, board MS-16P6.')

def curves(cpu,gpu):
    for seq,floor in ((cpu,CPU),(gpu,GPU)):
        check(type(seq) in (tuple,list) and len(seq)==7,'Seven points required.')
        check(all(type(a) is int and b<=a<=100 for a,b in zip(seq,floor)),
              'Keep every point at or above the stored profile and at most 100%.')
        check(seq[0]==0 or seq[0]>=floor[1], 'Idle must be off or at least the first running step.')
        check(list(seq)==sorted(seq),'Fan speeds must rise or stay level.')
    return tuple(cpu),tuple(gpu)

class Hardware:
    def __init__(self):
        check_machine()
        os.umask(0o077)
        STATE.mkdir(mode=0o700,exist_ok=True)
        self.lock=(STATE/'lock').open('a')
        try:
            fcntl.flock(self.lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another DragonBreath session is running. Close it first.')
        if not PARAM.exists():
            subprocess.run(['/usr/sbin/modprobe','ec_sys','write_support=0'],
                           check=True,timeout=8,stdin=subprocess.DEVNULL)
        self.fd=os.open(DEVICE,os.O_RDONLY)
        self.marker=STATE/'restore.json'

    def get(self,addr,n=1):
        data=os.pread(self.fd,n,addr)
        check(len(data)==n,'Incomplete controller read.')
        return data

    def saved(self):
        if self.marker.exists():
            return json.loads(self.marker.read_text())
        return None

    def save(self,data):
        if data is None:
            self.marker.unlink(missing_ok=True)
            return
        temp=self.marker.with_suffix('.tmp')
        with temp.open('w') as f:
            json.dump(data,f)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(self.marker)
        d=os.open(STATE,os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)

    def put(self,addr,value):
        check(addr in ALLOW,'Address denied.')
        # Temporarily open the kernel write gate for this single byte.
        # An existing read-only debugfs node requires root DAC override.
        check(PARAM.read_text().strip()=='N','ec_sys writes already enabled elsewhere. Stop other EC tools.')
        try:
            PARAM.write_text('1')
            fd=os.open(DEVICE,os.O_WRONLY)
            try:
                check(os.pwrite(fd,bytes([value]),addr)==1,'Incomplete controller write.')
            finally:
                os.close(fd)
        finally:
            PARAM.write_text('0')
        check(PARAM.read_text().strip()=='N','Could not disable EC writes.')
        check(self.get(addr)==bytes([value]),'Controller did not confirm the change.')

class Controller:
    def __init__(self,io,now=clock):
        self.io=io
        self.now=now
        self.active=None
        self.approved=None
        self.changed=False
        self.notice=''
        self.verify()
        self.pending=io.saved() is not None
        if self.pending:
            self.notice='Interrupted session. Use Restore original before testing.'

    def val(self,addr):
        return self.io.get(addr)[0]

    def verify(self):
        check(self.io.get(0xa0,12)==FW,'EC firmware must be 16P6EMS1.104.')
        check(tuple(self.io.get(0x6a,6))==CPU_T and tuple(self.io.get(0x82,6))==GPU_T,
              'Temperature thresholds differ from the GL63 profile.')

    def tables(self):
        return tuple(self.io.get(0x72,7)),tuple(self.io.get(0x8a,7))

    def readings(self):
        def rpm(addr):
            ticks=int.from_bytes(self.io.get(addr,2),'big')
            return 478000//ticks if ticks else 0
        return dict(cpu=self.val(0x68),gpu=self.val(0x80),cr=rpm(0xcc),gr=rpm(0xca),
                    mode=self.val(MODE),boost=bool(self.val(BOOST)&128))

    def setbyte(self,a,v):
        if self.val(a)!=v:
            self.io.put(a,v)

    def program(self,seq):
        for base,vals in zip((0x72,0x8a),seq):
            for i,v in enumerate(vals):
                self.setbyte(base+i,v)

    def restore(self):
        data=self.io.saved()
        self.active=None
        self.pending=data is not None
        if not data:
            check(not self.changed,'Lost recovery record. Check cooling.')
            self.notice='No DragonBreath changes to restore.'
            return
        self.verify()
        if data['kind']=='boost':
            # Only clear the bit DragonBreath set. Preserve other controller flags.
            self.setbyte(BOOST,self.val(BOOST)&127)
            check(not self.val(BOOST)&128,'Boost still active.')
        else:
            intended=curves(data['cpu'],data['gpu'])
            check(self.val(MODE) in (AUTO,ADV),'Unexpected fan mode. External changes detected.')
            self.setbyte(MODE,AUTO)
            check(self.val(MODE)==AUTO,'Automatic mode not confirmed.')
            for row,a,b in zip(self.tables(),(CPU,GPU),intended):
                check(all(x in (y,z) for x,y,z in zip(row,a,b)),
                      'Automatic selected. External curve change detected. Check settings.')
            self.program((CPU,GPU))
            check(self.tables()==(CPU,GPU) and self.val(MODE)==AUTO,'Restore verification failed.')
        self.io.save(None)
        self.changed=self.pending=False
        self.notice='Original settings restored and verified.'

    def start(self,cmd):
        check(not self.active and not self.pending,'Restore original first.')
        self.verify()
        s=self.readings()
        check(self.tables()==(CPU,GPU) and s['mode']==AUTO and not s['boost'],
              'Start in Automatic with original curves and Cooler Boost off.')
        check(10<=s['cpu']<70 and 10<=s['gpu']<65,'Start while both chips are cool and reporting valid temperatures.')
        action=cmd['op']
        if action=='boost':
            seq=(CPU,GPU)
        else:
            seq=curves(cmd['cpu'],cmd['gpu'])
            if action=='apply':
                check(seq==self.approved,'Test this exact curve first.')
            else:
                self.approved=None
        self.io.save(dict(kind=action,cpu=seq[0],gpu=seq[1]))
        self.changed=True
        self.pending=True
        try:
            if action=='boost':
                self.setbyte(BOOST,self.val(BOOST)|128)
            else:
                self.program(seq)
                check(self.tables()==seq,'Curve readback failed.')
                self.setbyte(MODE,ADV)
            self.active=action
            self.seq=seq
            self.t0=self.now()
            self.last=[self.t0,self.t0]
            self.pending=False
            self.notice=''
        except Exception:
            self.restore()
            raise

    def tick(self):
        s=self.readings()
        action=self.active
        elapsed=self.now()-self.t0 if action else 0
        limit={'test':30,'boost':60}.get(action)
        if action:
            cause=''
            if action=='boost':
                if not s['boost']:
                    cause='Boost switched off.'
            elif s['mode']!=ADV or s['boost']:
                cause='Fan mode changed externally.'
            if not (10<=s['cpu']<80 and 10<=s['gpu']<75):
                cause='Temperature guard triggered.'
            for i,(temp,rpm,threshold) in enumerate(((s['cpu'],s['cr'],50),(s['gpu'],s['gr'],55))):
                expected=action=='boost' or self.seq[i][0] or temp>threshold
                if not expected or 400<=rpm<=12000:
                    self.last[i]=self.now()
                elif self.now()-self.last[i]>=8:
                    cause='Expected fan speed missing or implausible.'
            if cause or (limit and elapsed>=limit):
                candidate=self.seq
                self.restore()
                if cause:
                    self.approved=None
                    self.notice=cause+' '+self.notice
                elif action=='test':
                    self.approved=candidate
                    self.notice='Trial complete. Automatic restored. Check the readings before applying.'
                s=self.readings()
        s.update(active=self.active or '',remaining=max(0,int(limit-elapsed+0.99)) if limit and self.active else 0,
                 pending=self.pending,notice=self.notice,approved=self.approved,
                 original=self.tables()==(CPU,GPU) if not self.active else False)
        return s

    def request(self,cmd,control):
        op=cmd['op']
        if op!='read':
            check(control,'Read-only session.')
            if op=='restore':
                self.restore()
            elif op in ('test','boost','apply'):
                self.start(cmd)
            else:
                raise ValueError('Unknown command.')
        return self.tick()

def serve(c,control):
    # The GUI polls. Never hold a custom mode if its pipe closes or it stalls.
    os.set_blocking(1,False)
    last=clock()
    buf=b''
    try:
        while True:
            if not select.select([0],[],[],4)[0] or clock()-last>5:
                return
            data=os.read(0,1024)
            if not data:
                return
            buf+=data
            check(len(buf)<=2048,'Too much input.')
            while b'\n' in buf:
                raw,buf=buf.split(b'\n',1)
                check(clock()-last<=5,'GUI timed out.')
                last=clock()
                try:
                    cmd=json.loads(raw)
                    if cmd['op']=='monitor':
                        # One-way privilege reduction. Only undo this session's changes.
                        if c.changed:
                            c.restore()
                        check(not c.pending, 'Resolve the interrupted session before hiding.')
                        control=False
                        c.approved=None
                        c.notice=''
                        result=c.tick()
                        result['monitor_ready']=True
                    else:
                        result=c.request(cmd,control)
                except (ValueError,TypeError,KeyError) as err:
                    if c.changed:
                        c.restore()
                    result=c.tick()
                    result['notice']=str(err)
                msg=json.dumps(result).encode()+b'\n'
                check(os.write(1,msg)==len(msg),'GUI unavailable.')
    finally:
        if c.changed:
            c.restore()

def main(arg):
    check(arg in ('monitor','control','restore'),'Choose monitor, control or restore.')
    check(os.geteuid()==0,'Use the desktop launcher.')
    # Raise outside critical EC operations by setting a shutdown flag via stdin EOF.
    def stop(*unused):
        with contextlib.suppress(OSError):
            os.close(0)
    for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):
        signal.signal(sig,stop)
    c=Controller(Hardware())
    if arg=='restore':
        c.restore()
        print(c.notice)
    else:
        serve(c,arg=='control')

if __name__=='__main__':
    try:
        main(sys.argv[1] if len(sys.argv)==2 else '')
    except Exception as e:
        print(str(e),file=sys.stderr)
        sys.exit(1)
