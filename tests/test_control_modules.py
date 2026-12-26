"""Cross-module contracts tested with a simulated board."""
from dataclasses import FrozenInstanceError
import json
import unittest

import controller
from demo import Dummy
from desktop.diagnostics import valid_event
from gl63_control import profiles


class ControlModules(unittest.TestCase):
    def test_editor_edits_cannot_change_a_builtin(self):
        editable = profiles.editor_profiles()
        editable['Steady'][0][0] = 45
        editable['Quiet'][1][0] = 53
        self.assertEqual(profiles.STEADY.pair[0][0], 40)
        self.assertEqual(profiles.QUIET.pair[1], profiles.GPU)
        with self.assertRaises(FrozenInstanceError):
            profiles.FAN_STOP.trial_seconds = 0
        with self.assertRaises(TypeError):
            profiles.BUILTINS['Steady'] = profiles.QUIET

    def test_duration_and_label_match_the_helper(self):
        for profile, seconds, label in (
            (profiles.FAN_STOP, 120, 'Test 2 min'),
            (profiles.QUIET, 90, 'Test 90 s'),
            (profiles.STEADY, 30, 'Test 30 s'),
            (profiles.PERFORMANCE, 30, 'Test 30 s'),
            (profiles.CUSTOM, 30, 'Test 30 s'),
        ):
            with self.subTest(profile=profile.name, policy=profile.policy):
                ec = Dummy()
                session = controller.Controller(ec, lambda: 0)
                cpu, gpu = profile.pair or profiles.STEADY.pair
                command = dict(op='test', policy=profile.policy, cpu=cpu, gpu=gpu)
                if profile.pair and not profile.direct:
                    command['preset'] = profile.name
                state = session.request(command, True)
                self.assertIs(session.profile, profile)
                self.assertEqual(state['remaining'], seconds)
                self.assertEqual(profile.trial_label, label)
                session.restore()
                self.assertIsNone(ec.saved())

    def test_unknown_or_mixed_profiles_do_not_write(self):
        for policy, preset in [('quiet', 'Steady'), ('fixed', 'Quiet'),
                               ('automatic', None), ('fixed', []), ([], None)]:
            ec = Dummy()
            session = controller.Controller(ec)
            with self.assertRaises(ValueError):
                session.start(dict(op='apply', policy=policy, preset=preset,
                                   cpu=profiles.QUIET_CPU, gpu=profiles.GPU))
            self.assertEqual(ec.log, [])
            self.assertIsNone(ec.saved())

    def test_old_steady_receipt_is_still_valid(self):
        receipt = [1, '16P6EMS1.104', [50,57,64,71,78,85], [55,60,65,70,75,80],
                   'Steady', [[40,40,47,54,61,68,75], [0,53,59,65,71,77,83]]]
        self.assertEqual(controller.PresetTrials.receipt('Steady'), json.dumps(receipt).encode())

    def test_transition_details_are_bounded_and_csv_compatible(self):
        for message in controller.TRANSITION_ERRORS:
            event = controller.transition_event(ValueError(message))
            self.assertTrue(valid_event(event))
            self.assertIn(message, event)
        event = controller.transition_event(ValueError('unknown detail\n' * 1000))
        self.assertTrue(valid_event(event))
        self.assertNotIn('unknown', event)

    def test_monitoring_only_reads_the_sensor_bus(self):
        ec = Dummy()
        reader = controller.SensorReader(ec)
        sample = reader.readings()
        reader.diagnostics(sample, active=False)
        self.assertEqual(sample['cpu_periods'], [0, 0])
        self.assertEqual(sample['gpu_periods'], [0, 0])
        self.assertEqual(ec.log, [])
        self.assertIsNone(ec.saved())
