"""SQLite storage. One connection; no `await` happens inside a transaction."""
import os
import sqlite3
import threading
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  address TEXT NOT NULL DEFAULT '', city TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  diet TEXT NOT NULL CHECK(diet IN ('veg','jain','eggetarian','nonveg')),
  allergens TEXT NOT NULL DEFAULT '[]', budget INTEGER NOT NULL DEFAULT 500);
CREATE TABLE IF NOT EXISTS tokens(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurants(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, cuisine TEXT NOT NULL,
  rating REAL NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, is_open INTEGER NOT NULL,
  opens TEXT, closes TEXT, description TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS dishes(
  id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id), name TEXT NOT NULL,
  cuisine TEXT NOT NULL, diet_class TEXT NOT NULL, jain INTEGER NOT NULL, spice INTEGER NOT NULL,
  allergens TEXT NOT NULL, price INTEGER NOT NULL, prep_min INTEGER NOT NULL, rating REAL NOT NULL);
CREATE INDEX IF NOT EXISTS dishes_by_restaurant ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS cart_items(
  user_id INTEGER NOT NULL REFERENCES users(id), dish_id TEXT NOT NULL REFERENCES dishes(id),
  qty INTEGER NOT NULL CHECK(qty > 0), PRIMARY KEY(user_id, dish_id));
CREATE TABLE IF NOT EXISTS confirmations(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), cart_hash TEXT NOT NULL,
  total INTEGER NOT NULL, expires_at REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), restaurant_id TEXT NOT NULL,
  items TEXT NOT NULL, total INTEGER NOT NULL, placed_at REAL NOT NULL, eta_min INTEGER NOT NULL,
  cancelled_at REAL);
"""

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(os.getenv("DB_PATH", "twiggy.db"), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
    return _conn


def query(sql: str, *args) -> list[sqlite3.Row]:
    with _lock:
        return connect().execute(sql, args).fetchall()


def one(sql: str, *args) -> sqlite3.Row | None:
    rows = query(sql, *args)
    return rows[0] if rows else None


@contextmanager
def tx():
    with _lock:
        conn = connect()
        with conn:
            yield conn
