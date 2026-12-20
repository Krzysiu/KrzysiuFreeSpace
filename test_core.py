import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from core import Sample, Store, folder_size, format_size, measure, normalize_folders, relative_time


class CoreTests(unittest.TestCase):
    def test_sizes_and_relative_time(self):
        self.assertEqual(format_size(0), '0 B')
        self.assertEqual(format_size(298), '298 B')
        self.assertEqual(format_size(1024), '1 KiB')
        self.assertEqual(format_size(5 * 1024**3), '5 GiB')
        self.assertEqual(format_size(-1024, True), '-1 KiB')
        self.assertEqual(format_size(1024, True), '+1 KiB')
        self.assertEqual(relative_time(100, 220), '2 minutes ago')

    def test_normalize_and_drive_isolation(self):
        self.assertEqual(normalize_folders(['D:/junk/sub', 'd:/junk', 'D:/JUNK', 'C:/junk']), ['C:\\junk', 'D:\\junk'])
        for path in ('C:\\', 'relative', 'C:\\$Recycle.Bin', '\\\\server\\share\\folder'):
            with self.assertRaises(ValueError):
                normalize_folders([path])

    def test_scan_deduplicates_hardlinks_and_missing_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'one').write_bytes(b'x' * 100)
            (root / 'sub').mkdir()
            (root / 'sub' / 'two').write_bytes(b'y' * 200)
            os.link(root / 'one', root / 'duplicate')
            self.assertEqual(folder_size([root, root / 'sub', root / 'missing']), 300)
            with self.assertRaises(InterruptedError):
                folder_size([root], lambda: True)

    def test_persistence_profiles_markers_and_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'history.db'
            store = Store(path)
            c = store.session('C', True, ['D:\\junk'], True)
            d = store.session('D', True, ['D:\\junk'], True)
            store.add(c, Sample(100, 1000, 10))
            store.add(d, Sample(101, 2000, 20, 300))
            store.mark(d, Sample(102, 2500, 20, 300))
            store.close()
            store = Store(path)
            self.assertEqual(store.session('C', True, [], True), c)
            self.assertEqual(store.session('D', True, ['D:\\junk'], True), d)
            self.assertEqual(store.history(c)[0].total, 1010)
            self.assertEqual(store.history(d)[0].total, 2320)
            self.assertEqual(store.markers(d), [(101, 2320), (102, 2820)])
            self.assertNotEqual(store.session('D', False, ['D:\\junk'], True), d)
            self.assertNotEqual(store.session('C', True, [], False), c)
            store.close()

    def test_restoring_missing_marker_uses_earliest_reading(self):
        store = Store(':memory:')
        sid = store.session('D', True, [], False)
        store.add(sid, Sample(10, 100, 50, 25))
        store.add(sid, Sample(20, 300))
        with store.db:
            store.db.execute('DELETE FROM markers WHERE session=?', (sid,))
        self.assertEqual(store.session('D', True, [], True), sid)
        self.assertEqual(store.markers(sid), [(10, 175)])
        store.close()

    def test_legacy_import_is_once_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.db'
            db = sqlite3.connect(path)
            db.executescript("CREATE TABLE samples(id INTEGER PRIMARY KEY, drive TEXT, timestamp REAL, free INTEGER, recycled INTEGER);"
                             "INSERT INTO samples VALUES(1,'D',100,500,200);")
            db.close()
            for _ in range(2):
                store = Store(path)
                sid = store.session('D', True, [], True)
                self.assertEqual(store.history(sid), [Sample(100, 500, 200)])
                self.assertEqual(len(store.markers(sid)), 1)
                store.close()

    def test_bin_off_does_not_load_shell_and_folders_stay_on_drive(self):
        class Query:
            def __call__(self, root, available, total, free):
                free._obj.value = 1000
                return True
        class Kernel:
            GetDiskFreeSpaceExW = Query()
        with patch('core.ctypes.WinDLL', return_value=Kernel()) as dll, patch('core.folder_size', return_value=250) as scan:
            result = measure('D', False, ['C:\\junk', 'D:\\junk'])
            self.assertEqual(result.total, 1250)
            self.assertEqual(result.recycled, 0)
            self.assertEqual(scan.call_args.args[0], ['D:\\junk'])
            self.assertEqual(dll.call_count, 1)


class ExtremeTests(unittest.TestCase):
    def detector(self):
        import copy
        from core import DEFAULTS, Extremes
        config = copy.deepcopy(DEFAULTS)
        config['delay'] = 3
        for rule in config['alerts'].values():
            rule.update(ticks=20, mb=50000)
        return Extremes(config)

    def test_bin_threshold_at_end_of_twenty_intervals(self):
        detector = self.detector()
        for i in range(21):
            moved = i * 2500 * 1024**2
            detector.feed(Sample(i * 3, 100 + moved, 50000 * 1024**2 - moved))
        self.assertEqual(detector.events, [(60, 'Bin emptied')])

    def test_rise_drop_gap_and_repeat_suppression(self):
        detector = self.detector()
        for i, gb in enumerate([0, 51, 52, 60, 9, 8]):
            detector.feed(Sample(i * 3, gb * 1000 * 1024**2))
        detector.feed(Sample(3600, 100 * 1000 * 1024**2))
        self.assertEqual(detector.events, [(3, 'Rise'), (12, 'Drop')])

    def test_slow_changes_do_not_trigger(self):
        detector = self.detector()
        for i in range(100):
            detector.feed(Sample(i * 3, i * 2 * 1000 * 1024**2))
        self.assertFalse(detector.events)


if __name__ == '__main__':
    unittest.main()
