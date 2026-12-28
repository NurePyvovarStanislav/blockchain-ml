"""Reproducible checks of the LR2 contracts and LR3 application on disposable Anvil."""

import csv
import hashlib
import json

from step3 import ROOT

BASE = ROOT.parent
LR2 = BASE / "LR2"
OUT = ROOT / "results" / "step6"
SEEDS = range(20261210, 20261215)
CONTRACTS = ("DAOGovernance", "GovernanceToken", "SybilRegistry", "Treasury")
BAD = ("file", "role", "version", "duplicate", "closed")
FAILURES = ("rpc", "sqlite", "deadline", "transaction")
FILES = {
    "coverage": ["tests.csv", "coverage.csv"],
    "local": ["integrity.csv", "recovery.csv", "transactions.csv", "controls.csv"],
}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def save(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def metadata(stage):
    return OUT / ("environment_" + stage + ".json")


def measure(stage, browser_path=None):
    from step3 import common

    target = metadata(stage)
    common.environment(target)
    info = json.loads(target.read_bytes())
    info.pop("simultaneous", None)
    info.update(
        baseline="2e0da47c06d973368c8f38461f2930187f40aa22",
        stage=stage,
        seeds=list(SEEDS),
        status="RUNNING",
        oracle_batch=5,
        network="Anvil",
        solc="0.8.28",
    )
    for pattern in (
        "LR4/step6/*.py",
        "LR2/test/**/*.sol",
        "LR2/lib/forge-std/src/**/*.sol",
        "LR2/package-lock.json",
    ):
        for p in sorted(BASE.glob(pattern)):
            info["code_sha256"][p.relative_to(BASE).as_posix()] = hashlib.sha256(
                p.read_bytes()
            ).hexdigest()

    def write():
        target.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")

    write()
    try:
        if stage == "coverage":
            from .coverage import run

            run()
        else:
            from .integration import run

            info["browser"] = run(browser_path)
        info.update(status="OK", sha256_lf={n: digest(OUT / n) for n in FILES[stage]})
    except (Exception, KeyboardInterrupt):
        info["status"] = "INCOMPLETE"
        raise
    finally:
        info["end_utc"] = common.utc()
        write()
