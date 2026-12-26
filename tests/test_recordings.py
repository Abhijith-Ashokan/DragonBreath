"""Full-session recording, snapshot isolation and backwards compatibility."""
import csv
import gzip
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from desktop.diagnostics import csv_snapshot, csv_text, write_csv
from desktop.preferences import atomic_output
from desktop.run_stats import RunHistory
from tests.test_diagnostics import LOW, sample


class RecordingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.history = RunHistory(self.root)

    def send(self, count):
        for i in range(count):
            periods = [LOW, LOW] if i % 4 else [0, 0]
            self.history.update(sample(periods, watts=round((i % 115)/10, 1)), 'Quiet')

    def test_snapshot_while_running_then_restart(self):
        self.send(681)
        run = self.history.current
        self.assertEqual(len(run.diagnostics.recent), 180)
        self.assertFalse(self.history.path.exists())
        self.assertFalse(self.history.folder.exists())
        snapshot = csv_snapshot(run)
        self.send(150)
        self.history.finish()
        output = io.StringIO(newline='')
        write_csv(output, snapshot)
        rows = list(csv.DictReader(io.StringIO(output.getvalue())))
        self.assertEqual([int(row['sample']) for row in rows], list(range(1, 682)))
        self.assertEqual(rows[92]['package_w'], '9.2')
        loaded = RunHistory(self.root).completed[0]
        self.assertFalse(loaded.partial_export())
        self.assertEqual(loaded._archive_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(loaded.samples, 831)
        self.assertEqual(len(csv_text(loaded).splitlines()), 832)
        self.assertEqual(csv_text(run), csv_text(loaded))

    def assert_finished(self, before, run, reason):
        rows=list(csv.DictReader(io.StringIO(before)))
        self.assertTrue(all(row['end_reason']=='' for row in rows))
        self.assertEqual([dict(row,end_reason=reason) for row in rows],
                         list(csv.DictReader(io.StringIO(csv_text(run)))))

    def test_exact_chunk_and_history_boundaries(self):
        for n in (180, 181, 255, 256, 257, 512):
            with self.subTest(n=n):
                self.send(n)
                before = csv_text(self.history.current)
                self.history.finish(interrupted=True)
                loaded = RunHistory(self.root).completed[0]
                self.assertEqual(bool(loaded.archive), n > 180)
                self.assertTrue(loaded.interrupted)
                self.assertFalse(loaded.partial_export())
                self.assert_finished(before,loaded,'interrupted')
                self.assertEqual(len(before.splitlines()), n+1)

    def test_partial_legacy_data_stays_available(self):
        self.send(681)
        self.history.finish()
        rows = json.loads(self.history.path.read_text())
        rows[0].pop('archive')
        self.history.path.write_text(json.dumps(rows))
        legacy = RunHistory(self.root).completed[0]
        self.assertTrue(legacy.partial_export())
        self.assertEqual(len(csv_text(legacy).splitlines()), 1+len(legacy.diagnostics.rows()))

    def test_invalid_archive_id_rejected(self):
        self.send(200)
        self.history.finish()
        data = json.loads(self.history.path.read_text())
        data[0]['archive'] = '../other'
        self.history.path.write_text(json.dumps(data))
        self.assertFalse(RunHistory(self.root).writable)

    def test_missing_truncated_or_malformed_file_never_overwrites_export(self):
        self.send(300)
        self.history.finish()
        run = RunHistory(self.root).completed[0]
        path = run._archive_path
        dest = self.root/'existing.csv'
        dest.write_text('keep')
        good = path.read_bytes()
        first = gzip.decompress(good).splitlines()[0]
        for data in (good[:-9], gzip.compress(first+b'\n'), gzip.compress(b'bad\n'),
                     gzip.compress(first+b'\n'+first+b'\n'), None):
            if data is None:
                path.unlink()
            else:
                path.write_bytes(data)
            with self.assertRaises((ValueError, OSError)):
                with atomic_output(dest) as out:
                    write_csv(out, csv_snapshot(run))
            self.assertEqual(dest.read_text(), 'keep')

    def test_retry_after_disk_error(self):
        self.send(300)
        before = csv_text(self.history.current)
        with patch('desktop.run_stats.atomic_output', side_effect=OSError('full')):
            self.history.finish()
        self.assertTrue(self.history.error)
        self.assert_finished(before,self.history.completed[0],'completed')
        self.send(5)
        self.history.finish()
        self.assertFalse(self.history.error)
        self.assert_finished(before,RunHistory(self.root).completed[1],'completed')

    def test_prune_only_after_successful_index_write(self):
        with patch('desktop.run_stats.LIMIT', 2):
            for _ in range(2):
                self.send(200)
                self.history.finish()
            old = self.history.completed[-1]._archive_path
            other = self.history.folder/'other.gz'
            other.write_bytes(b'untouched')
            self.send(200)
            with patch('desktop.run_stats.atomic_text', side_effect=OSError('full')):
                self.history.finish()
            self.assertTrue(old.exists())
            self.assertTrue(csv_text(RunHistory(self.root).completed[-1]))
            self.send(200)
            self.history.finish()
            self.assertFalse(old.exists())
            self.assertEqual(len(list(self.history.folder.glob('*.jsonl.gz'))), 2)
            self.assertEqual(other.read_bytes(), b'untouched')
