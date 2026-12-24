import base64
import ctypes
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, source TEXT UNIQUE, title TEXT NOT NULL, description TEXT NOT NULL,
    video TEXT, cover TEXT, state TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1,
    privacy TEXT NOT NULL DEFAULT 'public', audience INTEGER NOT NULL DEFAULT 0,
    notify INTEGER NOT NULL DEFAULT 1, schedule TEXT,
    channel TEXT, youtube_id TEXT, published TEXT, remote_privacy TEXT, remote_state TEXT,
    tags TEXT, session TEXT, progress INTEGER NOT NULL DEFAULT 0, message TEXT,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS snapshots (
    video_id TEXT NOT NULL, checked TEXT NOT NULL, views INTEGER, likes INTEGER, comments INTEGER,
    PRIMARY KEY (video_id, checked)
);
CREATE TABLE IF NOT EXISTS ideas (
    video_id TEXT PRIMARY KEY, title TEXT NOT NULL, channel TEXT NOT NULL, saved TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def windows_protect(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    api = ctypes.windll.crypt32
    call = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not call(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(output)):
        raise OSError('Windows не смог открыть данные Google для этого пользователя.')
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        local_free = ctypes.windll.kernel32.LocalFree
        local_free.argtypes = [ctypes.c_void_p]
        local_free.restype = ctypes.c_void_p
        local_free(output.data)


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.media = self.path / 'media'
        self.media.mkdir(parents=True, exist_ok=True)
        self.database = self.path / 'studio.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
            cols = {row[1] for row in db.execute('PRAGMA table_info(jobs)')}
            for name, kind in (('tags', 'TEXT'), ('auto', 'INTEGER NOT NULL DEFAULT 0'),
                               ('auto_attempts', 'INTEGER NOT NULL DEFAULT 0'), ('auto_next', 'TEXT'),
                               ('target', "TEXT NOT NULL DEFAULT 'youtube_ru'"), ('remote_url', 'TEXT'),
                               ('crosspost_group', 'TEXT'), ('qc_report', 'TEXT')):
                if name not in cols:
                    db.execute(f'ALTER TABLE jobs ADD COLUMN {name} {kind}')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, sql, args=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def one(self, sql, args=()):
        return next(iter(self.rows(sql, args)), None)

    def execute(self, sql, args=()):
        with self.connect() as db:
            return db.execute(sql, args).rowcount

    def get(self, name, default=None, secret=False):
        row = self.one('SELECT value FROM settings WHERE name=?', (name,))
        if not row:
            return default
        value = row['value']
        if secret:
            value = windows_protect(base64.b64decode(value), decrypt=True)
        return json.loads(value)

    def set(self, name, value, secret=False):
        if value is None:
            self.execute('DELETE FROM settings WHERE name=?', (name,))
            return
        encoded = json.dumps(value, ensure_ascii=False)
        if secret:
            if os.name != 'nt':
                raise OSError('Сохранение ключей в этой сборке поддерживается на Windows.')
            encoded = base64.b64encode(windows_protect(encoded.encode())).decode()
        self.execute('INSERT INTO settings (name,value) VALUES (?,?) '
                     'ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, encoded))

    def job(self, id):
        return self.one('SELECT * FROM jobs WHERE id=?', (id,))

    def update_job(self, db, id, fields):
        assignments = ', '.join(f'{name}=?' for name in fields)
        db.execute(f'UPDATE jobs SET {assignments},updated=CURRENT_TIMESTAMP WHERE id=?',
                   (*fields.values(), id))
