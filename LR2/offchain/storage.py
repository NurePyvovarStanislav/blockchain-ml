"""Content-addressed SQLite storage. Never parse or reserialize an imported file."""

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def sha256(payload: bytes) -> str:
    """The same 32 bytes as Solidity bytes32, represented as RPC hex."""
    return "0x" + hashlib.sha256(payload).hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(chunk)
    return "0x" + digest.hexdigest()


@contextmanager
def open_store(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError("SQLite WAL is unavailable")
        db.execute("""
            CREATE TABLE IF NOT EXISTS objects (
                sha256 BLOB PRIMARY KEY CHECK (
                    typeof(sha256) = 'blob' AND length(sha256) = 32
                ),
                payload BLOB NOT NULL CHECK (typeof(payload) = 'blob')
            ) WITHOUT ROWID
        """)
        with db:
            yield db
    finally:
        db.close()


def _key(digest: str) -> bytes:
    if not digest.startswith("0x") or len(digest) != 66:
        raise ValueError("Expected 0x followed by 64 hex digits")
    key = bytes.fromhex(digest[2:])
    if len(key) != 32:
        raise ValueError("Invalid SHA-256")
    return key


def get(db: sqlite3.Connection, digest: str) -> bytes:
    """Read by trusted hash. A missing or damaged row is never exported."""
    row = db.execute("SELECT payload FROM objects WHERE sha256 = ?",
                     (_key(digest),)).fetchone()
    if row is None:
        raise KeyError(f"Missing object {digest}")
    if sha256(row[0]) != digest.lower():
        raise ValueError(f"Corrupt object {digest}")
    return row[0]


def put(db: sqlite3.Connection, payload: bytes) -> str:
    """Idempotent insert. An existing corrupt value must not be silently replaced."""
    digest = sha256(payload)
    db.execute("""
        INSERT INTO objects (sha256, payload) VALUES (?, ?)
        ON CONFLICT(sha256) DO NOTHING
    """, (_key(digest), payload))
    if get(db, digest) != payload:
        raise ValueError("Different bytes under the same SHA-256")
    return digest
