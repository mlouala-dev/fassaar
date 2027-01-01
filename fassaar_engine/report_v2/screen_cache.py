"""Persist only validated segment identifiers and a fingerprint of their input."""
import hashlib
import json
import os
import random
import sqlite3
import time
import warnings
from contextlib import contextmanager, closing
from pathlib import Path
from .. import _cache_directory


def fingerprint(model, guide, payload):
    # Target language and translation provider are intentionally absent. Include
    # reference order because it is visible to the decision model.
    data = ["segments/1", model, guide, list(payload["references"]), payload]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def location():
    override = os.getenv("FASSAAR_PRESELECTION_CACHE", "").strip()
    if override.lower() == "off":
        return None
    if override:
        return Path(override)
    decisions = os.getenv("FASSAAR_DECISIONS")
    folder = Path(decisions).parent if decisions else _cache_directory()
    return folder/"preselection.sqlite"


_BUSY_TIMEOUT = 15
_MAX_RETRIES = 3


def _retry(operation):
    """Retry only transient SQLite lock errors, including extended BUSY/LOCKED codes."""
    for attempt in range(_MAX_RETRIES + 1):
        try:
            return operation()
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorcode", 0)
            if (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == _MAX_RETRIES:
                raise
            delay = 0.1 * (2 ** attempt)
            time.sleep(random.uniform(delay, 1.5 * delay))


def _warn(action, exc):
    code = getattr(exc, "sqlite_errorcode", None)
    label = getattr(exc, "sqlite_errorname", type(exc).__name__)
    detail = f"{label} ({code})" if code is not None else label
    warnings.warn(f"Preselection cache {action}: {detail}: {exc}", stacklevel=2)


def _connect(path):
    db = sqlite3.connect(path, timeout=_BUSY_TIMEOUT, isolation_level=None)
    try:
        # WAL persists. Only request the exclusive mode transition for an old or new DB.
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        if mode != "wal":
            mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode != "wal":
                warnings.warn(f"Preselection cache WAL unavailable, journal mode is {mode}")
        db.execute("CREATE TABLE IF NOT EXISTS gemma_selections "
                   "(key TEXT PRIMARY KEY, decisions TEXT NOT NULL) WITHOUT ROWID")
        return db
    except BaseException:
        # Do not keep a connection or schema lock open while backing off.
        db.close()
        raise


@contextmanager
def open_cache():
    path = location()
    if path is None:
        yield None
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        db = _retry(lambda: _connect(path))
    except (OSError, sqlite3.Error) as exc:
        _warn("unavailable", exc)
        yield None
        return
    with closing(db):
        yield db


def read(db, key):
    if db is not None:
        try:
            row = _retry(lambda: db.execute(
                "SELECT decisions FROM gemma_selections WHERE key=?", (key,)
            ).fetchone())
            return json.loads(row[0]) if row else None
        except sqlite3.Error as exc:
            _warn("read failed", exc)
        except (TypeError, ValueError):
            return None


def write(db, key, decisions):
    if db is not None:
        params = (key, json.dumps(decisions, separators=(",", ":")))
        try:
            _retry(lambda: db.execute("INSERT OR REPLACE INTO gemma_selections VALUES(?,?)", params))
        except sqlite3.Error as exc:
            _warn("write failed", exc)
