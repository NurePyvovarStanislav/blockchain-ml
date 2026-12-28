"""python -m step5 local   (fresh local Anvil and disposable SQLite databases)"""

import argparse
import json
import sqlite3
import subprocess
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from . import OUT

RAW = {"scenario": ["scenario.csv", "transactions.csv", "sql_receipts.csv"], "load": ["operations.csv"]}


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def measure(label, browser_path=None):
    from step3 import common

    from . import scenario, waves

    meta = OUT / f"environment_{label}.json"
    common.environment(meta)
    env = json.loads(meta.read_text(encoding="utf-8"))
    env.update(
        baseline="e8df7f1ef74a63cf8da7cf8cd8f4113465162ba8",
        experiment="E10",
        status="RUNNING",
        sqlite=sqlite3.sqlite_version,
        journal="WAL",
        durations_s=[300, 300, 1800, 60],
        poll_s=3,
        order="A/S, S/A, A/S, S/A, A/S",
        seeds=list(range(20261210, 20261215)),
    )
    for name in [
        "__init__.py",
        "__main__.py",
        "service.py",
        "central.py",
        "scenario.py",
        "sqlite.js",
        "waves.py",
    ]:
        path = Path(__file__).parent / name
        env["code_sha256"]["LR4/step5/" + name] = sha256(path.read_bytes()).hexdigest()

    def save():
        meta.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")

    save()
    try:
        if label == "scenario":
            env["browser"] = scenario.run(browser_path)
        else:
            respond = common.api.Handler.respond

            def safe(handler, *args, **kw):
                try:
                    return respond(handler, *args, **kw)
                except ConnectionError:
                    handler.close_connection = True

            with patch.object(common.api.Handler, "respond", safe):
                waves.run()
        env.update(status="OK", sha256_lf={n: digest(OUT / n) for n in RAW[label]})
    except (Exception, KeyboardInterrupt) as exc:
        env.update(status="INCOMPLETE", reason=type(exc).__name__)
        print(f"STOP | retry python -m step5 {label}, then python -m step5 report")
        raise
    finally:
        env["end_utc"] = common.utc()
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("local", "scenario", "load", "report"))
    parser.add_argument("--browser-path", help="Installed Chrome or Chromium executable")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.mode != "report":
        from step3.common import LR2, api

        if args.mode != "load" and not api.ETHERS.is_file():
            parser.error("Run npm.cmd --prefix ../LR3 ci --ignore-scripts")
        subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
        for label in RAW:
            if args.mode in ("local", label):
                measure(label, args.browser_path)
    if args.mode in ("local", "report"):
        from .summary import build

        build()


if __name__ == "__main__":
    main()
