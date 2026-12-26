"""Regression cases for bounded observations, legacy state and matched comparisons."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gl63_control.hardware import AUTO
from desktop.diagnostics import csv_text
from desktop.fan_insights import Calibrations, Settled, comparison, health
from desktop.run_stats import RunHistory
from tests.test_diagnostics import LOW, sample


class Insights(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = RunHistory(self.root)
        self.now = 0
        clock = patch('desktop.run_stats.time.monotonic', side_effect=lambda:self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def send(self, period=LOW, pct=31, **extra):
        row = sample([period,period], quiet_floor=31, cpu_pct=pct)
        self.log.update(dict(row, **extra), 'Quiet')
        self.now += 1

    def test_gpu_spike_rechecked_and_full_history_preserved(self):
        self.send()
        self.send(gr=6128, gpu_periods=[78,160,160], gpu_pct=53)
        for _ in range(220):
            self.send(gr=2987, gpu_periods=[160,160], gpu_pct=53)
        self.log.finish()
        run = RunHistory(self.root).completed[0]
        self.assertEqual(run.gpu_fan.peak, 6128)
        self.assertEqual(run.checked_gpu_fan.peak, 2987)
        self.assertEqual(run.checked_gpu_fan.high_ms, 220000)
        self.assertEqual(run.checked_gpu_fan.stopped_ms, 1000)
        self.assertEqual(run.checked_gpu_fan.starts, 1)
        self.assertIn('GPU temperature',run.gpu_fan.details('GPU'))
        self.assertIn('GPU at 53%',health(run, []))
        self.assertIn('GPU   35.0 °C avg',comparison(run))
        self.assertNotIn('CPU temperature',run.gpu_fan.details('GPU'))

    def test_no_diagnosis_for_stopped_gpu(self):
        for _ in range(35):
            self.send()
        run = self.log.current
        self.assertIn('GPU · Insufficient',health(run,[]))
        self.assertEqual(run.checked_gpu_fan.starts,0)
        self.assertIn('100.0%',run.gpu_fan.summary())

    def test_no_trend_with_short_runs_gaps_or_disputes(self):
        stats = Settled()
        for i in range(200):
            stats.observe(31, None if i%10==0 else 1850, i*1000)
        self.assertFalse(stats.means())
        for i in range(200):
            stats.observe(31,1850,200000+i*4000)
        self.assertFalse(stats.means())

    def test_drift_needs_three_earlier_runs_same_setting(self):
        for duty,period in [(31,LOW), (31,LOW), (40,199), (31,LOW), (31,320)]:
            for _ in range(25):
                self.send(period,duty)
            self.log.finish()
        run, *older = RunHistory(self.root).completed
        self.assertIn('Review speed change',health(run,older))
        self.assertNotIn('Review speed change',health(run,older[:-1]))
        self.assertNotIn('Review speed change',health(older[0],older[1:]))

    def test_possible_ramp_tagged_once_saved_and_exported(self):
        for _ in range(9):
            self.send()
        for _ in range(6):
            self.send(199,40)
        self.log.finish()
        run = RunHistory(self.root).completed[0]
        self.assertEqual(run.diagnostics.ramps,1)
        self.assertEqual(csv_text(run).count('Possible firmware ramp'),1)
        self.assertIn('Possible firmware ramp',run.diagnostics.event_text())

    def test_no_ramp_on_start_floor_change_gap_or_single_poll(self):
        for _ in range(9):
            self.send()
        self.send(199,40)
        self.send(199,40,quiet_floor=40)
        self.send(199,40)
        self.send(199,40)
        for _ in range(10):
            self.send()
        self.now += 5
        self.send(199,40)
        self.send(199,40)
        self.assertFalse(self.log.current.diagnostics.ramps)

    def test_legacy_and_malformed_duty_summary(self):
        self.send()
        self.log.finish()
        data = json.loads(self.log.path.read_text())
        data[0].pop('gpu_fan')
        data[0].pop('checked_gpu_fan')
        original = data[0]['checked_fan'].pop('settled')
        self.log.path.write_text(json.dumps(data))
        legacy = RunHistory(self.root).completed[0]
        self.assertIsNone(legacy.gpu_fan)
        self.assertNotIn('GPU',comparison(legacy))
        original['totals'] = {'150':[100,1000]}
        data[0]['checked_fan']['settled'] = original
        self.log.path.write_text(json.dumps(data))
        self.assertFalse(RunHistory(self.root).writable)

    def test_calibration_persists_only_on_restored_transition(self):
        for chip,speed in [('CPU',40),('GPU',53)]:
            row = dict(speed=speed, rpm=2950, low=2900, high=3000)
            end = dict(active='',mode=AUTO,original=True,calibration=dict(chip=chip,rows=[row],speed=None))
            self.log.update(dict(active='calibrate'), 'Quiet')
            self.log.update(end,'Quiet')
            self.log.update(end,'Quiet')
        saved = RunHistory(self.root)
        self.assertFalse(saved.completed)
        self.assertEqual(len(saved.calibrations.entries),2)
        self.assertIn('GPU ·',saved.calibrations.text())
        self.assertIn('Partial',saved.calibrations.text())
        self.assertIn('2,950 RPM',saved.calibrations.text())

    def test_failed_restore_not_recorded_and_corruption_isolated(self):
        cal = self.log.calibrations
        cal.update(dict(active='calibrate'))
        cal.update(dict(active='', pending=True,calibration=dict(rows=[{}])))
        self.assertFalse(cal.entries)
        cal.path.parent.mkdir(parents=True,exist_ok=True)
        cal.path.write_text('[{}]')
        self.assertTrue(Calibrations(cal.path).error)
        self.assertTrue(RunHistory(self.root).writable)
