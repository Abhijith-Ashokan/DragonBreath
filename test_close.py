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
