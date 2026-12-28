import hashlib
import json
import os
import platform
import subprocess
from importlib.metadata import version
from pathlib import Path

import pandas as pd
import psutil
from ml import prepare

from . import LR3, OUT, ROOT, SEEDS


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(name, obj):
    (OUT / name).write_bytes(
        (json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    )


def csv(name, rows):
    df = pd.DataFrame(rows)
    df.to_csv(OUT / name, index=False, encoding="utf-8-sig", lineterminator="\n")
    return df


def environment():
    cpu = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER", "")
    if platform.system() == "Linux":
        cpu = next(
            (
                s.split(":", 1)[1].strip()
                for s in Path("/proc/cpuinfo").read_text().splitlines()
                if s.startswith("model name")
            ),
            cpu,
        )
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as k:
                cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    files = [
        *sorted((ROOT / "step4").glob("*.py")),
        *sorted((LR3 / "ml").glob("*.py")),
        LR3 / "oracle/demo.py",
        LR3 / "oracle/chain.py",
        ROOT.parent / "LR2/src/SybilRegistry.sol",
        ROOT / "experiments.csv",
    ]
    return dict(
        system=platform.system(),
        cpu=cpu,
        logical=psutil.cpu_count(),
        physical=psutil.cpu_count(logical=False),
        math_threads=1,
        python=platform.python_version(),
        packages={
            k: version(k)
            for k in [
                "scikit-learn",
                "numpy",
                "pandas",
                "scipy",
                "threadpoolctl",
                "matplotlib",
                "python-docx",
                "web3",
            ]
        },
        foundry={
            n: subprocess.check_output([n, "--version"], text=True).splitlines()[0]
            for n in ("forge", "anvil")
        },
        seeds=list(SEEDS),
        dataset=prepare.verify_files(prepare.DATA)["files"],
        sha256_lf={
            p.relative_to(ROOT.parent).as_posix(): sha(p.read_bytes().replace(b"\r\n", b"\n"))
            for p in files
        },
    )
