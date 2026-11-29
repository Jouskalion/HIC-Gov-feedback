"""SQLite connections and application database initialization."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import current_app, g

from server.seed import seed_data as _seed_data

TZ = timezone(timedelta(hours=8))


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def init_db(path, seed=True):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(schema)
        if seed:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                seed_data(db)


def seed_data(db):
    _seed_data(db, datetime.now(TZ))
