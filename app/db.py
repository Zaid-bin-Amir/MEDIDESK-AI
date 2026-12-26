"""SQLite storage. One shared connection guarded by a lock."""
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, channel TEXT NOT NULL, phone TEXT,
  state TEXT NOT NULL, data TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
  sender TEXT NOT NULL, body TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS appointments (
  ref TEXT PRIMARY KEY, session_id TEXT, doctor_id TEXT NOT NULL,
  branch_id TEXT NOT NULL, start_utc TEXT NOT NULL, patient_name TEXT NOT NULL,
  phone TEXT NOT NULL, id_hash TEXT NOT NULL, id_last4 TEXT NOT NULL,
  channel TEXT NOT NULL, language TEXT NOT NULL, status TEXT NOT NULL,
  reminded_24h INTEGER NOT NULL DEFAULT 0, reminded_2h INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
  ON appointments(doctor_id, start_utc) WHERE status != 'cancelled';
CREATE TABLE IF NOT EXISTS processed_messages (id TEXT PRIMARY KEY, created_at REAL NOT NULL);
"""


class Database:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def run(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params).rowcount

    def all(self, sql, params=()):
        with self.lock:
            return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def close(self):
        self.conn.close()
