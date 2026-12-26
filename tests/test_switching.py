"""Preset validation, handoffs and records using simulated hardware only."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import controller as core
from demo import Dummy
from desktop.diagnostics import csv_text
from desktop.run_stats import RunHistory
from tests import test_close
from version import VERSION


def named(name, op='apply'):
    cpu,gpu=core.FIXED_PRESETS[name]
    return dict(op=op,policy='fixed',preset=name,cpu=cpu,gpu=gpu)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory=Path(tmp.name)
        self.ec=Dummy()
        self.ec.rpm(0xcc,2400)
        self.ec.rpm(0xca,2800)
        self.time=0
        self.c=self.session()

    def session(self):
        return core.Controller(self.ec,lambda:self.time,trials=core.PresetTrials(self.directory))

    def trial(self,name):
        self.c.request(named(name,'test'),True)
        for _ in range(30):
            self.time+=1
            reply=self.c.tick()
        self.assertTrue(reply['original'])
        return reply

    def test_exact_presets_reusable_across_launches(self):
        self.assertEqual(core.FIXED_PRESETS['Steady'],((40,40,47,54,61,68,75),core.GPU))
        self.assertEqual(core.FIXED_PRESETS['Performance'],((42,49,56,65,75,86,100),(53,57,65,72,80,90,100)))
        for name in core.FIXED_PRESETS:
            with self.assertRaisesRegex(ValueError,'Test this exact'):
                self.c.request(named(name),True)
            self.assertIn(name,self.trial(name)['validated'])
        fresh=self.session()
        for name in core.FIXED_PRESETS:
            self.assertEqual(fresh.request(named(name),True)['active'],'apply')
            fresh.restore()
        self.assertTrue(fresh.tick()['original'])

    def test_gui_and_saved_custom_cannot_grant_privileges(self):
        self.trial('Steady')
        fresh=self.session()
        untagged=named('Steady')
        del untagged['preset']
        for cmd in (untagged,dict(named('Steady'),cpu=(45,45,47,54,61,68,75)),
                    dict(named('Steady'),preset='Performance'),dict(named('Steady'),preset='../bad'),
                    dict(named('Performance'),validated=['Performance']),dict(named('Steady'),op='boost')):
            with self.assertRaises(ValueError):
                fresh.request(cmd,True)
            self.assertIsNone(self.ec.saved())
        with self.assertRaisesRegex(ValueError,'Read-only'):
            fresh.request(named('Steady'),False)
        self.ec.mem[0x68]=70
        with self.assertRaisesRegex(ValueError,'cool'):
            fresh.request(named('Steady'),True)

    def test_incomplete_or_failed_trials_do_not_authorize(self):
        self.trial('Performance')
        self.c.request(named('Performance','test'),True)
        self.c.restore()
        self.assertFalse(self.session().trials.passed)
        self.c.request(named('Performance','test'),True)
        self.time+=30
        self.assertEqual(self.c.tick()['end_reason'],'controller_fault')
        self.assertFalse(self.session().trials.passed)
        self.c.request(named('Performance','test'),True)
        self.ec.mem[0x68]=81
        for _ in range(30):
            self.time+=1
            result=self.c.tick()
        self.assertEqual(result['end_reason'],'temperature_limit')
        self.assertFalse(self.session().trials.passed)

    def test_damage_and_curve_change_require_new_trial(self):
        self.trial('Steady')
        with patch.object(core,'FW',b'other'):
            self.assertFalse(core.PresetTrials(self.directory).passed)
        with patch.dict(core.FIXED_PRESETS,Steady=(core.CPU,core.GPU)):
            self.assertFalse(core.PresetTrials(self.directory).passed)
        self.c.trials.path('Steady').write_text('{}')
        self.assertFalse(self.session().trials.passed)

    def test_fault_or_recovery_revokes_only_affected_preset(self):
        self.trial('Steady')
        self.trial('Performance')
        self.c.request(named('Steady'),True)
        self.ec.mem[0x68]=255
        self.assertEqual(self.c.tick()['end_reason'],'controller_fault')
        self.ec.mem[0x68]=40
        self.assertEqual(self.session().trials.passed,{'Performance'})
        self.c.request(named('Performance'),True)
        fresh=self.session()
        self.assertTrue(fresh.pending)
        fresh.restore()
        self.assertFalse(self.session().trials.passed)

    def test_write_failure_allows_current_session_only(self):
        with patch.object(self.c.trials,'approve',side_effect=OSError):
            result=self.trial('Steady')
        self.assertIn('only in this session',result['notice'])
        self.c.request(named('Steady'),True)
        self.c.restore()
        self.assertFalse(self.session().trials.passed)


@unittest.skipUnless(test_close.gi,'Needs PyGObject')
class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.gui=test_close.gui
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        env=patch.dict('os.environ', XDG_CONFIG_HOME=tmp.name, XDG_STATE_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        with patch.object(self.gui,'Tray'),patch.object(self.gui,'IntelPackage'),patch.object(self.gui,'SleepGuard'):
            self.a=a=self.gui.DragonBreath(False)
            a.do_activate()
            a.intel.read.return_value=None
        a.tray_ready=a.control=True
        a.proc=MagicMock()
        a.win.get_visible.return_value=True
        a.confirm=MagicMock()
        self.quiet=dict(active='apply',mode=core.ADV,original=False,pending=False,boost=False,
                        cpu=38,gpu=36,cr=1859,gr=0,remaining=0,notice='',quiet_floor=31,quiet_reason='Low')
        self.auto=dict(active='',mode=core.AUTO,original=True,pending=False,boost=False,
                       cpu=38,gpu=36,cr=0,gr=0,remaining=0,notice='',restored_application=True)
        a.receive(a.proc,self.quiet)

    def commands(self):
        return [json.loads(c.args[0]) for c in self.a.proc.stdin.write.call_args_list]

    def test_first_switch_is_explicit_trial_only(self):
        a=self.a
        a.preset('Steady')
        self.assertIn('Test Steady',a.confirm.call_args.args[0])
        self.assertEqual(self.commands(),[])
        a.confirm.call_args.args[3]()
        self.assertEqual(self.commands(),[{'op':'restore'}])
        a.receive(a.proc,self.auto)
        cmd=self.commands()[-1]
        self.assertEqual((cmd['op'],cmd['preset']),('test','Steady'))
        self.assertNotIn('disable_turbo',cmd)
        self.assertEqual(a.runs.completed[0].end_reason,'profile_switch')

    def test_verified_tray_switch_waits_for_restore_ack(self):
        a=self.a
        a.receive(a.proc,dict(self.quiet,validated=['Performance']))
        a.command('read')
        a.tray_profile('Performance')
        a.confirm.call_args.args[3]()
        a.receive(a.proc,self.quiet)
        self.assertEqual([x['op'] for x in self.commands()],['read','restore'])
        a.receive(a.proc,dict(self.auto,validated=['Performance']))
        self.assertEqual(self.commands()[-1]['op'],'apply')
        self.assertEqual(self.commands()[-1]['preset'],'Performance')
        self.assertEqual(a.profile_name(),'Performance')

    def test_new_warning_recovery_or_lost_approval_stops_switch(self):
        a=self.a
        for change in (dict(warning='heat'),dict(pending=True),dict(cpu=70),
                       dict(validated=[]),dict(restored_application=False),dict(original=False)):
            a.receive(a.proc,dict(self.quiet,validated=['Steady']))
            a.proc.stdin.write.reset_mock()
            a.tray_profile('Steady')
            a.confirm.call_args.args[3]()
            result=dict(self.auto,validated=['Steady'])
            result.update(change)
            a.receive(a.proc,result)
            self.assertEqual(self.commands(),[{'op':'restore'}])
            self.assertFalse(a.handoff)

    def test_sleep_cancels_handoff(self):
        a=self.a
        a.preset('Performance')
        a.confirm.call_args.args[3]()
        a.prepare_sleep()
        a.receive(a.proc,self.auto)
        a.receive(a.proc,dict(self.auto,monitor_ready=True))
        self.assertEqual([x['op'] for x in self.commands()],['restore','monitor'])
        self.assertEqual(a.runs.completed[0].end_reason,'sleep')

    def test_boost_requires_confirmation_and_returns_to_automatic(self):
        a=self.a
        a.tray_profile('Cooler Boost')
        a.confirm.call_args.args[4]()
        self.assertEqual(self.commands(),[])
        a.tray_profile('Cooler Boost')
        a.confirm.call_args.args[3]()
        a.receive(a.proc,self.auto)
        self.assertEqual(self.commands(),[{'op':'restore'},{'op':'boost'}])
        a.receive(a.proc,dict(self.auto,active='boost',boost=True))
        self.assertEqual(a.active_profile(),'Cooler Boost')
        self.assertEqual(a.tray_choices(),{'Automatic'})
        a.tray_profile('Automatic')
        a.confirm.call_args.args[3]()
        a.receive(a.proc,self.auto)
        self.assertEqual(a.active_profile(),'Automatic')
        self.assertEqual(a.runs.completed[0].end_reason,'manual_restore')

    def test_named_custom_preview_roundtrip_and_missing_fallback(self):
        a=self.a
        a.receive(a.proc,self.auto)
        pair=[list(x) for x in core.FIXED_PRESETS['Steady']]
        a.prefs.save('CAD',pair)
        a.select_target(('CAD',pair))
        fresh=self.gui.DragonBreath(False)
        self.assertEqual(fresh.profile_name(),'CAD')
        self.assertIsNone(fresh.proc)
        self.assertIsNone(fresh.fixed_preset())
        a.prefs.remove('CAD')
        self.assertEqual(self.gui.DragonBreath(False).profile_name(),'Quiet · Fan stop')

    def test_balanced_handoff_keeps_quiet_preferences(self):
        a = self.a
        a.tray_profile('Balanced')
        self.assertIn('90 seconds', a.confirm.call_args.args[0])
        a.confirm.call_args.args[3]()
        a.receive(a.proc, self.auto)
        cmd = self.commands()[-1]
        self.assertEqual((cmd['op'], cmd['policy'],cmd['preset']), ('test','balanced','Balanced'))
        self.assertNotIn('disable_turbo',cmd)
        a.receive(a.proc, dict(self.auto, validated=['Balanced']))
        self.assertEqual(a.target_operation('Balanced'),'apply')
        a.receive(a.proc, self.quiet)
        self.assertEqual(a.active_profile(),'Balanced')
        self.assertEqual(a.runs.current.profile, 'Balanced')
        a.preview_preset('Quiet')
        self.assertEqual(a.active_profile(), 'Balanced')
        self.assertTrue(a.allow_stop and a.disable_turbo)

    def test_custom_copy_and_opt_in_require_new_approval(self):
        a = self.a
        a.receive(a.proc, self.auto)
        a.preset('Balanced')
        self.assertEqual(a.trial_label(), 'Test 90 s')
        a.custom_copy()
        self.assertEqual(a.policy(), 'fixed')
        self.assertEqual(a.values[0][0], 40)
        a.custom_changed(MagicMock(get_active=lambda:True))
        self.assertEqual(a.policy(), 'custom-no-turbo')
        a.prefs.save('CAD', a.values, True)
        target=('CAD', *a.prefs.profiles()['CAD'])
        a.select_target(target)
        a.sample.update(approved=a.values, approved_policy='fixed')
        self.assertEqual(a.target_operation(target), 'test')
        a.sample['approved_policy']='custom-no-turbo'
        self.assertEqual(a.target_operation(target), 'apply')
        fresh=self.gui.DragonBreath(False)
        self.assertEqual(fresh.profile_name(), 'CAD')
        self.assertEqual(fresh.policy(), 'custom-no-turbo')
        a.preset('Steady')
        self.assertEqual(a.policy(), 'fixed')
        self.assertFalse(a.custom_limit)

    def test_legacy_history_metadata_empty_and_new_fault_exported(self):
        a=self.a
        a.receive(a.proc,dict(self.auto,end_reason='controller_fault'))
        history=RunHistory(self.base)
        run=history.completed[0]
        self.assertEqual(run.app_version,VERSION)
        self.assertEqual(run.end_reason,'controller_fault')
        self.assertEqual(next(csv.DictReader(io.StringIO(csv_text(run))))['end_reason'],'controller_fault')
        records=json.loads(history.path.read_text())
        for key in ('app_version','end_reason'):
            del records[0][key]
        history.path.write_text(json.dumps(records))
        row=next(csv.DictReader(io.StringIO(csv_text(RunHistory(self.base).completed[0]))))
        self.assertEqual((row['app_version'],row['end_reason']),('',''))
