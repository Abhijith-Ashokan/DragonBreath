"""Reproduce the observed startup peak, without hardware or fan policy edits."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import controller as core
from demo import Dummy
from desktop.diagnostics import Diagnostics, checked, csv_text, MAX_EVENTS
from desktop.run_stats import RunHistory
from tests import test_close

PEAK = 0x004e
LOW = 0x0101


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.ec = Dummy()
        self.c = core.Controller(self.ec)
        self.ec.mem[0x71] = 31
        self.ec.mem[0x89] = 0
        self.ec.mem[0xcc:0xce] = PEAK.to_bytes(2,'big')

    def test_isolated_peak(self):
        calls = []
        def read(a,n=1):
            calls.append(a)
            if a == 0xcc:
                return LOW.to_bytes(2, 'big')
            return self.ec.get(a,n)
        self.ec.get_once = read
        row = self.c.request({'op':'read'},False)
        self.assertEqual(row['cr'],6128)
        self.assertEqual(row['cpu_pct'],31)
        self.assertEqual(row['gpu_pct'],0)
        self.assertEqual(row['cpu_periods'],[PEAK,LOW,LOW])
        self.assertEqual(checked(row['cpu_periods']),(1859,'replaced'))
        self.assertEqual(checked(row['gpu_periods']),(0,'matched'))
        self.assertEqual(calls.count(0xcc),2)
        self.assertEqual(calls.count(0xca),1)
        self.assertFalse(self.ec.log)
        self.assertTrue(core.ALLOW.isdisjoint([0x71,0x89,0xcc,0xca]))

    def test_repeated_peak_is_kept(self):
        row = self.c.tick()
        self.assertEqual(row['cpu_periods'],[PEAK,PEAK])
        self.assertEqual(checked(row['cpu_periods']),(6128,'matched'))
        self.assertEqual(checked([PEAK,LOW,PEAK]),(6128,'matched'))

    def test_disagree_missing_and_limits(self):
        self.assertEqual(checked([0,LOW,PEAK]),(None,'disputed'))
        self.assertEqual(checked([0]),(None,'unavailable'))
        self.assertEqual(checked([1,1]),(None,'disputed'))
        self.assertTrue(core.agree(1900,2000))
        self.assertFalse(core.agree(1899,2000))
        self.assertFalse(core.agree(0,1))

    def test_read_errors_and_out_of_range_percentages(self):
        self.ec.get_once = MagicMock(side_effect=OSError())
        row = self.c.tick()
        self.assertEqual(self.ec.get_once.call_count,4)
        self.assertEqual(row['cpu_periods'],[PEAK])
        self.assertNotIn('gpu_pct',row)
        self.assertEqual(row['cr'],6128)
        del self.ec.get_once
        self.ec.mem[0x89] = 255
        self.assertNotIn('gpu_pct',self.c.tick())

    def test_recheck_cannot_mask_stalled_fan(self):
        now = 0
        c = core.Controller(self.ec,lambda:now)
        self.ec.rpm(0xcc,0)
        self.ec.get_once = lambda addr,n=1: LOW.to_bytes(2,'big') if n==2 else bytes([31])
        row = c.request(dict(op='apply',cpu=core.QUIET_CPU,gpu=core.GPU,policy='quiet-stop'),True)
        self.ec.mem[0x68] = 54
        for now in range(1,14):
            row = c.tick()
            if not row['active']:
                break
        self.assertTrue(row['original'])
        self.assertFalse(row['active'])
        self.assertEqual(self.ec.mem[core.MODE],core.AUTO)


class PowerTests(unittest.TestCase):
    def test_missing_zone_then_wrap_and_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = core.PackagePower()
            p.ZONE = Path(tmp)
            self.assertIsNone(p.read(0))
            (p.ZONE/'name').write_text('package-0')
            (p.ZONE/'max_energy_range_uj').write_text('1000000000')
            energy = p.ZONE/'energy_uj'
            energy.write_text('994000000')
            self.assertIsNone(p.read(1))
            self.assertIsNone(p.read(30))
            energy.write_text('6000000')
            self.assertIsNone(p.read(30.2))
            self.assertEqual(p.read(31),12.0)
            energy.write_text('12000000')
            self.assertIsNone(p.read(35))
            energy.write_text('512000000')
            self.assertIsNone(p.read(36))
            energy.write_text('invalid')
            self.assertIsNone(p.read(37))


def sample(periods, **extra):
    return dict(dict(cpu=39, intel=40, gpu=35, cr=core.fan_rpm(periods[0]),gr=0,
                     active='apply', cpu_periods=periods, gpu_periods=[0,0],
                     cpu_pct=31, gpu_pct=0, quiet_floor=0, watts=7.1), **extra)


class EventTests(unittest.TestCase):
    def test_start_reasons_and_gaps(self):
        for floor, request, ms, count in [(0,None,1000,1),(31,'early',1000,0),
                                        (31,'hot',1000,0),(None,None,1000,0),
                                        (0,None,3100,0)]:
            d=Diagnostics()
            d.observe(sample([0,0]),1,0)
            d.observe(sample([LOW,LOW],quiet_floor=floor,quiet_start=request),2,ms)
            self.assertEqual(d.possible,count)
            self.assertEqual('Possible firmware start' in d.event_text(),bool(count))
            if request:
                self.assertIn(request,d.event_text())

    def test_gpu_and_cpu_events(self):
        d=Diagnostics()
        d.observe(sample([0,0]),1,0)
        d.observe(sample([PEAK,PEAK],gpu_periods=[LOW,PEAK,PEAK]),2,1000)
        self.assertEqual(d.verified_peaks,[6128,6128])
        self.assertIn('GPU start',d.event_text())
        self.assertIn('CPU high startup',d.event_text())
        self.assertIn('GPU recheck',d.event_text())

    def test_window_bounds(self):
        d=Diagnostics()
        for i in range(1,300):
            d.observe(sample([LOW,LOW],quiet_start='hot' if i in (1,15,16) else None),i,i*1000)
        self.assertEqual([[w[0].number,w[-1].number] for w in d.windows],[[1,6],[10,20],[11,21]])
        self.assertEqual(len(d.rows()),6+12+180)
        for i in range(300,330):
            d.observe(sample([0,LOW,PEAK]),i,i*1000)
        self.assertEqual(len(d.windows),MAX_EVENTS)
        self.assertEqual(d.missing,[30,0])
        self.assertIn('disputed',d.event_text())


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=tmp.name
        self.history=RunHistory(tmp.name)

    def test_checked_history_and_csv(self):
        with patch('desktop.run_stats.time.monotonic') as clock:
            for i in range(215):
                clock.return_value=i
                periods = [0,0] if i<10 else [PEAK,LOW,LOW] if i==10 else [LOW,LOW]
                self.history.update(sample(periods),'=1+1')
            self.history.finish()
        run=RunHistory(self.base).completed[0]
        self.assertEqual(self.history.completed[0],run)
        self.assertEqual(run.ranges['cr'],[0,6128])
        self.assertEqual(run.fan.high_ms,1000)
        self.assertEqual(run.checked_fan.high_ms,0)
        self.assertEqual(run.checked_fan.peak,1859)
        self.assertEqual(run.diagnostics.disagreements,[1,0])
        self.assertEqual(run.diagnostics.possible,1)
        self.assertIn('Checked',run.trace_text())
        rows=list(csv.DictReader(io.StringIO(csv_text(run))))
        self.assertEqual(len(rows),215)
        self.assertEqual(len({r['sample'] for r in rows}),215)
        row=rows[10]
        self.assertEqual(row['cpu_period_1'],'78')
        self.assertEqual(row['cpu_raw_rpm'],'6128')
        self.assertEqual(row['cpu_checked_rpm'],'1859')
        self.assertEqual(row['cpu_check'],'replaced')
        self.assertEqual(row['package_w'],'7.1')
        self.assertEqual(row['profile'],"'=1+1")
        self.assertNotIn(None,row)
        self.assertIn('CPU recheck',row['events'])

    def test_corrupt_history_protected(self):
        self.history.update(sample([0,0]),'Quiet')
        self.history.finish()
        path=self.history.path
        data=json.loads(path.read_text())
        data[0]['diagnostics']['recent'][0][9]=[99999]
        path.write_text(json.dumps(data))
        loaded=RunHistory(self.base)
        self.assertFalse(loaded.writable)
        self.assertFalse(loaded.completed)

    def test_legacy_export(self):
        self.history.update(dict(cpu=40,gpu=32,cr=1859,gr=0,active='test'),'Quiet')
        self.history.finish()
        row=next(csv.DictReader(io.StringIO(csv_text(RunHistory(self.base).completed[0]))))
        self.assertEqual(row['cpu_raw_rpm'],'1859')
        self.assertNotIn('cpu_checked_rpm',row)

    @unittest.skipUnless(test_close.gi,'Requires PyGObject')
    def test_export_dialog(self):
        g=test_close.gui
        app=g.DragonBreath(False)
        app.run_note=MagicMock()
        self.history.update(sample([PEAK,PEAK]),'Quiet')
        run=self.history.current
        dest=Path(self.base)/'results.csv'
        with patch.object(g.threading,'Thread') as worker, patch.object(g.GLib,'idle_add'):
            app.export_run(run)
            dialog=app.export_dialog
            dialog.get_file.return_value.get_path.return_value=str(dest)
            app.export_response(dialog,g.Gtk.ResponseType.ACCEPT,run)
            worker.call_args.kwargs['target']()
            self.assertEqual(dest.read_bytes(),csv_text(run).encode())
            self.assertIsNone(app.export_dialog)
            worker.reset_mock()
            app.export_response(dialog,g.Gtk.ResponseType.CANCEL,run)
            worker.assert_not_called()
