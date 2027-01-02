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
    spec=importlib.util.spec_from_file_location('desktop_test', Path(__file__).resolve().parents[1].joinpath('dragonbreath.py'))
    gui=importlib.util.module_from_spec(spec)
    with patch.object(gi,'require_foreign'), patch.object(gi,'require_version'), \
         patch.object(repo,'Adw',adw,create=True), patch.object(repo,'Gtk',MagicMock(),create=True), \
         patch.object(repo,'Gdk',MagicMock(),create=True), \
         patch.object(repo,'Pango',MagicMock(),create=True):
        spec.loader.exec_module(gui)


@unittest.skipUnless(gi,'Needs PyGObject')
class CloseTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx=patch.dict('os.environ', XDG_STATE_HOME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        ctx.start()
        self.addCleanup(ctx.stop)
        intel=patch.object(gui,'IntelPackage')
        intel.start().return_value.read.return_value=None
        self.addCleanup(intel.stop)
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
        with patch.object(gui.GLib,'timeout_add') as later:
            a.tray_status(False)
            a.tray_status(False)
        later.assert_called_once_with(10000,a.check_tray_loss,a.tray_loss)
        a.win.present.assert_not_called()
        a.tray.check_screen_lock.side_effect=lambda done:done(False)
        a.check_tray_loss(a.tray_loss)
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
            return popen([sys.executable,'-I',str(Path(__file__).resolve().parents[1].joinpath('demo.py'))],**kwargs)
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

    def test_optional_continuous_return(self):
        import json
        a = self.a
        a.win = None
        with patch.object(gui, 'Tray'):
            a.do_activate()
        self.assertFalse(a.return_43)
        a.allow_stop = False
        a.disable_turbo = True
        a.preset('Quiet')
        a.proc = MagicMock()
        a.control = True
        a.return_changed(MagicMock(get_active=lambda: True))
        self.assertIn('43 °C', a.turbo_detail())
        self.assertIn('43 °C', a.profile_name())
        a.command('test')
        request = json.loads(a.proc.stdin.write.call_args.args[0])
        self.assertTrue(request['return_43'] and request['disable_turbo'])
        self.assertEqual(request['policy'], 'quiet')
        a.waiting = False
        a.return_toggle = MagicMock()
        a.return_toggle.set_active.side_effect = lambda v: a.return_changed(MagicMock(get_active=lambda: v))
        a.turbo_changed(MagicMock(get_active=lambda: False))
        self.assertFalse(a.return_43)

    def test_fan_stop_is_default_and_trial_is_optional(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'), patch.object(gui.Gtk,'CheckButton') as checkbox:
            a.do_activate()
        checkbox.assert_any_call(label='Allow fan stop',active=True)
        checkbox.assert_any_call(label='Disable Turbo Boost',active=True)
        self.assertIsNone(a.proc)
        self.assertFalse(a.control)
        self.assertEqual(a.profile_name(),'Quiet · Fan stop')
        a.trial,a.apply,a.stop_toggle=MagicMock(),MagicMock(),MagicMock()
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=40,gpu=37,approved=None,approved_policy=None)
        a.refresh()
        self.assertEqual(a.policy(),'quiet-stop')
        a.trial.set_label.assert_called_with('Test 2 min')
        a.apply.set_sensitive.assert_called_with(True)
        a.sample['cpu']=46
        a.refresh()
        a.trial.set_sensitive.assert_called_with(False)
        a.apply.set_sensitive.assert_called_with(True)
        a.sample.update(cpu=70)
        a.refresh()
        a.apply.set_sensitive.assert_called_with(False)
        a.sample.update(cpu=40)
        a.sample.update(active='test',quiet_floor=0)
        a.refresh()
        a.stop_toggle.set_sensitive.assert_called_with(False)
        self.assertEqual(a.display_row(0)[0],0)
        self.assertEqual(a.values[0][0],31)
        a.sample=None
        a.preset('Steady')
        self.assertEqual(a.policy(),'fixed')
        a.stop_toggle.set_visible.assert_called_with(False)

    def test_continuous_choice_persists_without_applying(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=40,gpu=37,approved=a.values,approved_policy='quiet-stop')
        a.apply,a.stop_toggle=MagicMock(),MagicMock()
        a.stop_toggle.get_active.return_value=False
        a.stop_changed(a.stop_toggle)
        a.apply.set_sensitive.assert_called_with(True)
        a.preset('Performance')
        a.apply.set_sensitive.assert_called_with(False)
        self.assertEqual(a.trial_label(),'Test 30 s')
        a.preset('Quiet')
        self.assertEqual(a.profile_name(),'Quiet · Continuous')
        self.assertEqual(a.trial_label(),'Test 90 s')
        fresh=gui.DragonBreath(False)
        self.assertEqual(fresh.policy(),'quiet')
        self.assertEqual(fresh.trial_label(),'Test 90 s')
        self.assertIsNone(fresh.proc)

    def test_quiet_editor_and_trial_identity(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.trial,a.apply=MagicMock(),MagicMock()
        a.stop_toggle=MagicMock()
        a.stop_toggle.get_active.return_value=False
        a.stop_changed(a.stop_toggle)
        a.scales=[(MagicMock(),MagicMock(),MagicMock()) for _ in range(7)]
        a.sync()
        self.assertEqual(a.policy(),'quiet')
        a.trial.set_label.assert_called_with('Test 90 s')
        a.control=True
        a.sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,boost=False,
                      cpu=40,gpu=37,approved=a.values,approved_policy='fixed')
        a.refresh()
        a.apply.set_sensitive.assert_called_with(True)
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
        self.assertIn('optional',a.hint.set_text.call_args.args[0])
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
        from desktop.plots import point_xy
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
        from desktop.plots import point_xy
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
        with patch('desktop.profiles.Gdk') as keys:
            keys.KEY_Left,keys.KEY_Right,keys.KEY_Up,keys.KEY_Down=range(4)
            keys.ModifierType.SHIFT_MASK=1
            a.key_step(None,2,0,0)
            self.assertEqual(a.values[0][0],40)
            a.key_step(None,3,0,0)
            self.assertEqual(a.values[0][0],0)
            a.key_step(None,1,0,0)
            a.key_step(None,2,0,1)
            self.assertEqual(a.values[0][1],45)

    def applied(self):
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.win.close.side_effect=a.close_window
        a.control=True
        a.proc=MagicMock()
        a.guard=MagicMock()
        sample=dict(active='apply',pending=False,original=False,mode=gui.core.ADV,
                    boost=False,cpu=40,gpu=35,cr=1850,gr=0,remaining=0,notice='',
                    quiet_floor=31,quiet_reason='Running')
        a.receive(a.proc,sample)
        return a,sample

    def test_tray_keeps_profile_and_records_until_quit(self):
        a,sample=self.applied()
        a.tray.update.assert_called_with(sample,'Applied · Quiet · Fan stop')
        a.show_runs()
        self.assertTrue(a.close_window())
        a.win.set_visible.assert_called_with(False)
        self.assertEqual(a.view.page,"History")
        a.proc.stdin.write.assert_not_called()
        a.win.get_visible.return_value=False
        a.receive(a.proc,dict(sample,cpu=35,cr=0,quiet_floor=0))
        self.assertEqual(a.runs.current.ranges['cr'],[0,1850])
        a.quit_app()
        self.assertEqual(a.leaving,'exit')
        a.proc.stdin.write.assert_called_once_with(b'{"op": "monitor"}\n')
        a.receive(a.proc,dict(sample,monitor_ready=True,active='',mode=gui.core.AUTO,
                              original=True,cr=2300))
        self.assertTrue(a.closing)
        self.assertFalse(a.control)
        self.assertIsNone(a.runs.current)
        self.assertEqual(a.runs.completed[0].ranges['cr'],[0,1850])
        a.tray.update.assert_called_with(a.sample,'Automatic')

    def test_tray_warning_and_fault_reopen_dashboard(self):
        a,s=self.applied()
        a.minimize()
        a.win.get_visible.return_value=False
        a.win.present.reset_mock()
        a.receive(a.proc,dict(s,cpu=81,warning='High temperature'))
        a.win.present.assert_called_once()
        self.assertFalse(a.can_hide_applied())
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True))
        self.assertEqual(a.win.present.call_count,2)
        self.assertEqual(a.runs.completed[0].ranges['cpu'],[40,81])

    def test_suspend_waits_for_monitor_then_releases_guard(self):
        a,s=self.applied()
        a.command('read')
        a.prepare_sleep()
        self.assertEqual(a.leaving,'sleep')
        a.receive(a.proc,s)
        a.guard.release.assert_not_called()
        self.assertTrue(a.control)
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True,monitor_ready=True))
        a.guard.release.assert_not_called()
        self.assertFalse(a.control)
        self.assertFalse(a.closing)
        self.assertEqual(a.policy(),'quiet-stop')
        self.assertFalse(a.sample['active'])
        self.assertEqual(a.runs.completed[0].profile,'Quiet · Fan stop')
        a.proc.stdin.write.assert_called_with(b'{"op": "monitor"}\n')
        a.proc.stdin.close.assert_called_once()
        a.proc.returncode=0
        a.ended(a.proc,'')
        a.guard.release.assert_called_once()
        self.assertIsNone(a.proc)

    def test_queued_read_does_not_unlock_during_start(self):
        a,s=self.applied()
        a.command('read')
        a.command('restore')
        a.receive(a.proc,s)
        self.assertTrue(a.waiting)
        self.assertFalse(a.can_hide_applied())
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True))
        a.command('read')
        a.command('apply')
        a.guard.release.reset_mock()
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True))
        self.assertTrue(a.waiting)
        a.guard.release.assert_not_called()
        a.receive(a.proc,s)
        self.assertTrue(a.can_hide_applied())

    def test_about_version_and_legacy_fallback(self):
        from version import VERSION
        a=self.a
        with patch.object(gui,'Adw') as adw:
            a.about()
            self.assertEqual(adw.AboutDialog.call_args.kwargs['version'],VERSION)
            adw.AboutDialog.return_value.present.assert_called_once_with(a.win)
            del adw.AboutDialog
            a.about()
            self.assertEqual(adw.AboutWindow.call_args.kwargs['version'],VERSION)

    def test_confirmation_only_runs_on_yes(self):
        with patch.object(gui,'Adw') as adw:
            for modern in (True,False):
                if not modern:
                    del adw.AlertDialog
                start=MagicMock()
                self.a.confirm('Title','Detail','Start',start)
                dialog=(adw.AlertDialog if modern else adw.MessageDialog).new.return_value
                respond=dialog.connect.call_args.args[1]
                respond(dialog,'no')
                start.assert_not_called()
                respond(dialog,'yes')
                start.assert_called_once()

    def test_sleep_guard_releases_descriptor(self):
        import os
        from desktop.sleep_guard import SleepGuard,Gio
        prepare=MagicMock()
        guard=SleepGuard(prepare)
        with patch.object(Gio,'bus_get_sync') as connect:
            bus=connect.return_value
            fds=Gio.UnixFDList.new()
            fds.append(0)
            bus.call_with_unix_fd_list_sync.return_value=(GLib.Variant('(h)',(0,)),fds)
            self.assertTrue(guard.acquire())
            fd=guard.fd
            os.fstat(fd)
            for value in (False,True):
                guard.signal(bus,None,None,None,None,GLib.Variant('(b)',(value,)))
            prepare.assert_called_once()
            guard.release()
            guard.release()
            with self.assertRaises(OSError):
                os.fstat(fd)
            self.assertEqual(bus.signal_unsubscribe.call_count,2)

    def fixed_applied(self):
        a,s=self.applied()
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True))
        a.preset('Steady')
        del s['quiet_floor'],s['quiet_reason']
        a.receive(a.proc,s)
        a.confirm=MagicMock()
        return a,s

    def test_switch_to_quiet_waits_for_explicit_restore(self):
        import json
        a,s=self.fixed_applied()
        a.preset('Quiet')
        a.proc.stdin.write.assert_not_called()
        a.confirm.call_args.args[3]()
        a.proc.stdin.write.assert_called_once_with(b'{"op": "restore"}\n')
        a.receive(a.proc,dict(s,active='',mode=gui.core.AUTO,original=True,
                              restored_application=True))
        cmd=json.loads(a.proc.stdin.write.call_args.args[0])
        self.assertEqual(cmd['policy'],'quiet-stop')
        self.assertIs(cmd['disable_turbo'],True)
        self.assertEqual(cmd['op'],'apply')
        self.assertEqual(a.proc.stdin.write.call_count,2)

    def test_failed_or_hot_handoff_never_auto_applies(self):
        a,s=self.fixed_applied()
        for change in (dict(cpu=70),dict(gpu=65),dict(restored_application=False),
                       dict(pending=True),dict(original=False),dict(boost=True)):
            a.receive(a.proc,s)
            a.proc.stdin.write.reset_mock()
            a.begin_switch('Quiet','apply')
            result=dict(s,active='',mode=gui.core.AUTO,original=True,restored_application=True)
            result.update(change)
            a.receive(a.proc,result)
            self.assertFalse(a.handoff)
            a.proc.stdin.write.assert_called_once_with(b'{"op": "restore"}\n')

    def test_switch_ignores_stale_confirmation_and_trials(self):
        a,s=self.fixed_applied()
        a.preset('Quiet')
        a.receive(a.proc,dict(s,cpu=70))
        a.confirm.call_args.args[3]()
        a.confirm.reset_mock()
        for kind in ('test','calibrate','boost'):
            a.sample=dict(s,active=kind)
            a.preset('Quiet')
        a.confirm.assert_not_called()
        a.proc.stdin.write.assert_not_called()

    def start_hidden(self):
        a=self.a
        a.win=None
        a.awaiting_tray=True
        a.tray_ready=False
        with patch.object(gui,'Tray'), patch.object(gui.GLib,'timeout_add') as schedule, \
                patch.object(gui.Adw,'ApplicationWindow') as window:
            window.return_value.get_visible.return_value=False
            a.do_activate()
            schedule.assert_any_call(10000,a.tray_timeout)
            a.win.present.assert_not_called()
        a.tray_status(False)
        a.win.present.assert_not_called()
        self.assertIsNone(a.proc)
        return a

    def test_hidden_login_fallback_and_reactivation(self):
        a=self.start_hidden()
        a.tray_timeout()
        a.win.present.assert_called_once()
        a.do_activate()
        self.assertEqual(a.win.present.call_count,2)
        self.assertIsNone(a.proc)

    def test_hidden_login_registration_then_loss(self):
        a=self.start_hidden()
        a.tray_status(True)
        a.tray_timeout()
        a.win.present.assert_not_called()
        a.tray.set_quiet.assert_called_with(False,True)
        with patch.object(gui.GLib,'timeout_add'):
            a.tray_status(False)
        a.win.present.assert_not_called()
        a.tray_status(True)
        self.assertIsNone(a.proc)

    def test_launcher_raises_hidden_instance_and_cancels_fallback(self):
        a=self.start_hidden()
        a.do_activate()
        a.tray_status(True)
        a.minimize()
        a.tray_timeout()
        a.win.present.assert_called_once()
        self.assertIsNone(a.proc)

    def test_keyboard_settings_requires_user_action(self):
        a=self.a
        a.alert=MagicMock()
        a.show_alert=MagicMock()
        with patch.object(gui.subprocess,'Popen') as launch:
            a.launcher_setup()
            respond=a.alert.return_value.connect.call_args.args[1]
            respond(None,'close')
            launch.assert_not_called()
            respond(None,'setup')
            a.win.get_clipboard().set.assert_called_once_with('/usr/bin/dragonbreath --show')
            launch.assert_called_once_with(['/usr/bin/gnome-control-center','keyboard'])
        self.assertIsNone(a.proc)

    def test_tray_cancel_auth_and_duplicate_click(self):
        a=self.start_hidden()
        a.tray_status(True)
        a.confirm=MagicMock()
        a.toggle_quiet(False)
        a.toggle_quiet(False)
        a.confirm.assert_called_once()
        a.confirm.call_args.args[4]()
        self.assertIsNone(a.proc)
        a.tray.set_quiet.assert_called_with(False,True)
        a.win.set_visible.assert_called_with(False)

    def test_tray_auth_requires_same_turbo_choice(self):
        a=self.start_hidden()
        a.tray_status(True)
        a.confirm=MagicMock()
        a.toggle_quiet(False)
        self.assertIn('Turbo Boost for all apps',a.confirm.call_args.args[1])
        a.disable_turbo=False
        a.confirm.call_args.args[3]()
        self.assertIsNone(a.proc)

    def test_turbo_opt_out_persists_and_fixed_profiles_omit_it(self):
        import json
        a=self.a
        a.win=None
        with patch.object(gui,'Tray'):
            a.do_activate()
        a.turbo_toggle=MagicMock()
        a.turbo_toggle.get_active.return_value=False
        a.turbo_changed(a.turbo_toggle)
        a.proc=MagicMock()
        a.confirm=MagicMock()
        a.ask('apply')
        self.assertIn('unchanged',a.confirm.call_args.args[1])
        a.confirm.call_args.args[3]()
        self.assertIs(json.loads(a.proc.stdin.write.call_args.args[0])['disable_turbo'],False)
        a.waiting=False
        a.preset('Steady')
        a.command('test')
        self.assertNotIn('disable_turbo',json.loads(a.proc.stdin.write.call_args.args[0]))
        fresh=gui.DragonBreath(False)
        self.assertFalse(fresh.disable_turbo)
        self.assertEqual(fresh.profile_name(),'Steady')
        self.assertIsNone(fresh.proc)

    def test_tray_auth_hot_or_lost_never_deferred(self):
        a=self.start_hidden()
        a.tray_status(True)
        a.confirm=MagicMock()
        a.guard=MagicMock()
        sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,
                    boost=False,cpu=70,gpu=35,cr=0,gr=0,remaining=0,notice='')
        with patch.object(gui.subprocess,'Popen'),patch.object(gui.threading,'Thread'):
            a.toggle_quiet(False)
            self.assertIsNone(a.proc)
            a.confirm.call_args.args[3]()
            self.assertTrue(a.tray_auth)
            a.receive(a.proc,sample)
            self.assertIsNone(a.tray_auth)
            a.receive(a.proc,dict(sample,cpu=37))
            a.proc.stdin.write.assert_called_once_with(b'{"op": "read"}\n')
            a.toggle_quiet(False)
            a.tray_status(False)
            a.confirm.call_args.args[3]()
            self.assertEqual(a.proc.stdin.write.call_count,1)

    def test_tray_disable_busy_external_or_recovery(self):
        a,s=self.applied()
        self.assertEqual(a.quiet_options(),(True,True))
        for change in (dict(active='boost'),dict(active='test'),dict(active='calibrate'),
                       dict(pending=True),dict(boost=True),dict(warning='hot')):
            a.sample=dict(s,**change)
            self.assertFalse(a.quiet_options()[1])
        a.sample=s
        a.waiting=True
        self.assertEqual(a.quiet_options(),(True,False))

    def test_tray_off_waits_for_monitor_before_hiding(self):
        a,s=self.applied()
        a.win.get_visible.return_value=False
        a.win.set_visible.reset_mock()
        a.confirm=MagicMock()
        a.toggle_quiet(True)
        a.proc.stdin.write.assert_not_called()
        a.confirm.call_args.args[3]()
        a.proc.stdin.write.assert_called_once_with(b'{"op": "monitor"}\n')
        a.receive(a.proc,s)
        a.win.set_visible.assert_not_called()
        result=dict(s,active='',mode=gui.core.AUTO,original=True,monitor_ready=True)
        del result['quiet_floor'],result['quiet_reason']
        a.receive(a.proc,result)
        a.win.set_visible.assert_called_once_with(False)
        a.tray.set_quiet.assert_called_with(False,True)
        self.assertFalse(a.control)

    def test_suspend_while_waiting_for_admin_never_applies(self):
        a=self.start_hidden()
        a.tray_status(True)
        a.confirm=MagicMock()
        a.guard=MagicMock()
        sample=dict(active='',pending=False,original=True,mode=gui.core.AUTO,
                    boost=False,cpu=40,gpu=35,cr=0,gr=0,remaining=0,notice='')
        with patch.object(gui.subprocess,'Popen'),patch.object(gui.threading,'Thread'), \
                patch.object(gui.core,'clock',side_effect=[100,110]):
            a.toggle_quiet(False)
            a.confirm.call_args.args[3]()
            self.assertFalse(a.editable())
            a.receive(a.proc,sample)
            self.assertTrue(a.editable())
            self.assertIsNone(a.tray_auth)
            a.proc.stdin.write.assert_called_once_with(b'{"op": "read"}\n')
