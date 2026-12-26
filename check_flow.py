# Execute UI state logic without display using a fake widget surface, real GLib event loop, pipes and EC simulator.
from unittest.mock import MagicMock,patch
import gi,sys,time
gi.require_version("Gio","2.0")
from gi.repository import GLib,Gio
import gi.repository as repo
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
class App:
    def add_action(self,*args): pass
    def set_accels_for_action(self,*args): pass
    def __init__(self,**kw): pass
adw=MagicMock()
adw.Application=App
with patch.object(gi,'require_foreign'), patch.object(gi,'require_version'), \
     patch.object(repo,'Adw',adw,create=True), patch.object(repo,'Gtk',MagicMock(),create=True), \
     patch.object(repo,'Gdk',MagicMock(),create=True), patch.object(repo,'Pango',MagicMock(),create=True):
    import dragonbreath as g
a=g.DragonBreath(True)
a.do_activate()
def wait(f,t=4):
    deadline=time.monotonic()+t
    while not f():
        GLib.MainContext.default().iteration(False)
        time.sleep(.02)
        assert time.monotonic()<deadline,repr(a.sample)
wait(lambda:a.sample)
assert a.temps[0] and a.temps[1]
assert a.policy()=='quiet-stop' and a.trial_label()=='Test 2 min'
assert not a.sample['active'] and a.sample['original']
a.history_mode()
if '--spike' in sys.argv:
    a.command('apply')
    wait(lambda:a.sample.get('quiet_floor')==0)
    wait(lambda:a.sample['cpu']==48,4)
    assert a.sample['quiet_floor']==0 and 'start in' in a.sample['quiet_reason']
    wait(lambda:a.sample['cpu']==36,4)
    assert a.sample['quiet_floor']==0 and a.runs.current.fan.starts==0
    wait(lambda:a.sample['cpu']==52,5)
    assert a.sample['quiet_floor']==31 and a.sample['cr']>2200
    wait(lambda:a.sample['cpu']==36,4)
    assert a.sample['quiet_floor']==31 and 1600<a.sample['cr']<2100
    wait(lambda:a.sample['quiet_floor']==0,70)
    wait(lambda:a.sample['quiet_floor']==40,25)
    wait(lambda:a.sample['cpu']==36,12)
    assert a.sample['quiet_floor']==40 and 'Hold' in a.sample['quiet_reason']
    wait(lambda:a.sample['quiet_floor']==31,35)
    a.command('restore')
    wait(lambda:a.sample['original'])
    assert any(row[1]==52 and row[3]>2200 and row[6]==31 for row in a.runs.completed[0].trace)
    assert all(row[2] is None for row in a.runs.completed[0].trace)
    a.close_window()
    run = a.runs.completed[0]
    assert run.checked_fan.starts == 2 and run.diagnostics.possible == 0
    assert any(row.cpu==52 and row.cpu_pct==40 and row.minimum==31 for row in run.diagnostics.rows())
    assert 'Quiet request (hot)' in run.diagnostics.event_text()
    from desktop.diagnostics import csv_text
    assert 'cpu_checked_rpm' in csv_text(run)
    stats = run.fan
    assert stats.starts == stats.hot == 2 and stats.early == 0, stats
    assert stats.high_ms > stats.above_low_ms > 0 and stats.low_ms > 0
    assert stats.peak > 2200 and stats.stopped_ms > 0
    print('Brief spike, fan stop, sustained heat, stats and trace passed', stats.details())
    sys.exit(0)
if '--calibrate' in sys.argv:
    a.command('calibrate')
    wait(lambda:a.sample['active']=='calibrate')
    assert a.sample['calibration']['speed']==40
    wait(lambda:not a.sample['active'],140)
    result=a.sample['calibration']['rows']
    assert [row['speed'] for row in result]==list(g.core.CAL_STEPS),repr(a.sample)
    assert a.sample['original'] and not a.sample['approved']
    a.dismiss_calibration()
    a.close_window()
    print('Calibration workflow passed',result)
    sys.exit(0)
if '--fan-stop' in sys.argv:
    assert a.policy()=='quiet-stop'
    a.command('test')
    wait(lambda:a.sample.get('quiet_floor')==0)
    wait(lambda:a.sample.get('quiet_floor')==31,8)
    wait(lambda:a.sample.get('quiet_floor')==0,75)
    wait(lambda:a.sample['approved'],65)
    assert a.sample['approved_policy']=='quiet-stop' and a.sample['original']
    print(a.sample['notice'],flush=True)
    a.command('apply')
    wait(lambda:a.sample['active']=='apply')
    assert a.sample['quiet_floor']==0
    assert a.runs.completed[0].ranges['cr'][0]==0 and a.runs.completed[0].ranges['cr'][1]>1600
    assert a.runs.completed[0].samples>60
    assert a.runs.current.ranges['cr']==[0,0] and a.runs.current.kind=='apply'
    a.show_runs()
    a.command('restore')
    wait(lambda:a.sample['original'])
    assert [r.kind for r in a.runs.completed]==['apply','test']
    assert a.runs.completed[0].profile=='Quiet · Fan stop'
    a.close_window()
    print('Quiet fan stop workflow passed')
    sys.exit(0)
if '--quiet' in sys.argv:
    a.stop_toggle.get_active.return_value=False
    a.stop_changed(a.stop_toggle)
    assert a.policy()=='quiet'
    a.command('test')
    wait(lambda:a.sample.get('quiet_floor')==40)
    wait(lambda:a.sample.get('quiet_floor')==47,20)
    assert a.display_row(0)[:3]==(47,47,47)
    wait(lambda:a.sample['cpu']<=46,16)
    assert a.sample['quiet_floor']==47 and '≤46' in a.sample['quiet_reason']
    wait(lambda:a.sample.get('quiet_floor')==31,9)
    assert a.display_row(0)[0]==31
    wait(lambda:a.sample['approved'],70)
    assert a.sample['approved_policy']=='quiet' and a.sample['original']
    assert a.runs.completed[0].ranges['cpu'][1]==60 and a.runs.completed[0].samples>60
    a.command('apply')
    wait(lambda:a.sample['active']=='apply')
    a.command('restore')
    wait(lambda:a.sample['original'])
    a.close_window()
    print('Quiet workflow passed')
    sys.exit(0)
a.preset('Steady')
a.prefs.save('Focus',a.values)
assert a.prefs.load()['Focus']==a.values
a.prefs.remove('Focus')
a.profiles()
a.tray_status(True)
a.minimize()
a.win.set_visible.assert_not_called()
a.tray_status(False)
assert a.values[0][0]==40
a.command('test')
wait(lambda:a.sample['active']=='test')
wait(lambda:a.sample['approved'],35)
a.command('apply')
wait(lambda:a.sample['active']=='apply')
a.command('restore')
wait(lambda:a.sample['active']=='')
a.command('boost')
wait(lambda:a.sample['active']=='boost')
a.command('restore')
wait(lambda:a.sample['active']=='')
assert [r.kind for r in a.runs.completed]==['boost','apply','test']
assert a.runs.completed[-1].profile=='Steady'
a.close_window()
print('demo workflow passed')
