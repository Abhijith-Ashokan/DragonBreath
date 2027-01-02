"""Regression coverage for the offline replay. No local CSVs required."""
import io
import unittest
from dataclasses import replace

from replay_hysteresis import FIELDS, Reading, read_csv, replay, step


def point(i, temp, output, floor=31):
    return Reading(('run', 'apply', 'Quiet · Continuous'), i, 1000 * i,
                   temp, floor, output)


class ReplayTests(unittest.TestCase):
    def test_boundaries_and_memory(self):
        for temp in range(41, 50):
            for previous in (31, 40):
                self.assertEqual(step(previous, temp), previous)
        self.assertEqual(step(31, 50), 40)
        self.assertEqual(step(40, 40), 31)
        self.assertRaises(ValueError, step, 0, 40)
        self.assertRaises(ValueError, step, 31, 40, 40, 40)

    def test_next_sample_and_delayed_rpm(self):
        header = ','.join(FIELDS) + ',cpu_checked_rpm\n'
        csv = header + ''.join(
            f'run,apply,Balanced,{i},{i * 1000},{temp},31,{pct},2402\n'
            for i, (temp, pct) in enumerate([(50, 31), (45, 40), (40, 40), (42, 31)], 1))
        changes = []
        s = replay(read_csv(io.StringIO(csv)), report=changes.append)
        self.assertEqual((s.pairs, s.rises, s.drops, s.errors, s.rollout_errors), (3, 1, 1, 0, 0))
        self.assertEqual(len(changes), 2)

    def test_alignment_uses_common_pairs(self):
        rows = [point(1, 45, 31), point(2, 50, 31), point(3, 42, 40)]
        s = replay(rows)
        self.assertEqual((s.aligned_pairs, s.earlier_errors, s.aligned_errors, s.later_errors),
                         (1, 1, 0, 1))

    def test_recursive_scoring_does_not_copy_observed_state(self):
        rows = [point(1, 42, 40), point(2, 43, 31), point(3, 44, 31)]
        s = replay(rows)
        self.assertEqual((s.errors, s.rollout_errors), (1, 2))

    def test_reset_on_gap_or_run_change(self):
        start = point(1, 41, 40)
        second = point(2, 41, 31)
        for changed in (replace(second, sample=4), replace(second, ms=2501),
                        replace(second, ms=1000), replace(second, session=('new', 'apply', 'Balanced'))):
            s = replay([start, changed, replace(changed, sample=changed.sample+1, ms=changed.ms+1000)])
            self.assertEqual((s.pairs, s.skipped, s.rollout_errors), (1, 1, 0))

    def test_skip_unsupported_sources_but_count_unexpected_output(self):
        rows = [point(1, 41, 40, 40), point(2, 58, 40), point(3, 45, 47),
                point(4, 42, 31), point(5, 42, 47)]
        s = replay(rows)
        self.assertEqual((s.skipped, s.pairs, s.errors), (3, 1, 1))

    def test_fan_stop_is_separate(self):
        rows = [replace(point(i, 40, pct, 0), session=('run', 'apply', 'Quiet · Fan stop'))
                for i, pct in enumerate([40, 40, 0], 1)]
        s = replay(rows)
        self.assertEqual((s.zero_pairs, s.zero_changes, s.pairs), (2, 1, 0))

    def test_invalid_data(self):
        for bad in ('wrong,header\n', ','.join(FIELDS) + '\nrun,apply,Balanced,1,0,42,,40\n',
                    ','.join(FIELDS) + '\nrun,apply,Balanced,1,0,255,31,40\n'):
            with self.assertRaises(ValueError):
                list(read_csv(io.StringIO(bad)))

    def test_december_boundary_counts(self):
        # Aggregate counts only. Each tuple is (previous %, temp C, next %, count).
        # Other pairs agree for every combination in the 3 x 3 grid.
        cases = [(31, 49, 31, 2), (31, 50, 40, 3),
                 (40, 40, 31, 3), (40, 41, 40, 5)]
        for up, down, misses in [(49, 40, 2), (50, 39, 3), (50, 40, 0),
                                 (50, 41, 5), (51, 40, 3)]:
            with self.subTest(up=up, down=down):
                self.assertEqual(sum(n for prev, t, actual, n in cases
                                     if step(prev, t, up, down) != actual), misses)

    def test_continuous_quiet_plateau_then_release(self):
        rows = [point(i, 41, 40) for i in range(5, 40)]
        rows += [point(40, 40, 40), point(41, 41, 31), point(42, 44, 31)]
        self.assertEqual(replay(rows).errors, 0)
        self.assertEqual(replay(rows, down=41).errors, 35)
        self.assertEqual(replay(rows, down=39).errors, 1)


if __name__ == '__main__':
    unittest.main()
