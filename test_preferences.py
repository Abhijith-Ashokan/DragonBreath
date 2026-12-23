from pathlib import Path
import tempfile
import unittest

from controller import CPU,GPU
from preferences import Preferences,START


class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.prefs=Preferences(Path(folder.name))

    def test_roundtrip(self):
        self.prefs.save('Study', [CPU,GPU])
        self.assertEqual(self.prefs.load(), {'Study':[list(CPU),list(GPU)]})
        self.assertEqual(self.prefs.path.stat().st_mode & 0o777, 0o600)
        self.prefs.remove('Study')
        self.assertEqual(self.prefs.load(),{})

    def test_invalid_names(self):
        for name in ['quiet','Steady','CUSTOM','', 'x'*33,'space ','\n']:
            with self.assertRaises(ValueError):
                self.prefs.save(name,[CPU,GPU])

    def test_collision(self):
        self.prefs.save('Study',[CPU,GPU])
        with self.assertRaises(ValueError):
            self.prefs.save('study',[CPU,GPU])

    def test_bad_file_preserved(self):
        self.prefs.path.parent.mkdir()
        self.prefs.path.write_text('{')
        with self.assertRaises(ValueError):
            self.prefs.save('Study',[CPU,GPU])
        self.assertEqual(self.prefs.path.read_text(),'{')

    def test_speeds(self):
        with self.assertRaises(ValueError):
            self.prefs.save('Low',[[10]*7,GPU])
        with self.assertRaises(ValueError):
            self.prefs.save('High',[CPU,[101]*7])

    def test_login(self):
        self.assertFalse(self.prefs.login.exists())
        self.prefs.startup(True)
        self.assertEqual(self.prefs.login.read_text(),START)
        self.assertIn('Exec=/usr/bin/dragonbreath\n',START)
        self.prefs.startup(False)
        self.assertFalse(self.prefs.login.exists())

    def test_foreign_login(self):
        self.prefs.startup(True)
        self.prefs.login.write_text('other')
        with self.assertRaises(ValueError):
            self.prefs.startup(False)
        self.assertEqual(self.prefs.login.read_text(),'other')
