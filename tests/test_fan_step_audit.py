"""Synthetic regression cases for the offline hidden-step hypothesis."""
import unittest
from dataclasses import replace

from audit_fan_steps import Audit, candidates
from replay_hysteresis import Reading, fan_step


def point(i, temp, floor=31, output=40):
    return Reading(('run', 'apply', 'Quiet · Continuous'), i, 1000*i,
                   temp, floor, output)


class FanStepAuditTests(unittest.TestCase):
    def test_floor_masks_cooling_before_release(self):
        a = Audit()
        a.add([point(1, 40, 40), point(2, 40, 40), point(3, 46), point(4, 45, 31, 31)])
        self.assertEqual(a.counts['unique'], 3)
        self.assertEqual(a.counts['visible_errors'], 1)
        self.assertEqual(a.releases[True, 31], 1)

    def test_ambiguous_target_is_never_a_unique_match(self):
        a = Audit()
        a.add([point(1, 42, 40), point(2, 41), point(3, 42), point(4, 43)])
        self.assertEqual(a.counts['ambiguous'], 1)
        self.assertEqual(a.counts['unique'], 2)
        self.assertEqual(a.releases[False, 40], 1)
        self.assertEqual(a.longest_ms, 2000)

    def test_heat_resets_low_history(self):
        a = Audit()
        a.add([point(1, 39, 40), point(2, 50, 40), point(3, 43), point(4, 44)])
        self.assertEqual(a.releases[False, 40], 1)
        self.assertEqual(a.counts['unique'], 3)

    def test_known_active_step_cannot_be_lowered_by_an_idle_floor(self):
        for t in range(41, 50):
            for floor in (0, 31, 40):
                self.assertEqual(candidates({40}, point(1, t, floor)), {40: 40})
            self.assertEqual(candidates({0}, point(1, t)), {0: 31})
        self.assertEqual(candidates({40}, point(1, 40)), {0: 31})
        self.assertEqual(candidates({40}, point(1, 40, 0)), {0: 0})

    def test_stock_higher_steps_survive_the_floor(self):
        for previous, temp, target in [(40, 57, 47), (47, 64, 54)]:
            for floor in (0, 31, 40):
                self.assertEqual(candidates({previous}, point(1, temp, floor)), {target: target})
                self.assertEqual(fan_step(previous, temp, floor), target)

    def test_gap_and_file_boundary_reset_history(self):
        a = Audit()
        a.add([point(1, 39, 40), point(2, 41, 40), point(4, 42), point(5, 43)])
        a.add([point(1, 42), point(2, 43)])
        self.assertEqual(a.counts['skipped'], 1)
        self.assertEqual(a.counts['ambiguous'], 2)
        self.assertFalse(a.releases)
        self.assertEqual(a.longest_ms, 1000)

    def test_exclusions_do_not_hide_unexpected_outputs(self):
        a = Audit()
        a.add([point(1, 42), point(2, 42, output=61), point(3, 71), point(4, 42)])
        self.assertEqual(a.counts['miss'], 1)
        self.assertEqual(a.counts['skipped'], 2)

    def test_hold_breaks_on_minimum_change_and_irregular_cadence(self):
        a = Audit()
        a.add([point(1, 42, 0), point(2, 42, 0), point(3, 42),
               replace(point(4, 42), ms=4200), replace(point(5, 42), ms=5800)])
        self.assertEqual(a.longest_ms, 1200)
        self.assertEqual(a.counts['skipped'], 1)


if __name__ == '__main__':
    unittest.main()
