#!/usr/bin/python3 -I
"""DragonBreath • single-model EC helper. All hardware access is confined to this file.
Installed root-owned. The GUI runs separately as the desktop user.
"""
import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import select
import signal
import statistics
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

QUIET_TRIAL = 180
MIN_RUN, COOL_TIME, DOWN_DELAY = 120, 60, 30
COOL_BELOW = 43

def quiet_curve(floor):
    # Raise low steps only. The EC retains its full response to increasing heat.
    return tuple(max(v, floor) for v in CPU)

class QuietPolicy:
    """CPU-only hysteresis. Inputs are elapsed-clock seconds, degrees and RPM."""
    def __init__(self, trial=False):
        self.running = trial
        self.started = self.cool_since = self.coasting = None
        self.deadlines = {}
        self.floor = 0
        self.reason = ''

    def update(self, temp, rpm, now):
        rotating = 400 <= rpm <= 12000
        # A slowing rotor after release is not a fresh fan start.
        if self.coasting is not None:
            if rpm == 0 or rpm >= self.coasting + 300:
                self.coasting = None
            else:
                self.coasting = min(rpm, self.coasting)
        if temp > CPU_T[0] or (rotating and self.coasting is None):
            self.running = True
            self.coasting = None
        if not self.running:
            self.reason = 'Fan stop allowed'
            return 0

        if rotating and self.started is None:
            self.started = now
        if temp >= COOL_BELOW:
            self.cool_since = None
        elif self.cool_since is None:
            self.cool_since = now

        # Each higher step has its own continuous time below its breakpoint.
        self.floor = CPU[1]
        for threshold, speed in zip(CPU_T[1:], CPU[2:]):
            if temp > threshold:
                self.deadlines[speed] = None
            elif speed in self.deadlines:
                if self.deadlines[speed] is None:
                    self.deadlines[speed] = now + DOWN_DELAY
                if now >= self.deadlines[speed]:
                    del self.deadlines[speed]
            if speed in self.deadlines:
                self.floor = speed

        if not rotating:
            self.reason = 'Waiting for CPU rotation'
        elif self.floor > CPU[1]:
            end = self.deadlines[self.floor]
            self.reason = 'Cooling' if end is None else f'Step held for {math.ceil(end-now)} s more'
        elif now < self.started + MIN_RUN:
            self.reason = f'Minimum run · {math.ceil(self.started+MIN_RUN-now)} s left'
        elif self.cool_since is None:
            self.reason = f'Waiting for CPU below {COOL_BELOW} °C'
        elif now < self.cool_since + COOL_TIME:
            self.reason = f'Cool-down · {math.ceil(self.cool_since+COOL_TIME-now)} s left'
        else:
            self.running = False
            self.started = self.cool_since = None
            self.coasting = rpm if rpm else None
            self.floor = 0
            self.reason = 'Fan stop allowed'
        return self.floor

# Only the supervised calibration can request intermediate idle speeds.
# A successful run measures sustained rotation, never cold-start ability.
CAL_STEPS = (40, 37, 34, 31, 28, 25)
CAL_STEP_SECONDS = 20
CAL_SETTLE = 12

def calibration_curve(speed):
    check(type(speed) is int and speed in CAL_STEPS, 'Invalid calibration step.')
    return ((speed,)+CPU[1:], GPU)


class Calibration:
    def __init__(self,now):
        self.started=self.last=self.step_start=now
        self.rows=[]
        self.samples=[]
        self.spinning=False
        self.speed=CAL_STEPS[0]

    def observe(self,s,now):
        """Return a reason to end, or an empty string to continue."""
        age=now-self.step_start
        rpm=s['cr']
        if not (10<=s['cpu']<50 and 10<=s['gpu']<50):
            return 'Idle temperature limit reached or invalid reading.'
        if now-self.last>3 or now-self.started>=135:
            return 'Calibration timed out or readings were interrupted.'
        self.last=now
        if not self.spinning and age<6 and rpm<1200:
            return ''
        if not 1200<=rpm<=6000:
            return 'CPU fan stopped or RPM outside calibration limits.'
        self.spinning=True
        if self.rows and rpm<0.7*self.rows[-1]['rpm']:
            return 'CPU speed dropped too quickly.'
        if age<CAL_SETTLE:
            return ''
        # Avoid counting bursts of requests as independent samples.
        if not self.samples or now-self.samples[-1][0]>=0.75:
            self.samples.append((now,rpm))
        if age<CAL_STEP_SECONDS:
            return ''
        if len(self.samples)<6 or self.samples[-1][0]-self.samples[0][0]<6:
            return 'Too few independent RPM readings.'
        values=[r for _,r in self.samples]
        mid=round(statistics.median(values))
        if max(values)-min(values)>0.1*mid:
            return 'RPM did not settle.'
        if not self.rows and mid<1800:
            return 'Unexpectedly slow 40% baseline.'
        if self.rows and mid>self.rows[-1]['rpm']*1.1:
            return 'CPU speed rose unexpectedly.'
        self.rows.append(dict(speed=self.speed,rpm=mid,low=min(values),high=max(values)))
        if len(self.rows)==len(CAL_STEPS):
            return 'Calibration complete.'
        return ''

    def advance(self,now):
        self.speed=CAL_STEPS[len(self.rows)]
        self.step_start=now
        self.samples.clear()

    def status(self,now,active):
        age=max(0,now-self.step_start)
        return dict(rows=list(self.rows),speed=self.speed if active else None,
                    remaining=max(0,math.ceil(CAL_STEP_SECONDS-age)) if active else 0,
                    phase='Settling' if age<CAL_SETTLE else 'Measuring')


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
        self.approved=self.approved_policy=None
        self.quiet=None
        self.calibration=None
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
        self.active=self.quiet=None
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
            previous=(CPU,GPU)
            if data['kind']=='calibrate':
                intended=calibration_curve(data['speed'])
                if 'previous' in data:
                    previous=calibration_curve(data['previous'])
                    check(CAL_STEPS.index(data['speed'])==CAL_STEPS.index(data['previous'])+1,
                          'Invalid calibration recovery sequence.')
                else:
                    check(data['speed']==CAL_STEPS[0],'Invalid calibration baseline.')
            else:
                intended=curves(data['cpu'],data['gpu'])
            check(self.val(MODE) in (AUTO,ADV),'Unexpected fan mode. External changes detected.')
            self.setbyte(MODE,AUTO)
            check(self.val(MODE)==AUTO,'Automatic mode not confirmed.')
            if 'previous_cpu' in data and data['kind']!='calibrate':
                previous=curves(data['previous_cpu'],GPU)
                for table in (previous,intended):
                    check(table[1]==GPU and table[0][0] in CPU and table[0]==quiet_curve(table[0][0]),
                          'Unknown Quiet recovery table.')
            for row,a,b,c in zip(self.tables(),(CPU,GPU),intended,previous):
                check(all(x in (y,z,w) for x,y,z,w in zip(row,a,b,c)),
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
        policy=cmd.get('policy','fixed')
        check(policy in ('quiet','fixed'),'Unknown profile policy.')
        if action=='calibrate':
            check(set(cmd)=={'op'},'Calibration uses the built-in sequence only.')
            check(s['cpu']<45 and s['gpu']<45,'Calibration requires both chips below 45 °C.')
            self.approved=self.approved_policy=None
            seq=calibration_curve(CAL_STEPS[0])
        elif action=='boost':
            check(policy=='fixed','Boost cannot use Quiet.')
            seq=(CPU,GPU)
        else:
            seq=curves(cmd['cpu'],cmd['gpu'])
            check(policy!='quiet' or seq==(CPU,GPU),'Quiet requires the original tables.')
            if action=='apply':
                check(seq==self.approved and policy==self.approved_policy,'Test this exact profile first.')
            else:
                self.approved=self.approved_policy=None
        quiet=QuietPolicy(trial=action=='test') if policy=='quiet' else None
        effective=seq
        if quiet:
            effective=(quiet_curve(quiet.update(s['cpu'],s['cr'],self.now())),GPU)
        self.calibration=None
        if action=='calibrate':
            self.io.save(dict(kind=action,speed=CAL_STEPS[0]))
        else:
            self.io.save(dict(kind=action,cpu=effective[0],gpu=effective[1]))
        self.changed=True
        self.pending=True
        try:
            if action=='boost':
                self.setbyte(BOOST,self.val(BOOST)|128)
            else:
                self.program(effective)
                check(self.tables()==effective,'Curve readback failed.')
                self.setbyte(MODE,ADV)
            self.active=action
            self.seq=seq
            self.effective=effective
            self.quiet=quiet
            self.policy=policy
            self.t0=self.now()
            if action=='calibrate':
                self.calibration=Calibration(self.t0)
            self.last=[self.t0,self.t0]
            self.pending=False
            self.notice=''
        except Exception:
            self.restore()
            raise

    def adjust_quiet(self,s,now):
        target=quiet_curve(self.quiet.update(s['cpu'],s['cr'],now))
        old=self.effective[0]
        if target==old:
            return
        self.verify()
        check(self.val(MODE)==ADV and not self.val(BOOST)&128 and self.tables()==self.effective,
              'Controller settings changed during Quiet.')
        # Persist both sides before changing the first byte. A loss of power
        # can leave either value at any modified step, including during restore.
        self.io.save(dict(kind=self.active,previous_cpu=old,cpu=target,gpu=GPU))
        order=range(len(CPU))
        if target[0]>old[0]:
            order=reversed(order)
        for i in order:
            if old[i]!=target[i]:
                check(self.val(MODE)==ADV and not self.val(BOOST)&128,'Fan mode changed externally.')
                check(self.val(0x72+i)==old[i],'CPU curve changed externally.')
                self.io.put(0x72+i,target[i])
        check(self.tables()==(target,GPU),'Quiet curve readback failed.')
        self.effective=(target,GPU)

    def advance_calibration(self):
        cal=self.calibration
        target=calibration_curve(CAL_STEPS[len(cal.rows)])
        self.verify()
        check(self.tables()==self.effective,'Fan curve changed externally.')
        self.io.save(dict(kind='calibrate',previous=cal.speed,speed=target[0][0]))
        # Recheck after the synchronous recovery record write.
        s=self.readings()
        check(s['mode']==ADV and not s['boost'] and self.tables()==self.effective,
              'Controller settings changed during calibration.')
        check(10<=s['cpu']<50 and 10<=s['gpu']<50 and 1200<=s['cr']<=6000
              and abs(s['cr']-cal.rows[-1]['rpm'])<=0.1*cal.rows[-1]['rpm']
              and self.now()-cal.last<=3,'Idle readings changed before the next step.')
        self.io.put(0x72,target[0][0])
        check(self.tables()==target,'Calibration readback failed.')
        self.effective=target
        cal.advance(self.now())

    def calibration_tick(self,s,now):
        cal=self.calibration
        try:
            if s['mode']!=ADV or s['boost'] or self.tables()!=self.effective:
                reason='Controller settings changed externally.'
            else:
                reason=cal.observe(s,now)
            if not reason and cal.rows and cal.rows[-1]['speed']==cal.speed:
                self.advance_calibration()
        except Exception:
            self.restore()
            raise
        if reason:
            self.restore()
            if len(cal.rows)<len(CAL_STEPS):
                reason=f'Stopped at {cal.speed}%. '+reason
            self.notice=reason+' '+self.notice
            return self.readings()
        return s

    def tick(self):
        s=self.readings()
        action=self.active
        now=self.now()
        elapsed=now-self.t0 if action else 0
        limit={'test':QUIET_TRIAL if self.quiet else 30,'boost':60}.get(action)
        if action=='calibrate':
            s=self.calibration_tick(s,now)
        elif action:
            cause=''
            done=limit and elapsed>=limit
            if action=='boost':
                if not s['boost']:
                    cause='Boost switched off.'
            elif s['mode']!=ADV or s['boost']:
                cause='Fan mode changed externally.'
            elif self.tables()!=self.effective:
                cause='Fan curve changed externally.'
            if not (10<=s['cpu']<80 and 10<=s['gpu']<75):
                cause='Temperature guard triggered.'
            for i,(temp,rpm,threshold) in enumerate(((s['cpu'],s['cr'],50),(s['gpu'],s['gr'],55))):
                expected=action=='boost' or self.effective[i][0] or temp>threshold
                if not expected or 400<=rpm<=12000:
                    self.last[i]=now
                elif now-self.last[i]>=8 or done:
                    cause='Expected fan speed missing or implausible.'
            if cause or done:
                self.restore()
                if cause:
                    self.approved=self.approved_policy=None
                    self.notice=cause+' '+self.notice
                elif action=='test':
                    self.approved=self.seq
                    self.approved_policy=self.policy
                    self.notice='Trial complete. Automatic restored. Check the readings before applying.'
                s=self.readings()
            elif self.quiet:
                try:
                    self.adjust_quiet(s,now)
                except Exception:
                    self.approved=self.approved_policy=None
                    self.restore()
                    raise
        if self.calibration:
            s['calibration']=self.calibration.status(now,self.active=='calibrate')
        if self.quiet:
            s.update(quiet_floor=self.quiet.floor,quiet_reason=self.quiet.reason)
        s.update(active=self.active or '',remaining=max(0,math.ceil(limit-elapsed)) if limit and self.active else 0,
                 pending=self.pending,notice=self.notice,approved=self.approved,approved_policy=self.approved_policy,
                 original=self.tables()==(CPU,GPU) if not self.active else False)
        return s

    def request(self,cmd,control):
        op=cmd['op']
        if op!='read':
            check(control,'Read-only session.')
            if op=='restore':
                self.restore()
            elif op in ('test','boost','apply','calibrate'):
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
                        c.approved=c.approved_policy=None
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
