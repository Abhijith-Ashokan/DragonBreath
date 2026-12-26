import tempfile
import unittest
from unittest.mock import patch

from desktop.run_stats import LIMIT, RunHistory


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = tmp.name
        self.runs = RunHistory(self.base)

    def send(self, kind='apply', profile='Quiet · Fan stop', **changes):
        sample = dict(active=kind, cpu=36, gpu=33, cr=0, gr=0)
        sample.update(changes)
        self.runs.update(sample, profile)

    def test_entire_run_not_rolling_window(self):
        self.send(cpu=49, cr=2025)
        for _ in range(120):
            self.send(cpu=39, cr=1850, gr=2000)
        self.send(cpu=31, gpu=57, gr=3400)
        run = self.runs.current
        self.assertEqual(run.samples, 122)
        self.assertEqual(run.summary(0), '31–49 °C    ·    0–2,025 RPM')
        self.assertEqual(run.summary(1), '33–57 °C    ·    0–3,400 RPM')
        self.assertFalse(self.runs.path.exists())
        self.send('', cpu=70, cr=4400)
        self.assertIsNone(self.runs.current)
        self.assertEqual(RunHistory(self.base).completed, [run])
        self.assertEqual(run.ranges['cpu'], [31, 49])
        self.assertEqual(run.ranges['cr'], [0, 2025])

    def test_trials_applied_and_same_profile_twice(self):
        for kind in ('', 'calibrate', ''):
            self.send(kind, cpu=89)
        self.send('test', cr=2018)
        self.send('')
        self.send(cr=1850)
        self.send('')
        self.send(cr=1900)
        self.send('')
        self.send('boost', cr=5600)
        self.send('')
        self.assertEqual([r.ranges['cr'][1] for r in self.runs.completed],
                         [5600,1900,1850,2018])
        self.assertEqual([r.kind for r in self.runs.completed],
                         ['boost','apply','apply','test'])
        self.assertEqual(self.runs.completed[-1].ranges['cpu'],[36,36])

    def test_independent_invalid_sensors_and_record_name(self):
        self.send(profile='Focus', cpu=0, gpu=255, cr=99999, gr=-1)
        self.assertEqual(self.runs.current.ranges, {})
        self.send(profile='Edited preview',cpu=110,gpu=10,cr=1,gr=0)
        self.assertEqual(self.runs.current.profile, 'Focus')
        self.assertEqual(self.runs.current.summary(0),'110–110 °C    ·    — RPM')
        self.assertEqual(self.runs.current.summary(1),'10–10 °C    ·    0–0 RPM')

    def test_interruption_idempotent(self):
        self.send()
        self.runs.finish(interrupted=True)
        self.runs.finish()
        saved=RunHistory(self.base).completed
        self.assertEqual(len(saved),1)
        self.assertTrue(saved[0].interrupted)

    def test_bounded_newest_first(self):
        for i in range(LIMIT+2):
            self.send(profile=str(i))
            self.send('')
        saved=RunHistory(self.base).completed
        self.assertEqual(len(saved),LIMIT)
        self.assertEqual((saved[0].profile,saved[-1].profile),(str(LIMIT+1),'2'))

    def test_write_error_retains_data(self):
        self.send()
        with patch('desktop.run_stats.atomic_text',side_effect=OSError('full')):
            self.send('')
        self.assertTrue(self.runs.error)
        self.assertEqual(len(self.runs.completed),1)

    def test_bad_history_preserved(self):
        path=self.runs.path
        path.parent.mkdir(parents=True)
        for invalid in ('[{}]', '{"run":5}', 'oops'):
            path.write_text(invalid)
            self.runs=RunHistory(self.base)
            self.send()
            self.send('')
            self.assertTrue(self.runs.error)
            self.assertEqual(path.read_text(),invalid)

    def test_trace_bounded_and_roundtrip(self):
        from desktop.run_stats import TRACE_LIMIT
        self.send(cpu=70, cr=3400)
        for _ in range(TRACE_LIMIT):
            self.send(cpu=52, intel=54, cr=2411, quiet_floor=31)
        self.send('')
        run=RunHistory(self.base).completed[0]
        self.assertEqual(run.ranges['cpu'],[52,70])
        self.assertEqual(len(run.trace),TRACE_LIMIT)
        self.assertEqual(run.trace[-1][1:], [52,54,2411,33,0,31])
        self.assertEqual(len(run.trace_text().splitlines()),TRACE_LIMIT)

    def test_trace_unavailable_and_legacy(self):
        import json
        self.send(intel=None,cr=0,quiet_floor=0)
        self.send(intel=255,cr=1850,quiet_floor=31)
        self.send('')
        path=self.runs.path
        run=RunHistory(self.base).completed[0]
        self.assertEqual(run.trace_text().splitlines()[0].split()[2:4],['—','1850'])
        self.assertEqual(run.trace[0][-1],0)
        data=json.loads(path.read_text())
        data[0].pop('trace')
        path.write_text(json.dumps(data))
        loaded=RunHistory(self.base)
        self.assertFalse(loaded.error)
        self.assertEqual(loaded.completed[0].trace,[])
        self.assertEqual(loaded.completed[0].ranges,run.ranges)

    def test_malformed_trace_does_not_replace_history(self):
        import json
        self.send()
        self.send('')
        path=self.runs.path
        data=json.loads(path.read_text())
        data[0]['trace']=[[0,'xx',None,0,30,0,0]]
        path.write_text(json.dumps(data))
        self.assertFalse(RunHistory(self.base).writable)

    def test_package_detection_is_optional_and_specific(self):
        from desktop.run_stats import IntelPackage
        from pathlib import Path
        root=Path(self.base)
        self.assertIsNone(IntelPackage(root).read())
        for n,name in enumerate(('acpitz','coretemp')):
            chip=root/f'hwmon{n}'
            chip.mkdir()
            (chip/'name').write_text(name+'\n')
            (chip/'temp1_label').write_text('Core 0')
            (chip/'temp1_input').write_text('68000')
            (chip/'temp2_label').write_text('Package id 0\n')
            (chip/'temp2_input').write_text('36000' if n else '70000')
        sensor=IntelPackage(root)
        self.assertEqual(sensor.read(),36)
        (chip/'temp2_input').write_text('52000')
        self.assertEqual(sensor.read(),52)
        (chip/'temp2_input').write_text('unavailable')
        self.assertIsNone(sensor.read())
        (chip/'temp2_input').unlink()
        self.assertIsNone(IntelPackage(root).read())


class FanStatisticsTests(unittest.TestCase):
    def setUp(self):
        from desktop.run_stats import FanStats
        self.fan = FanStats()

    def sample(self, ms, rpm, cpu=36, floor=31, reason=None):
        self.fan.observe(dict(cr=rpm, cpu=cpu, quiet_floor=floor, quiet_start=reason), ms)

    def test_irregular_sampling_and_exact_band_edges(self):
        for ms,rpm in [(0,0),(500,1600),(1500,2100),(2500,2200),
                       (3000,2201),(5000,2402),(6000,0)]:
            self.sample(ms,rpm)
        self.assertEqual(self.fan.covered,6000)
        self.assertEqual(self.fan.stopped_ms,500)
        self.assertEqual(self.fan.low_ms,2000)
        self.assertEqual(self.fan.other_ms,500)
        self.assertEqual(self.fan.high_ms,3000)
        self.assertEqual(self.fan.longest_ms,3000)
        self.assertIn('50.0%', self.fan.summary())

    def test_request_can_precede_or_follow_rotation(self):
        self.sample(0,0,floor=0)
        self.sample(1000,0,reason='early')
        self.sample(2000,1850)
        self.sample(3000,0,floor=0)
        self.sample(4000,2420,floor=0)
        self.sample(5000,2380,reason='hot')
        self.sample(6000,2400,floor=40)
        self.sample(7000,2400,floor=40)
        self.assertEqual((self.fan.early,self.fan.hot,self.fan.starts),(1,1,2))
        self.assertEqual(self.fan.above_low_ms,2000)
        self.assertEqual(self.fan.high_ms,3000)
        self.assertEqual(self.fan.peak_sum,4270)
        self.assertIn('2,135 RPM average',self.fan.details())

    def test_startup_peak_is_limited_to_first_five_seconds(self):
        self.sample(0,1900,reason='early')
        self.sample(1000,0)
        self.sample(2000,1800)
        self.sample(4000,1850)
        self.sample(7000,2025)
        self.sample(7001,2500)
        self.assertEqual(self.fan.peak,2025)
        self.assertEqual(self.fan.starts,1)
        self.assertIn('1 at 46–50',self.fan.details())

    def test_gaps_and_invalid_rpm_never_infer_a_start(self):
        for ms,rpm in [(0,0),(1000,1),(2000,1800),(3000,0),(6100,2400),
                       (7100,2400),(11100,2400),(12100,0)]:
            self.sample(ms,rpm)
        self.assertEqual(self.fan.starts,0)
        self.assertEqual(self.fan.covered,3000)
        self.assertEqual(self.fan.longest_ms,1000)

    def test_summary_survives_trace_rollover_and_restart(self):
        with tempfile.TemporaryDirectory() as base:
            runs=RunHistory(base)
            for i in range(201):
                with patch('desktop.run_stats.time.monotonic',return_value=i):
                    runs.update(dict(active='apply',cpu=54 if i<10 else 40,cr=0 if i==0 else 1850,
                                     quiet_start='early' if i==1 else None), 'Quiet')
            with patch('desktop.run_stats.time.monotonic',return_value=201):
                runs.finish()
            run=RunHistory(base).completed[0]
            self.assertEqual(run.trace[0][0],21)
            self.assertEqual(run.fan.starts,1)
            self.assertEqual(run.fan.early,1)
            self.assertEqual(run.fan.covered,200000)
            self.assertIn('40 °C at the 95th',run.fan.details())
            self.assertIn('18.0',run.fan.details())

    def test_legacy_and_invalid_run_summaries(self):
        import json
        with tempfile.TemporaryDirectory() as base:
            runs=RunHistory(base)
            runs.update(dict(active='apply',cpu=46,cr=1850),'Quiet')
            runs.finish()
            rows=json.loads(runs.path.read_text())
            rows[0].pop('fan')
            runs.path.write_text(json.dumps(rows))
            self.assertIsNone(RunHistory(base).completed[0].fan)
            for invalid in ({'high_ms':-1},{'starts':True},{'peak':99999},
                            {'temperatures':{'nan':1}},'unexpected'):
                rows[0]['fan']=invalid
                runs.path.write_text(json.dumps(rows))
                self.assertFalse(RunHistory(base).writable)

    def test_no_readings_and_trial_requests(self):
        self.sample(0,0,cpu=255,reason='trial')
        self.assertEqual(self.fan.trial,1)
        self.assertNotIn('average',self.fan.details())
        self.assertIn('—',self.fan.summary())
