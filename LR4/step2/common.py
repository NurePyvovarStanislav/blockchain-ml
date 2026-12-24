import csv
import io
import platform
import subprocess
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version

import psutil
from step8.network import write_file, write_json

from . import LR2, POLL, PUBLIC, ROOT


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def csv_file(path, rows, fields=None):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields or list(rows[0]), extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    write_file(path, buf.getvalue().encode("utf-8-sig"))


def command(*args):
    try:
        return subprocess.check_output(
            args, cwd=ROOT, stderr=subprocess.DEVNULL, text=True, timeout=10
        ).splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unavailable"


def environment(network, builds):
    files = [
        ROOT / "experiments.csv",
        LR2 / "offchain" / "demo30.json",
        *sorted((ROOT / "step2").glob("*.py")),
    ]
    return dict(
        startedUTC=utc(),
        network=network,
        chainId=31337 if network == "Anvil" else 11155111,
        os=platform.platform(),
        cpu=platform.processor() or platform.machine(),
        cores=psutil.cpu_count(logical=False),
        logical=psutil.cpu_count(),
        ramGiB=round(psutil.virtual_memory().total / 2**30, 2),
        python=platform.python_version(),
        packages={p: version(p) for p in ["web3", "matplotlib", "psutil", "python-docx"]},
        upstream="65cb0d77d0d920293e9028512fe0432b15d1e93d",
        git=command("git", "rev-parse", "HEAD"),
        forge=command("forge", "--version"),
        client=command("anvil", "--version") if network == "Anvil" else "Sepolia HTTPS RPC",
        blockMode="Cancun, automine, +1 s/block" if network == "Anvil" else "public",
        pollSeconds=POLL,
        timeoutSeconds=180,
        phaseSeconds=[180, 180, 600, 60],
        build="solc 0.8.28, cancun, optimizer 200, viaIR false",
        creationSHA256={
            n: sha256(bytes.fromhex(b["bytecode"]["object"].removeprefix("0x"))).hexdigest()
            for n, b in builds.items()
        },
        fileSHA256={f.relative_to(ROOT.parent).as_posix(): sha256(f.read_bytes()).hexdigest() for f in files},
    )


def metadata(network, data):
    write_json(PUBLIC / f"environment_{network}.json", data)
