"""Presentation and preview boundaries, using the offline control loop."""
import sys
import unittest
from unittest.mock import patch, MagicMock

from tests import test_close


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.gui = gui = test_close.gui
        self.app = app = gui.DragonBreath(True)
        self.addCleanup(app.demo_config.cleanup)
        with patch.object(app, 'launch'), patch.object(gui.GLib,'timeout_add'), \
                patch.dict(sys.modules, dragonbreath=gui):
            import capture_ui
            self.capture = capture_ui
            app.do_activate()
            capture_ui.populate(app)

    def test_preview_keeps_active_identity_and_never_acts(self):
        app = self.app
        app.command = MagicMock()
        app.confirm = MagicMock()
        original = app.runs.current
        for target in ('Steady','Performance','Automatic','Quiet'):
            app.preview_preset(target)
            self.assertEqual(app.active_profile(), 'Quiet')
            self.assertEqual(app.profile_name(), 'Quiet · Fan stop')
            self.assertIs(app.runs.current,original)
            self.assertEqual(app.values, self.gui.PROFILES['Quiet'])
            self.assertEqual(app.display_row(0)[0],dict(Steady=40,Performance=42,Automatic=0,Quiet=31)[target])
        app.command.assert_not_called()
        app.confirm.assert_not_called()

    def test_all_capture_pages_and_compact_return(self):
        app = self.app
        app.command = MagicMock()
        for page in self.capture.PAGES:
            self.capture.select(app,page)
        self.assertTrue(app.view.compact)
        app.view.toggle_size()
        self.assertEqual(app.view.page,'Dashboard')
        self.assertFalse(app.view.compact)
        app.command.assert_not_called()

    def test_switch_uses_existing_confirmation_and_rechecks(self):
        app = self.app
        app.command = MagicMock()
        app.confirm = MagicMock()
        app.preview_preset('Steady')
        app.apply_preview()
        self.assertIn('Apply Steady',app.confirm.call_args.args[0])
        app.sample['validated']=[]
        app.confirm.call_args.args[3]()
        app.command.assert_not_called()
        app.apply_preview()
        self.assertIn('Test Steady',app.confirm.call_args.args[0])

    def test_history_comparison_does_not_change_live_session(self):
        app = self.app
        app.show_runs()
        runs = [app.runs.current, app.runs.completed[0]]
        for r in runs:
            app.compare_run(MagicMock(get_active=lambda:True),r)
        self.assertEqual(app.compare,runs)
        self.assertEqual(app.profile_name(),'Quiet · Fan stop')
        self.assertEqual(len(app.compare_rows),2)
        app.compare_run(MagicMock(get_active=lambda:False),runs[0])
        self.assertEqual(app.compare,[runs[1]])

    def test_capture_archive_contains_only_the_five_views(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        with TemporaryDirectory() as temp:
            folder = Path(temp) / 'DragonBreath-UI-test'
            folder.mkdir()
            (folder/'unrelated.png').write_bytes(b'excluded')
            for page in self.capture.PAGES:
                (folder/(page+'.png')).write_bytes(page.encode())
            with ZipFile(self.capture.bundle(folder)) as archive:
                self.assertEqual(archive.namelist(), [p+'.png' for p in self.capture.PAGES])
                self.assertEqual(archive.read('fan-control.png'), b'fan-control')
            with self.assertRaises(FileExistsError):
                self.capture.bundle(folder)

    def test_capture_timestamps_follow_demo_elapsed_time(self):
        from datetime import datetime
        trial = self.app.runs.completed[0]
        live = self.app.runs.current
        elapsed = datetime.fromisoformat(live.started) - datetime.fromisoformat(trial.started)
        self.assertEqual(elapsed.total_seconds(), trial.seconds)
        self.assertEqual(live.seconds, 48)

    def test_chart_ticks_and_inclusive_first_band(self):
        import cairo
        from desktop import plots
        ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 180))
        with patch.object(plots, 'caption', wraps=plots.caption) as caption:
            plots.draw_curve(ctx,720,180,[31,40,47,54,61,68,75],[50,57,64,71,78,85],False,True)
            labels = [call.args[3] for call in caption.call_args_list]
            self.assertIn('Up to 50 °C', labels)
            self.assertIn('> 50 °C', labels)
            for capacity, expected in ((60,['-59','-44','-30','-15','Latest']),(2,['-1','Latest'])):
                caption.reset_mock()
                plots.draw_series(ctx,720,180,[[1700,1800],[0,0]],True,False,capacity)
                self.assertEqual([call.args[3] for call in caption.call_args_list][3:], expected)

    def test_history_two_column_boundary_and_single_card(self):
        from desktop.dashboard import RunGrid
        threshold = 2 * RunGrid.MIN_CARD + RunGrid.GAP
        for count in (2, 3, 50):
            self.assertEqual(RunGrid.column_count(threshold-1, count), 1)
            self.assertEqual(RunGrid.column_count(threshold, count), 2)
        for count in (0, 1):
            self.assertEqual(RunGrid.column_count(1800, count), 1)

    def test_quiet_marker_tracks_the_cpu_preview_only(self):
        app = self.app
        app.sample['quiet_floor'] = 0
        app.command = MagicMock()
        with patch('desktop.profiles.draw_curve') as draw:
            for profile in ('Quiet','Steady','Automatic','Performance','Quiet'):
                app.preview_preset(profile)
                for chip in (0, 1):
                    app.selected = chip
                    app.render(app.plot, None, 740, 180, 2)
                    marker = draw.call_args.kwargs['running']
                    self.assertEqual(marker, 31 if profile == 'Quiet' and chip == 0 else None)
        self.assertEqual(app.display_row(0)[0], 0)
        app.command.assert_not_called()

    def test_preview_and_tooltips_follow_the_right_profile(self):
        app = self.app
        app.preview_preset('Balanced')
        self.assertEqual(app.active_profile(), 'Quiet')
        self.assertEqual(app.view.banner._profile_color, 'Quiet')
        self.assertEqual(app.display_row(0)[0], 31)
        self.assertIn('31%', app.curve_tooltip(700, 50))
        self.assertIn('1,770 RPM', app.live_tip(720, 688))
        self.assertIn('0 RPM', app.live_tip(720, 714, mini=True))
        self.assertIsNone(app.live_tip(720, 0))
        app.sample['warning'] = 'Check cooling'
        app.refresh()
        self.assertIsNone(app.view.banner._profile_color)
        self.assertEqual(len(app.stamps), 60)
        app.stamps.clear()
        app.stamps.append(self.capture.datetime.now())
        app.refresh()
        app.view.samples.set_text.assert_any_call('Collecting samples · 1/60')
        from desktop.dashboard import run_tip
        self.assertIn('+48 s', run_tip(app.runs.current, 720, 688))

    def test_quiet_reference_keeps_all_seven_points(self):
        import cairo
        from desktop import plots
        ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 180))
        for floor in (0,31,40,47):
            speeds = self.gui.core.quiet_curve(floor)
            before = list(speeds)
            with patch.object(plots, 'caption', wraps=plots.caption) as caption:
                plots.draw_curve(ctx,720,180,speeds,self.gui.core.CPU_T,False,True,running=31)
                labels = [call.args[3] for call in caption.call_args_list]
                self.assertEqual(labels.count('31% running'), 1)
                if floor != 31:
                    self.assertIn(f'{floor}%', labels)
            self.assertEqual(list(speeds),before)
            for i, value in enumerate(speeds):
                point = plots.point_xy(720,180,i,value)
                self.assertEqual(plots.hit_test(720,180,speeds,*point), i)

    def test_missing_power_data_and_zero_watts(self):
        from desktop.dashboard import power_values
        self.assertEqual(power_values({},{}),('—',)*4)
        self.assertEqual(power_values(dict(watts=0,turbo_enabled=False),dict(cpu_freq_mhz=1840,power_source='AC')),
                         ('0.0 W','1.84 GHz','Disabled','AC power'))

    def test_cairo_plot_with_gaps(self):
        import cairo
        from desktop.plots import draw_series
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32,640,150)
        for temp in (True,False):
            draw_series(cairo.Context(surface),640,150,[[30,None,38],[40,36,39]],True,temp)
        self.assertTrue(any(surface.get_data()))
