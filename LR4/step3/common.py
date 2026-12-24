import csv
from http.server import ThreadingHTTPServer
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from importlib import metadata
from pathlib import Path
from time import perf_counter_ns as clock  # noqa: F401
from unittest.mock import patch

import psutil
from dapp import api
from oracle import demo, store, worker
from oracle.decision import LR2, version, prepare
from . import ROOT, LR3


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def from_ns(stamp, anchor):
    return datetime.fromtimestamp(anchor + stamp / 1e9, timezone.utc).isoformat(
        timespec="microseconds"
    )


def csv_save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def environment(path, browser=None):
    def cmd(*args):
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
        return (
            result.stdout.splitlines()[0]
            if result.returncode == 0 and result.stdout
            else "unavailable"
        )

    try:
        revision = cmd("git", "rev-parse", "HEAD")
    except FileNotFoundError:
        revision = "unavailable"
    manifest = prepare.verify_files(prepare.DATA)
    files = [
        *Path(__file__).parent.glob("*.py"),
        ROOT / "experiments.csv",
        LR3 / "step8.py",
        *LR2.glob("src/**/*.sol"),
        *LR3.glob("oracle/*.py"),
        *LR3.glob("ml/*.py"),
        *LR3.glob("dapp/*.py"),
        *LR3.glob("dapp/static/*"),
        LR3 / "package-lock.json",
        LR2 / "offchain/demo30.json",
        LR2 / "foundry.toml",
        version.MODEL,
    ]
    cpu = platform.processor()
    if Path("/proc/cpuinfo").exists():
        cpu = next(
            (
                s.split(":", 1)[1].strip()
                for s in Path("/proc/cpuinfo").read_text().splitlines()
                if s.startswith("model name")
            ),
            cpu,
        )
    env = dict(
        utc=utc(),
        revision=revision,
        baseline="4d8dbf7f03cb0dcf28b2e5340e581be14e556ab3",
        os=platform.platform(),
        cpu=cpu,
        logical_cpus=psutil.cpu_count(),
        ram_gib=round(psutil.virtual_memory().total / 2**30, 2),
        python=sys.version.split()[0],
        forge=cmd("forge", "--version"),
        anvil=cmd("anvil", "--version"),
        browser=browser,
        model=version.VERSION,
        model_sha256=version.release_hash(),
        chain=31337,
        hardfork="cancun",
        automine=True,
        simultaneous=[10, 50, 100, 200],
        repeats=5,
        api_backlog=ThreadingHTTPServer.request_queue_size,
        timer="perf_counter_ns",
        data_sha256=manifest["files"],
        code_sha256={
            p.relative_to(ROOT.parent).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in sorted(files)
            if p.is_file() and not p.name.startswith(".")
        },
        versions={
            p: metadata.version(p)
            for p in (
                "numpy",
                "pandas",
                "scikit-learn",
                "web3",
                "playwright",
                "python-docx",
                "matplotlib",
                "scipy",
                "psutil",
                "eth-account",
            )
        },
    )
    path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")


@contextmanager
def fixture():
    # Same contracts, oracle, and control proposal as LR3/dapp/__main__.py.
    tmp = ROOT / "runtime" / "step3"
    tmp.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=tmp) as name, demo.anvil() as w:
        folder = Path(name)
        dao, reg, voters, admin, recipient, _ = demo.setup(w, folder)
        pid = demo.vote(w, dao, admin, recipient, voters, len(voters))
        with closing(store.connect(folder)) as db, patch.dict(os.environ):
            worker.Worker(folder, db).run(False, pid=pid)
        demo.send(w, dao.functions.finalize(pid), admin)
        names = ["Автор пропозицій", "Отримувач виплати"] + [
            f"Виборець {i} · {n} DGT" for i, n in enumerate([400, 120] + [16] * 30, 1)
        ]
        accounts = [
            dict(address=a, name=n)
            for a, n in zip([admin, recipient, *voters], names, strict=True)
        ]
        yield api.App(w, dao, reg, folder, accounts)


@contextmanager
def server(app, handler=api.Handler):
    with api.serve(app, 0) as http:
        http.RequestHandlerClass = handler
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield http.server_port
        finally:
            http.shutdown()
            thread.join()
