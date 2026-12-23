"""Close handling with stand-in GTK widgets and real helper pipes, without hardware."""
import importlib.util
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

try:
    import gi
except ImportError:
    gi=None
if gi:
    from gi.repository import GLib
    import gi.repository as repo
    class App:
        def __init__(self, **kw): pass
        def add_action(self,*args): pass
        def set_accels_for_action(self,*args): pass

    adw=MagicMock()
    adw.Application=App
    spec=importlib.util.spec_from_file_location('desktop_test', Path(__file__).with_name('dragonbreath.py'))
    gui=importlib.util.module_from_spec(spec)
    with patch.object(gi,'require_foreign'), patch.object(gi,'require_version'), \
         patch.object(repo,'Adw',adw,create=True), patch.object(repo,'Gtk',MagicMock(),create=True), \
         patch.object(repo,'Gdk',MagicMock(),create=True):
        spec.loader.exec_module(gui)


@unittest.skipUnless(gi,'Needs PyGObject')
class CloseTests(unittest.TestCase):
    def setUp(self):
        self.a=gui.DragonBreath(False)
        self.a.win=MagicMock()
        self.a.win.close.side_effect=self.a.close_window
        self.a.tray_ready=True
        self.a.tray=MagicMock()

    def test_x_keeps_monitor(self):
        a=self.a
        a.proc=MagicMock()
        self.assertTrue(a.close_window())
        a.win.set_visible.assert_called_once_with(False)
        a.proc.stdin.close.assert_not_called()
        a.tray.close.assert_not_called()
        self.assertFalse(a.closing)

    def test_direct_quit(self):
        a=self.a
        a.proc=MagicMock()
        a.quit_app()
        a.win.set_visible.assert_not_called()
        a.proc.stdin.close.assert_called_once()
        a.tray.close.assert_called_once()
        self.assertTrue(a.closing)

    def test_missing_tray(self):
        self.a.tray_ready=False
        self.assertFalse(self.a.close_window())
        self.assertTrue(self.a.closing)

    def test_failed_restore_not_hidden(self):
        a=self.a
        a.sample={'pending':True,'active':''}
        a.proc=a.message=MagicMock()
        a.control=True
        self.assertTrue(a.close_window())
        a.win.set_visible.assert_not_called()
        a.win.present.assert_called_once()

    def test_queued_data_does_not_hide(self):
        a=self.a
        a.control=True
        a.waiting=True
        a.refresh=MagicMock()
        a.sample={'pending':False,'active':'test'}
        a.proc=MagicMock()
        a.message=MagicMock()
        self.assertTrue(a.close_window())
        a.receive(a.proc,a.sample)
        a.win.set_visible.assert_not_called()
        a.proc.stdin.write.assert_called_once()
        self.assertEqual(a.leaving,'hide')

    def test_tray_lost(self):
        a=self.a
        a.hidebtn=MagicMock()
        a.win.get_visible.return_value=False
        a.tray_status(False)
        a.win.present.assert_called_once()

    def test_live_simulation(self):
        a=self.a
        def wait(predicate):
            deadline=time.monotonic()+3
            while not predicate():
                GLib.MainContext.default().iteration(False)
                time.sleep(.005)
                self.assertLess(time.monotonic(),deadline)
        def sim(*args,**kwargs):
            return popen([sys.executable,'-I',str(Path(__file__).with_name('demo.py'))],**kwargs)
        popen=gui.subprocess.Popen
        a.win=None
        with patch.object(gui,'Tray'),patch.object(gui.subprocess,'Popen',side_effect=sim):
            a.do_activate()
            a.win.close.side_effect=a.close_window
            a.launch(True)
        p=a.proc
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait,3)
        self.addCleanup(p.stdin.close)
        wait(lambda:a.sample)
        a.preset('Steady')
        a.command('test')
        wait(lambda:a.sample['active']=='test')
        self.assertTrue(a.close_window())
        wait(lambda:not a.leaving)
        self.assertFalse(a.control)
        self.assertTrue(a.sample['original'])
        self.assertEqual(a.sample['mode'],gui.core.AUTO)
        self.assertFalse(a.sample['active'])
        a.win.set_visible.assert_called_with(False)
        self.assertIsNone(p.poll())
        a.command('boost')
        wait(lambda:'Read-only' in a.sample['notice'])
        self.assertFalse(a.sample['boost'])
        a.quit_app()
        self.assertTrue(a.closing)
        self.assertEqual(p.wait(2),0)

    def test_fan_stop_is_opt_in_and_needs_its_own_trial(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.trial,a.apply,a.stop_toggle=MagicMock(),MagicMock(),MagicMock()
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=40,gpu=37,approved=a.values,approved_policy='quiet')
        self.assertEqual(a.policy(),'quiet')
        a.stop_toggle.get_active.return_value=True
        a.stop_changed(a.stop_toggle)
        self.assertEqual(a.policy(),'quiet-stop')
        a.trial.set_label.assert_called_with('Test 2 min')
        a.apply.set_sensitive.assert_called_with(False)
        a.sample['cpu']=46
        a.refresh()
        a.trial.set_sensitive.assert_called_with(False)
        a.sample.update(cpu=40,approved_policy='quiet-stop')
        a.refresh()
        a.apply.set_sensitive.assert_called_with(True)
        a.sample.update(active='test',quiet_floor=0)
        a.refresh()
        a.stop_toggle.set_sensitive.assert_called_with(False)
        self.assertEqual(a.display_row(0)[0],0)
        self.assertEqual(a.values[0][0],31)
        a.sample=None
        a.preset('Steady')
        self.assertEqual(a.policy(),'fixed')
        a.stop_toggle.set_visible.assert_called_with(False)

    def test_quiet_editor_and_trial_identity(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.trial,a.apply=MagicMock(),MagicMock()
        a.scales=[(MagicMock(),MagicMock(),MagicMock()) for _ in range(7)]
        a.sync()
        self.assertEqual(a.policy(),'quiet')
        a.trial.set_label.assert_called_with('Test 90 s')
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=40,gpu=37,approved=a.values,approved_policy='fixed')
        a.refresh()
        a.apply.set_sensitive.assert_called_with(False)
        a.sample['approved_policy']='quiet'
        a.refresh()
        a.apply.set_sensitive.assert_called_with(True)
        a.sample.update(active='test',quiet_floor=47)
        a.sync()
        a.scales[0][2].set_text.assert_called_with('47%')
        self.assertEqual(a.values[0][0],31)
        self.assertEqual(a.display_row(1),list(gui.core.GPU))
        a.sample=None
        a.preset('Steady')
        self.assertEqual(a.policy(),'fixed')
        a.trial.set_label.assert_called_with('Test 30 s')
        a.preset('Quiet')
        a.values[0][0]=40
        a.sync()
        a.values[0][0]=0
        a.sync()
        self.assertEqual(a.policy(),'fixed')
        a.preset('Quiet')
        self.assertEqual(a.policy(),'quiet')

    def test_calibration_ui(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.cal_card=MagicMock()
        a.cal_detail=MagicMock()
        a.editor=MagicMock()
        a.calibrate=MagicMock()
        a.hint=MagicMock()
        a.apply=MagicMock()
        a.restore=MagicMock()
        a.confirm=MagicMock()
        a.command=MagicMock()
        a.ask_calibration()
        a.command.assert_not_called()
        a.confirm.call_args.args[-1]()
        a.command.assert_called_once_with('calibrate')
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=45,gpu=37)
        a.refresh()
        a.calibrate.set_sensitive.assert_called_with(False)
        a.sample['cpu']=40
        a.refresh()
        a.calibrate.set_sensitive.assert_called_with(True)
        self.assertIn('Test 90 s',a.hint.set_text.call_args.args[0])
        a.preset('Steady')
        self.assertIn('Test 30 s',a.hint.set_text.call_args.args[0])
        cal=dict(rows=[],speed=40,phase='Settling',remaining=20)
        a.sample.update(active='calibrate',calibration=cal)
        a.refresh()
        a.update_calibration(a.sample)
        a.restore.set_label.assert_called_with('Stop and restore')
        a.editor.set_visible.assert_called_with(False)
        a.cal_card.set_visible.assert_called_with(True)
        a.sample.update(active='')
        a.refresh()
        a.apply.set_sensitive.assert_called_with(False)
        cal.update(speed=None,rows=[dict(speed=v,rpm=2350,low=2320,high=2380) for v in (40,37)])
        a.update_calibration(a.sample)
        self.assertIn('No clear reduction',a.cal_detail.set_text.call_args.args[0])
        a.editor.set_visible.assert_called_with(True)
        a.dismiss_calibration()
        a.update_calibration(a.sample)
        a.cal_card.set_visible.assert_called_with(False)

    def test_drag_preview_never_writes(self):
        from plots import point_xy
        a=self.a
        a.plot=MagicMock()
        a.plot.get_width.return_value=760
        a.plot.get_height.return_value=142
        a.sync=MagicMock()
        a.command=MagicMock()
        g=MagicMock()
        a.begin_drag(g,*point_xy(760,142,0,31))
        a.move_drag(g,420,-35)
        self.assertEqual(a.values[0][:2],[40,40])
        a.cancel_drag()
        self.assertEqual(a.values[0],list(gui.core.QUIET_CPU))
        a.begin_drag(g,*point_xy(760,142,0,31))
        a.end_drag(g,0,-35)
        self.assertEqual(a.values[0][:2],[40,40])
        self.assertEqual(a.values[1],list(gui.core.GPU))
        a.command.assert_not_called()

    def test_drag_lock(self):
        from plots import point_xy
        a=self.a
        a.plot=MagicMock()
        a.plot.get_width.return_value=740
        a.plot.get_height.return_value=142
        g=MagicMock()
        for active in ['test','apply','boost']:
            a.sample={'active':active}
            a.begin_drag(g,*point_xy(740,142,0,0))
            self.assertIsNone(a.drag)
            self.assertFalse(a.editable())

    def test_keyboard(self):
        a=self.a
        a.sync=MagicMock()
        a.plot=MagicMock()
        with patch.object(gui,'Gdk') as keys:
            keys.KEY_Left,keys.KEY_Right,keys.KEY_Up,keys.KEY_Down=range(4)
            keys.ModifierType.SHIFT_MASK=1
            a.key_step(None,2,0,0)
            self.assertEqual(a.values[0][0],40)
            a.key_step(None,3,0,0)
            self.assertEqual(a.values[0][0],0)
            a.key_step(None,1,0,0)
            a.key_step(None,2,0,1)
            self.assertEqual(a.values[0][1],45)
