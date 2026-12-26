"""Simulate an applied profile through tray hiding and a power transition.

Uses the real GUI event loop, simulator process and helper protocol. Desktop
widgets, tray host, desktop power services and logind are stand-ins. No physical device is opened.
"""
import csv
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from desktop.diagnostics import csv_text
from tests.test_close import gui, GLib


def wait(check, timeout=4):
    until = time.monotonic() + timeout
    while not check():
        GLib.MainContext.default().iteration(False)
        time.sleep(0.01)
        assert time.monotonic() < until, 'Timed out waiting for simulator'


def main():
    popen = subprocess.Popen

    def simulator(args, **kwargs):
        return popen([sys.executable, '-I', str(Path(__file__).with_name('demo.py'))], **kwargs)

    with tempfile.TemporaryDirectory() as state, patch.dict(os.environ, XDG_STATE_HOME=state, XDG_CONFIG_HOME=state), \
            patch.object(gui, 'PowerStatus') as power, patch.object(gui, 'Tray'), patch.object(gui, 'SleepGuard'), patch.object(gui, 'IntelPackage'), \
            patch.object(gui.subprocess, 'Popen', side_effect=simulator):
        app = gui.DragonBreath(False, start_in_tray=True)
        power.return_value.snapshot.return_value = dict(power_source='Battery', power_profile='power-saver')
        app.intel.read.return_value = 42
        app.do_activate()
        app.win.close.side_effect = app.close_window
        app.tray_status(True)
        assert not app.win.present.called and app.proc is None
        power.assert_not_called()
        app.win.get_visible.return_value = False
        with patch.object(app, 'confirm') as confirm:
            app.toggle_quiet(False)
            assert app.proc is None
            confirm.call_args.args[3]()
        process = app.proc
        try:
            wait(lambda: app.sample and app.sample['active'] == 'apply')
            assert not app.sample['approved'] and app.sample['turbo_enabled'] is False
            app.tray.set_quiet.assert_called_with(True, True)
            app.win.set_visible.assert_called_with(False)
            assert app.runs.current.profile == 'Quiet · Fan stop'
            assert app.sample['quiet_floor'] == 0
            app.win.get_visible.return_value = True
            with patch.object(app, 'confirm') as confirm:
                app.toggle_quiet(True)
                confirm.call_args.args[3]()
            wait(lambda: app.sample['original'])
            assert app.sample['turbo_enabled'] is True
            app.tray.set_quiet.assert_called_with(False, True)
            app.preset('Steady')
            app.command('test')
            wait(lambda: app.sample['active'] == 'test')
            wait(lambda: app.sample['approved'], 35)
            assert app.sample['validated']==['Steady']
            app.command('apply')
            wait(lambda: app.sample['active'] == 'apply')
            assert app.close_window()
            app.win.set_visible.assert_called_with(False)
            app.win.get_visible.return_value = False
            assert 'power_source' not in app.sample and 'power_profile' not in app.sample
            power.return_value.snapshot.return_value = dict(power_source='AC', power_profile='balanced')
            wait(lambda: app.runs.current and app.runs.current.samples >= 4, 6)
            assert app.control and app.sample['active'] == 'apply'
            app.tray.update.assert_called_with(app.sample, 'Applied · Steady')
            app.win.get_visible.return_value = True
            with patch.object(app, 'confirm') as confirm:
                app.toggle_quiet(False)
                confirm.call_args.args[3]()
            wait(lambda: app.sample.get('quiet_floor') == 0)
            assert app.runs.current.profile == 'Quiet · Fan stop'
            assert app.sample['active'] == 'apply' and app.sample['turbo_enabled'] is False
            app.tray.update.assert_called_with(app.sample, 'Applied · Quiet · Fan stop')
            def choose(target):
                with patch.object(app,'confirm') as prompt:
                    app.tray_profile(target)
                    prompt.assert_called_once()
                    prompt.call_args.args[3]()

            choose('Performance')
            wait(lambda: app.sample['active']=='test')
            assert app.sample['turbo_enabled'] is True
            wait(lambda: app.sample['original'] and 'Performance' in app.sample['validated'],35)
            assert app.sample['validated']==['Performance','Steady']
            choose('Performance')
            wait(lambda: app.active_profile()=='Performance')
            choose('Steady')
            wait(lambda: app.active_profile()=='Steady')
            choose('Cooler Boost')
            wait(lambda: app.active_profile()=='Cooler Boost')
            choose('Automatic')
            wait(lambda: app.active_profile()=='Automatic')
            choose('Quiet')
            wait(lambda: app.active_profile()=='Quiet')
            assert app.sample['turbo_enabled'] is False
            app.minimize()
            app.win.get_visible.return_value = False
            app.win.present.reset_mock()
            app.prepare_sleep()
            wait(lambda: app.proc is None)
            assert not app.control and process.wait(timeout=2) == 0
            restored = app.tray.update.call_args_list[-2].args[0]
            assert restored['original'] and restored['mode'] == gui.core.AUTO
            assert restored['turbo_enabled'] is True
            assert not restored['active'] and restored['monitor_ready']
            app.tray.update.assert_called_with()
            app.win.present.assert_not_called()
            assert app.runs.current is None
            runs = gui.RunHistory(state).completed
            assert [r.kind for r in runs] == ['apply','boost','apply','apply','test','apply','apply','test','apply']
            assert [r.end_reason for r in runs] == [
                'sleep','manual_restore','profile_switch','profile_switch','completed',
                'profile_switch','profile_switch','completed','manual_restore']
            assert all(r.app_version==gui.VERSION for r in runs)
            steady=runs[-3]
            assert steady.profile=='Steady'
            exported = list(csv.DictReader(io.StringIO(csv_text(steady))))
            assert all(row['turbo_enabled']=='1' for row in exported)
            assert all(row['turbo_enabled']=='0' for row in csv.DictReader(io.StringIO(csv_text(runs[0]))))
            assert exported[0]['power_source'] == 'Battery' and exported[0]['power_profile'] == 'power-saver'
            assert exported[-1]['power_source'] == 'AC' and exported[-1]['power_profile'] == 'balanced'
            assert all(row[2] == 42 for row in steady.trace)
            assert steady.samples >= 4 and steady.ranges['cr'][0] > 0
            app.quit_app()
            assert app.closing and process.wait(3) == 0
            print('Hidden login, tray Quiet on/off, both preset trials, live switches, boost, power handoff and history passed')
        finally:
            process.stdin.close()
            process.wait(3)
            process.stdout.close()
            process.stderr.close()


if __name__ == '__main__':
    main()
