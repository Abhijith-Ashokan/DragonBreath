"""CPU audit tests use synthetic exports and a temporary fake sysfs tree."""
import io
import unittest
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_cpu_power import REQUIRED, Sample, analyze, read_samples, segments, snapshot


def row(i, temp=41, ec=40, watts=1.5):
    return Sample('a', ('apply', 'Quiet · Continuous', 'AC', 'balanced', '0'),
                  i, (i-1)*1000, temp, 31, ec, watts, 2200)


class PowerAuditTests(unittest.TestCase):
    def test_snapshot_read_only_and_grouping(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIn('No readable', list(snapshot(root))[-1])
            for name in ('policy0', 'policy1'):
                policy = root/'cpufreq'/name
                policy.mkdir(parents=True)
                (policy/'scaling_driver').write_text('intel_pstate\n')
                (policy/'energy_performance_preference').write_text('balance_power')
            lines = list(snapshot(root))
            self.assertIn('policy0, policy1', lines)
            self.assertIn('  scaling_driver: intel_pstate', lines)
            self.assertIn('  scaling_max_freq: ?', lines)
            self.assertEqual((policy/'energy_performance_preference').read_text(), 'balance_power')

    def test_missing_context_and_watts(self):
        header = ','.join(REQUIRED)
        csv = header + '\na,apply,Balanced,1,0,41,31,40,\n'
        a, = read_samples(io.StringIO(csv))
        self.assertEqual(a.context[-3:], ('?', '?', '?'))
        self.assertIsNone(a.watts)
        self.assertIsNone(a.mhz)

    def test_invalid_input(self):
        for value in ('nan', 'Inf', '-1', '0', '300', 'watts'):
            text = ','.join(REQUIRED) + f'\na,apply,Balanced,1,0,41,31,40,{value}\n'
            with self.assertRaises(ValueError):
                list(read_samples(io.StringIO(text)))
        with self.assertRaises(ValueError):
            list(read_samples(io.StringIO('bad,header\n')))

    def test_every_context_change_breaks_a_segment(self):
        a = row(1)
        for i in range(len(a.context)):
            ctx = list(a.context)
            ctx[i] = 'new'
            self.assertEqual(len(list(segments([a, replace(row(2), context=tuple(ctx))]))), 2)
        for b in (row(3), replace(row(2), ms=1501), replace(row(2), ms=0),
                  replace(row(2), session='b')):
            self.assertEqual(len(list(segments([a, b]))), 2)

    def test_use_source_power_not_next_sample(self):
        groups = defaultdict(list)
        analyze([row(1), row(2, 50, 31, 21.9), row(3, 41, 40, 1.4)], groups)
        self.assertEqual(groups[row(1).context, 40][0].watts, 21.9)

    def test_release_window_ends_before_change(self):
        data = [row(i) for i in range(1, 31)] + [row(31, 40), row(32, 41, 31, 8)]
        best, release = analyze(data, defaultdict(list))
        self.assertEqual(best, (1.5, 30000))
        self.assertEqual(release, (31000, 40, 1.5))

    def test_reset_window_on_missing_watts_or_changed_minimum(self):
        for exception in (row(22, watts=None), replace(row(22), floor=40), row(22, ec=47)):
            data = [row(i) for i in range(1, 41)] + [row(41, ec=31)]
            data[21] = exception
            best, release = analyze(data, defaultdict(list))
            self.assertIsNone(best)
            self.assertIsNone(release[-1])

    def test_no_rise_counted_from_first_interval_or_high_floor(self):
        groups = defaultdict(list)
        analyze([row(1, 50, 31), row(2), replace(row(3, 50, 31), floor=40), row(4)], groups)
        self.assertFalse(groups)


if __name__ == '__main__':
    unittest.main()
