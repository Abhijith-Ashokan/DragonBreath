"""Desktop automation stays within an authorized run."""
import json
import unittest
from unittest.mock import patch, MagicMock

from tests import test_close, test_switching

if test_close.gi:
    from desktop.session_power import Rules, running_target, KEEP


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class Options(unittest.TestCase):
    setUp = test_switching.SwitchTests.setUp
    commands = test_switching.SwitchTests.commands

    def test_explicit_opt_in_and_migration(self):
        old = vars(Rules(resume=True,desktop=True)).copy()
        for key in list(old):
            if key.startswith('app') or key in ('return_boost','prompt_login'):
                del old[key]
        path = self.a.events.path
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(old))
        self.assertEqual(Rules.load(path), Rules(resume=True,desktop=True))
        rules = Rules(app_quiet='firefox',applications=True,return_boost=True,prompt_login=True)
        self.a.events.save(rules)
        self.assertEqual(Rules.load(path), rules)
        for kw in [dict(app_quiet='../../bad'),dict(app_quiet='*'),
                   dict(app_steady='java',app_quiet='java'),dict(applications=1)]:
            with self.assertRaises(ValueError):
                Rules(**kw)

    def test_exact_executable_names_and_priority(self):
        rules = Rules(app_quiet='firefox',app_performance='java',applications=True)
        folder = self.base/'123'
        folder.mkdir()
        (folder/'exe').symlink_to('/opt/java-wrapper')
        self.assertEqual(running_target(rules,self.base),KEEP)
        (folder/'exe').unlink()
        (folder/'exe').symlink_to('/opt/java')
        self.assertEqual(running_target(rules,self.base),'Performance')
        (self.base/'456').mkdir()
        (self.base/'456'/'exe').symlink_to('/opt/firefox')
        self.assertEqual(running_target(rules,self.base),'Quiet')
        with patch('desktop.session_power.os.scandir') as scan:
            self.assertEqual(running_target(Rules(),self.base),KEEP)
            scan.assert_not_called()

    def start_boost(self):
        a=self.a
        a.events.rules=Rules(return_boost=True)
        a.tray_profile('Cooler Boost')
        a.confirm.call_args.args[3]()
        a.receive(a.proc,self.auto)
        a.receive(a.proc,dict(self.auto,active='boost',boost=True))
        self.assertEqual([x['op'] for x in self.commands()],['restore','boost'])
        self.assertIsNotNone(a.events.boost_return)

    def test_clean_expiry_returns_once(self):
        self.start_boost()
        a=self.a
        a.requests.append('read')
        a.receive(a.proc,dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0]))
        self.assertEqual(self.commands()[-1]['policy'],'quiet-stop')
        self.assertIsNone(a.events.boost_return)
        a.receive(a.proc,self.quiet)
        self.assertEqual(len(self.commands()),3)

    def test_stop_does_not_restart(self):
        self.start_boost()
        a=self.a
        a.command('restore')
        a.receive(a.proc,self.auto)
        self.assertEqual(self.commands()[-1],{'op':'restore'})
        self.assertIsNone(a.events.boost_return)

    def test_fault_hot_missing_guard_or_power_edge_discards_return(self):
        self.start_boost()
        a=self.a
        saved=a.events.boost_return
        for changes in (dict(gpu_periods=[0,170]),dict(end_reason='controller_fault'),dict(cpu=70),dict(pending=True),dict(original=False)):
            a.events.boost_return=saved
            a.sample=dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0])
            a.sample.update(changes)
            a.events.after_boost('read',None,None)
            self.assertIsNone(a.events.boost_return)
        a.sample=dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0])
        a.events.boost_return=saved
        a.events.after_boost('read','Battery',None)
        a.events.boost_return=saved
        a.guard.fd=None
        a.events.after_boost('read',None,None)
        self.assertEqual(len(self.commands()),2)

    def app_event(self):
        self.a.events.rules=Rules(applications=True,app_performance='java')
        proc=patch('desktop.session_power.running_target',return_value=KEEP)
        self.addCleanup(proc.stop)
        self.lookup=proc.start()
        self.a.receive(self.a.proc,self.quiet)
        self.lookup.return_value='Performance'
        self.approved=dict(self.quiet,validated=['Performance'])
        self.a.receive(self.a.proc,self.approved)
        self.assertFalse(self.commands())
        self.a.events.app_since-=3

    def test_app_change_and_exit_return_once(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,self.approved)
        self.assertEqual(self.commands(),[dict(op='restore')])
        a.receive(a.proc,dict(self.auto,validated=['Performance']))
        self.assertEqual(self.commands()[-1]['preset'],'Performance')
        del self.approved['quiet_floor'],self.approved['quiet_reason']
        a.receive(a.proc,self.approved)
        self.lookup.return_value=KEEP
        a.receive(a.proc,self.approved)
        a.events.app_since-=3
        a.receive(a.proc,self.approved)
        self.assertEqual(self.commands()[-1],dict(op='restore'))
        a.receive(a.proc,self.auto)
        self.assertEqual(self.commands()[-1]['policy'],'quiet-stop')

    def test_unapproved_app_never_starts_a_trial(self):
        self.app_event()
        self.a.receive(self.a.proc,self.quiet)
        self.assertFalse(self.commands())

    def test_exit_during_handoff_cancels(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,self.approved)
        self.lookup.return_value=KEEP
        a.receive(a.proc,dict(self.auto,validated=['Performance']))
        self.assertEqual(self.commands(),[dict(op='restore')])

    def test_pending_app_discarded_on_exit(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,dict(self.approved,gpu=65))
        self.assertIsNotNone(a.events.deferred)
        self.lookup.return_value=KEEP
        a.receive(a.proc,self.approved)
        self.assertIsNone(a.events.deferred)
        self.assertFalse(self.commands())

    def test_login_offer_needs_confirmation_and_never_grants_control(self):
        a=self.a
        a.proc=a.sample=None
        a.control=False
        a.win.get_visible.return_value=False
        a.events.rules=Rules(prompt_login=True)
        a.offer_startup()
        a.confirm.assert_called_once()
        self.assertIsNone(a.proc)
        a.confirm.call_args.args[4]()
        self.assertIsNone(a.proc)

    def test_custom_hold_request_reset_by_builtin(self):
        a=self.a
        a.receive(a.proc,self.auto)
        a.custom_copy()
        a.holds=(0,30)
        a.command('test')
        self.assertEqual(self.commands()[-1]['holds'],[0,30])
        a.receive(a.proc,self.auto)
        a.select_target('Quiet')
        a.command('apply')
        self.assertNotIn('holds',self.commands()[-1])

    def test_gpu_prompt_requires_explicit_confirmation(self):
        a=self.a
        a.receive(a.proc,self.auto)
        a.ask_gpu_calibration()
        self.assertFalse(self.commands())
        a.confirm.call_args.args[3]()
        self.assertEqual(self.commands(),[dict(op='calibrate',fan='gpu')])
