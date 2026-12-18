"""SQLite records immutable bytes and public transaction metadata only."""
import json
import sqlite3

from .decision import require, sha


def connect(folder):
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "oracle.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS jobs (
            job TEXT PRIMARY KEY, data_hash TEXT, report_hash TEXT, snapshot BLOB, report BLOB,
            status TEXT DEFAULT 'ready', applied INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS txs (
            job TEXT, op TEXT, tx_hash TEXT, nonce INTEGER, gas INTEGER, price INTEGER,
            mined_block INTEGER, PRIMARY KEY (job, op));
        CREATE TABLE IF NOT EXISTS journal (
            seq INTEGER PRIMARY KEY, at_utc TEXT DEFAULT CURRENT_TIMESTAMP, job TEXT, message TEXT);
    """)
    return db


def log(db, job, message):
    with db:
        db.execute("INSERT INTO journal(job,message) VALUES (?,?)", (job, message))
    print(message, flush=True)


def save(db, job, data, report):
    with db:
        db.execute("INSERT INTO jobs(job,data_hash,report_hash,snapshot,report) VALUES(?,?,?,?,?)",
                   (job, sha(data), sha(report), data, report))


def load(db, job):
    row = db.execute("SELECT * FROM jobs WHERE job=?", (job,)).fetchone()
    if row:
        require(sha(row["snapshot"]) == row["data_hash"] == json.loads(row["report"])["dataHash"]
                and sha(row["report"]) == row["report_hash"], "Local object SHA-256 mismatch")
    return row


def progress(db, job, count, completed):
    with db:
        db.execute("UPDATE jobs SET status=?, applied=? WHERE job=?",
                   ("completed" if completed else "started", count, job))
