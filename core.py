"""Windows measurements, settings and session storage for KrzysiuFreeSpace."""
from translations import tr
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import ntpath
import os
from pathlib import Path
import sqlite3
import stat
import time


@dataclass(frozen=True)
class Sample:
    timestamp: float
    free: int
    recycled: int = 0
    ignored: int = 0

    @property
    def total(self):
        return self.free + self.recycled + self.ignored


def format_size(value, signed=False):
    sign = ('+' if value > 0 else '-') if signed and value else ('-' if value < 0 else '')
    number = abs(value)
    units = tr('units')
    index = 0
    while number >= 1024 and index < len(units) - 1:
        number /= 1024
        index += 1
    text = f'{number:.2f}'.rstrip('0').rstrip('.') if index else str(int(number))
    return tr('size', sign=sign, number=text, unit=units[index])


def relative_time(timestamp, now=None):
    seconds = max(0, int((time.time() if now is None else now) - timestamp))
    if seconds < 5:
        return tr('just_now')
    for scale, label in ((86400, 'day'), (3600, 'hour'), (60, 'minute'), (1, 'second')):
        if seconds >= scale:
            count = seconds // scale
            return tr(label if count == 1 else label + 's', count=count)


class RecycleInfo(ctypes.Structure):
    _pack_ = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 1
    _fields_ = [('cbSize', wintypes.DWORD), ('size', ctypes.c_int64), ('items', ctypes.c_int64)]


def drive_root(letter):
    letter = letter.upper().rstrip(':\\')
    if len(letter) != 1 or not 'A' <= letter <= 'Z':
        raise ValueError(tr('invalid_drive_letter'))
    return letter + ':\\'


def drives():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetLogicalDrives.restype = wintypes.DWORD
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    mask = kernel.GetLogicalDrives()
    return [chr(65 + i) for i in range(26) if mask & (1 << i)
            and kernel.GetDriveTypeW(drive_root(chr(65 + i))) in (2, 3)]


def normalize_folders(paths):
    """Reject roots/recycle storage; collapse duplicates and nested folders."""
    result = []
    for raw in paths:
        path = ntpath.normpath(raw)
        drive, tail = ntpath.splitdrive(path)
        if len(drive) != 2 or drive[1] != ':' or not tail.startswith('\\') or tail == '\\':
            raise ValueError(tr('choose_a_folder_on_a'))
        if '$recycle.bin' in path.casefold().split('\\'):
            raise ValueError(tr('use_the_recycle_bin_option'))
        path = drive.upper() + tail
        key = path.casefold()
        if any(key == p.casefold() or key.startswith(p.casefold() + '\\') for p in result):
            continue
        result = [p for p in result if not p.casefold().startswith(key + '\\')]
        result.append(path)
    return sorted(result, key=str.casefold)


def folder_size(paths, cancelled=lambda: False):
    """Logical bytes, no reparse points; count hard links once across selected folders."""
    total, seen = 0, set()
    stack = list(paths)
    while stack:
        if cancelled():
            raise InterruptedError(tr('measurement_cancelled'))
        path = stack.pop()
        try:
            info = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            continue  # A folder/file can disappear during cleanup.
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(path) as entries:
                stack.extend(entry.path for entry in entries)
        elif stat.S_ISREG(info.st_mode):
            identity = (info.st_dev, info.st_ino) if info.st_ino else os.path.normcase(path)
            if identity not in seen:
                seen.add(identity)
                total += info.st_size
    return total


def measure(letter, include_bin=True, folders=(), cancelled=lambda: False):
    root = drive_root(letter)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    free, total, available = (ctypes.c_uint64() for _ in range(3))
    query = kernel.GetDiskFreeSpaceExW
    query.argtypes = [wintypes.LPCWSTR] + [ctypes.POINTER(ctypes.c_uint64)] * 3
    query.restype = wintypes.BOOL
    if not query(root, ctypes.byref(available), ctypes.byref(total), ctypes.byref(free)):
        raise ctypes.WinError(ctypes.get_last_error())
    recycled = 0
    if include_bin:
        query_bin = ctypes.WinDLL('shell32').SHQueryRecycleBinW
        query_bin.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(RecycleInfo)]
        query_bin.restype = ctypes.c_long
        info = RecycleInfo()
        info.cbSize = ctypes.sizeof(info)
        result = query_bin(root, ctypes.byref(info))
        if result != 0:
            raise OSError(tr('bin_error', root=root, code=result & 0xffffffff))
        recycled = info.size
    selected = [p for p in normalize_folders(folders) if ntpath.splitdrive(p)[0].upper() == root[:2]]
    ignored = folder_size(selected, cancelled)
    return Sample(time.time(), free.value, recycled, ignored)


ALERTS = {
    'Rise': dict(enabled=True, ticks=20, mb=500, color='#22c55e', icon='balloon'),
    'Drop': dict(enabled=True, ticks=20, mb=500, color='#ef4444', icon='freed'),
    'Bin emptied': dict(enabled=True, ticks=20, mb=500, color='#389aff', icon='bin'),
}


class Extremes:
    """Compare each reading with the most extreme baseline in the preceding N intervals."""
    def __init__(self, config):
        from collections import deque
        self.rules = config['alerts']
        self.queues = {key: deque() for key in self.rules}
        self.active = set()
        self.previous = None
        self.index = 0
        self.max_gap = config['delay'] * 2.5
        self.events = []

    def feed(self, sample):
        if self.previous and sample.timestamp - self.previous.timestamp > self.max_gap:
            self.active.clear()
            for queue in self.queues.values():
                queue.clear()
        for key, rule in self.rules.items():
            if not rule['enabled']:
                continue
            queue = self.queues[key]
            while queue and queue[0][0] < self.index - rule['ticks']:
                queue.popleft()
            # A bin transfer changes actual free space but leaves the cleanup total stable.
            value = {'Rise': sample.total, 'Drop': -sample.total,
                     'Bin emptied': -sample.recycled}[key]
            threshold = rule['mb'] * 1024**2
            hit = bool(queue and value - queue[0][1] >= threshold)
            if hit and key == 'Bin emptied':
                hit = sample.free > queue[0][2]
            if hit and key not in self.active:
                self.events.append((sample.timestamp, key))
                self.active.add(key)
            elif not hit:
                self.active.discard(key)
            while queue and queue[-1][1] >= value:
                queue.pop()
            queue.append((self.index, value, sample.free))
        self.index += 1
        self.previous = sample


DEFAULTS = {'window_minutes': 60, 'alerts': ALERTS, 'delay': 5.0, 'include_bin': True, 'folders': [], 'startup': 'ask', 'language': 'en_US',
            'theme': 'dark', 'selected': ['C'], 'colors': {}, 'close_action': 'ask'}


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY, drive TEXT NOT NULL, started REAL NOT NULL,
                profile TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY, session INTEGER NOT NULL, timestamp REAL NOT NULL,
                free INTEGER NOT NULL, recycled INTEGER NOT NULL, ignored INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS readings_session ON readings(session, id);
            CREATE INDEX IF NOT EXISTS readings_time ON readings(session,timestamp);
            CREATE TABLE IF NOT EXISTS markers (
                id INTEGER PRIMARY KEY, session INTEGER NOT NULL, timestamp REAL NOT NULL,
                value INTEGER NOT NULL);
        ''')
        self.migrate_legacy()

    def migrate_legacy(self):
        exists = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='samples'").fetchone()
        if not exists or self.get('legacy_imported', ''):
            return
        with self.db:
            for (letter,) in self.db.execute('SELECT DISTINCT drive FROM samples').fetchall():
                rows = self.db.execute('SELECT timestamp,free,recycled FROM samples WHERE drive=? ORDER BY id', (letter,)).fetchall()
                sid = self.db.execute('INSERT INTO sessions(drive,started,profile) VALUES (?,?,?)',
                                      (letter, rows[0][0], self.profile(True, []))).lastrowid
                self.db.executemany('INSERT INTO readings(session,timestamp,free,recycled,ignored) VALUES (?,?,?,?,0)',
                                    [(sid, *row) for row in rows])
                self.db.execute('INSERT INTO markers(session,timestamp,value) VALUES (?,?,?)',
                                (sid, rows[0][0], rows[0][1] + rows[0][2]))
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('legacy_imported','1')")

    @staticmethod
    def profile(include_bin, folders):
        return json.dumps([include_bin, normalize_folders(folders)], sort_keys=True)

    def config(self):
        config = json.loads(json.dumps(DEFAULTS))
        raw = self.get('config_v2', '')
        if raw:
            config.update(json.loads(raw))
        else:
            config['delay'] = float(self.get('delay', '5'))
            config['selected'] = [self.get('drive', 'C')]
        return config

    def session(self, letter, include_bin, folders, restore):
        folders = [p for p in folders if ntpath.splitdrive(p)[0].upper() == letter + ':']
        profile = self.profile(include_bin, folders)
        row = self.db.execute('SELECT id,profile FROM sessions WHERE drive=? ORDER BY id DESC LIMIT 1', (letter,)).fetchone()
        if restore and row and row[1] == profile:
            with self.db:
                self.ensure_baseline(row[0])
            return row[0]
        with self.db:
            return self.db.execute('INSERT INTO sessions(drive,started,profile) VALUES (?,?,?)',
                                   (letter, time.time(), profile)).lastrowid

    def add(self, sid, sample, manual=False):
        with self.db:
            self.db.execute('INSERT INTO readings(session,timestamp,free,recycled,ignored) VALUES (?,?,?,?,?)',
                            (sid, sample.timestamp, sample.free, sample.recycled, sample.ignored))
            self.ensure_baseline(sid)
            if manual:
                self.db.execute("""
                    INSERT INTO markers(session,timestamp,value) SELECT ?,?,?
                    WHERE NOT EXISTS (SELECT 1 FROM markers WHERE session=? AND timestamp=?)
                """, (sid, sample.timestamp, sample.total, sid, sample.timestamp))

    def ensure_baseline(self, sid):
        """Use the first saved reading even if the chart only shows a later window."""
        self.db.execute("""
            INSERT INTO markers(session,timestamp,value)
            SELECT session,timestamp,free+recycled+ignored FROM readings
            WHERE session=? AND NOT EXISTS (SELECT 1 FROM markers WHERE session=?)
            ORDER BY id LIMIT 1
        """, (sid, sid))

    def recent(self, sid, cutoff, ticks):
        # Warm up rolling comparisons before the left edge of the chart.
        rows = self.db.execute("""
            SELECT timestamp,free,recycled,ignored FROM readings WHERE session=? AND timestamp>=?
            ORDER BY timestamp,id""", (sid, cutoff)).fetchall()
        before = self.db.execute("""
            SELECT timestamp,free,recycled,ignored FROM readings WHERE session=? AND timestamp<?
            ORDER BY timestamp DESC,id DESC LIMIT ?""", (sid, cutoff, ticks + 1)).fetchall()
        return [Sample(*row) for row in reversed(before)], [Sample(*row) for row in rows]

    def history(self, sid, limit=10000):
        rows = self.db.execute('SELECT timestamp,free,recycled,ignored FROM readings WHERE session=? ORDER BY id DESC LIMIT ?',
                               (sid, limit)).fetchall()
        return [Sample(*row) for row in reversed(rows)]

    def markers(self, sid):
        return self.db.execute('SELECT timestamp,value FROM markers WHERE session=? ORDER BY id', (sid,)).fetchall()

    def mark(self, sid, sample):
        with self.db:
            self.db.execute('INSERT INTO markers(session,timestamp,value) VALUES (?,?,?)',
                            (sid, sample.timestamp, sample.total))

    def get(self, key, default):
        row = self.db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return row[0] if row else default

    def set(self, key, value):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, str(value)))

    def close(self):
        self.db.close()
