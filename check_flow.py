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
with patch.object(gi,'require_foreign'),patch.object(gi,'require_version'),patch.object(repo,'Adw',adw,create=True),patch.object(repo,'Gtk',MagicMock(),create=True),patch.object(repo,'Gdk',MagicMock(),create=True):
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
a.history_mode()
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
a.close_window()
print('demo workflow passed')
