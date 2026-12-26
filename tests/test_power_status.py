"""Desktop observations and per-sample round trips. No system settings changed."""
import csv
import gzip
import io
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from desktop.diagnostics import csv_text
from desktop.run_stats import RunHistory
from tests.test_diagnostics import LOW, sample

try:
    from desktop.power_status import Gio, GLib, PowerStatus, UPOWER, PROFILES, LEGACY
except ImportError:
    Gio = None


@unittest.skipUnless(Gio, 'Needs PyGObject')
class PowerStatusTests(unittest.TestCase):
    def setUp(self):
        freq = patch('desktop.power_status.cpu_frequency_mhz', return_value=1800)
        freq.start()
        self.addCleanup(freq.stop)
        with patch.object(Gio.DBusProxy, 'new_for_bus') as watch:
            self.status = PowerStatus()
        self.watch = watch
        self.services = {}
        for call in watch.call_args_list:
            bus, flags, _, name, path, interface, _, ready, user_data = call.args
            self.assertEqual(bus, Gio.BusType.SYSTEM)
            self.assertTrue(flags & Gio.DBusProxyFlags.DO_NOT_AUTO_START)
            self.assertEqual(name, interface)
            proxy = Mock()
            proxy.get_connection.return_value.is_closed.return_value = False
            proxy.get_cached_property.return_value = None
            self.services[name] = proxy
            with patch.object(Gio.DBusProxy, 'new_for_bus_finish', return_value=proxy):
                ready(None, Mock(), user_data)

    def test_change_in_place_and_no_poll_calls(self):
        self.assertEqual([c.args[4] for c in self.watch.call_args_list], [
            '/org/freedesktop/UPower', '/org/freedesktop/UPower/PowerProfiles',
            '/net/hadess/PowerProfiles'])
        for battery, source, profile in [(True, 'Battery', 'power-saver'),
                                         (False, 'AC', 'power-saver'),
                                         (False, 'AC', 'balanced'),
                                         (False, 'AC', 'performance')]:
            self.services[UPOWER].get_cached_property.return_value = GLib.Variant('b', battery)
            self.services[PROFILES].get_cached_property.return_value = GLib.Variant('s', profile)
            self.assertEqual(self.status.snapshot(), dict(power_source=source, power_profile=profile, cpu_freq_mhz=1800))
        self.services[UPOWER].get_cached_property.assert_called_with('OnBattery')
        self.services[PROFILES].get_cached_property.assert_called_with('ActiveProfile')
        for proxy in self.services.values():
            proxy.call.assert_not_called()
            proxy.call_sync.assert_not_called()

    def test_legacy_and_lost_owners(self):
        self.services[LEGACY].get_cached_property.return_value = GLib.Variant('s','balanced')
        self.services[PROFILES].get_cached_property.return_value = GLib.Variant('s','performance')
        self.assertEqual(self.status.snapshot()['power_profile'], 'performance')
        self.services[PROFILES].get_name_owner.return_value = None
        self.assertEqual(self.status.snapshot(), dict(power_source=None, power_profile='balanced', cpu_freq_mhz=1800))
        self.services[LEGACY].get_connection.return_value.is_closed.return_value = True
        self.assertIsNone(self.status.snapshot()['power_profile'])

    def test_bad_values_are_never_inferred(self):
        self.services[UPOWER].get_cached_property.return_value = GLib.Variant('s','false')
        self.services[PROFILES].get_cached_property.return_value = GLib.Variant('s','=1+2')
        self.assertEqual(self.status.snapshot(), dict(power_source=None, power_profile=None, cpu_freq_mhz=1800))
        self.services[UPOWER].get_cached_property.return_value = GLib.Variant('b', False)
        self.assertEqual(self.status.snapshot(), dict(power_source='AC', power_profile=None, cpu_freq_mhz=1800))

    def test_no_system_bus(self):
        with patch.object(Gio.DBusProxy, 'new_for_bus_finish', side_effect=GLib.Error('offline')):
            for name in self.services:
                self.status._ready(None, Mock(), name)
        self.assertEqual(self.status.snapshot(), dict(power_source=None, power_profile=None, cpu_freq_mhz=1800))


@unittest.skipUnless(Gio, 'Needs PyGObject')
class FrequencyTests(unittest.TestCase):
    def test_highest_readable_policy_and_missing_values(self):
        from pathlib import Path
        from desktop.power_status import cpu_frequency_mhz
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(cpu_frequency_mhz(root))
            for i,khz in enumerate(('0','bad','-1','14000000','799000','2189999')):
                folder = root/f'policy{i}'
                folder.mkdir()
                (folder/'scaling_cur_freq').write_text(khz)
                if i < 4:
                    self.assertIsNone(cpu_frequency_mhz(root))
            self.assertEqual(cpu_frequency_mhz(root),2190)


class PowerExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.history = RunHistory(self.tmp.name)

    def rows(self, run):
        return list(csv.DictReader(io.StringIO(csv_text(run))))

    def test_mid_run_change_across_blocks_and_reload(self):
        for i in range(574):
            reading = sample([LOW, LOW], power_source='Battery' if i < 255 else 'AC',
                             power_profile='power-saver' if i < 300 else 'balanced',
                             turbo_enabled=i < 270, cpu_freq_mhz=2000+i)
            self.history.update(reading, 'Quiet · Fan stop')
        live = self.rows(self.history.current)
        self.history.finish()
        run = RunHistory(self.tmp.name).completed[0]
        self.assertTrue(all(r['end_reason']=='' for r in live))
        self.assertEqual([dict(r,end_reason='completed') for r in live], self.rows(run))
        self.assertEqual(len(live), 574)
        self.assertEqual([r['turbo_enabled'] for r in live], ['1']*270 + ['0']*304)
        self.assertEqual(live[-1]['cpu_freq_mhz'],'2573')
        self.assertEqual(list(live[0])[-6:-2], ['power_source','power_profile','turbo_enabled','cpu_freq_mhz'])
        self.assertEqual([r['power_source'] for r in live], ['Battery']*255 + ['AC']*319)
        self.assertEqual([r['power_profile'] for r in live], ['power-saver']*300 + ['balanced']*274)
        self.assertTrue(all(r['profile']=='Quiet · Fan stop' and None not in r for r in live))
        self.assertIn('balanced', run.trace_text())

    def test_turbo_and_frequency_round_trip_and_missing_fields(self):
        for enabled,mhz in [(True,3700),(False,2189),(None,None),('unknown',-1)]:
            self.history.update(sample([LOW,LOW], turbo_enabled=enabled, cpu_freq_mhz=mhz), 'Quiet')
        self.history.finish()
        run = RunHistory(self.tmp.name).completed[0]
        self.assertEqual([(r['turbo_enabled'],r['cpu_freq_mhz']) for r in self.rows(run)],
                         [('1','3700'),('0','2189'),('',''),('','')])
        self.assertIn('2189',run.trace_text())

    def test_short_run_with_missing_fields_and_start(self):
        self.history.update(sample([0,0], power_source='Battery'), 'Quiet')
        self.history.update(sample([LOW,LOW], power_profile='power-saver'), 'Quiet')
        self.history.update(sample([LOW,LOW], power_profile='=2+2', power_source='fake'), 'Quiet')
        self.history.finish()
        run = RunHistory(self.tmp.name).completed[0]
        self.assertIn('power-saver', run.diagnostics.event_text())
        self.assertEqual([(r['power_source'],r['power_profile']) for r in self.rows(run)],
                         [('Battery',''), ('','power-saver'), ('','')])

    def test_old_archive_and_history_have_empty_columns(self):
        for i in range(181):
            self.history.update(sample([LOW,LOW] if i else [0,0]), 'Quiet')
        self.history.finish()
        path = self.history.completed[0]._archive_path
        lines = gzip.decompress(path.read_bytes()).splitlines()
        path.write_bytes(gzip.compress(b''.join(
            json.dumps(json.loads(line)[:13]).encode()+b'\n' for line in lines)))
        records = json.loads(self.history.path.read_text())
        diagnostics = records[0]['diagnostics']
        for group in [diagnostics['recent'], *diagnostics['windows']]:
            for row in group:
                del row[13:]
        self.history.path.write_text(json.dumps(records))
        loaded = RunHistory(self.tmp.name)
        self.assertTrue(loaded.writable)
        rows = self.rows(loaded.completed[0])
        self.assertEqual(len(rows),181)
        self.assertTrue(all((r['power_source'], r['power_profile'])==('','') for r in rows))

    def test_legacy_trace_has_empty_columns(self):
        self.history.update(dict(cpu=40, gpu=35, cr=0, gr=0, active='test'), 'Quiet')
        row = self.rows(self.history.current)[0]
        self.assertEqual((row['power_source'],row['power_profile']), ('',''))
        self.assertNotIn(None,row)
