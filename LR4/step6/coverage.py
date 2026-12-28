"""E11. Keep every Forge test and the four contracts' LCOV counters."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

from step3.common import utc

from . import CONTRACTS, LR2, SEEDS, need, save


def lcov(text):
    found = {}
    for record in text.split("end_of_record"):
        fields = dict(line.split(":", 1) for line in record.splitlines() if ":" in line)
        if "SF" not in fields:
            continue
        path = fields["SF"].replace("\\", "/").removeprefix("./")
        if path.lower().startswith(LR2.as_posix().lower() + "/"):
            path = path[len(LR2.as_posix()) + 1 :]
        if path not in {f"src/{x}.sol" for x in CONTRACTS}:
            continue
        name = Path(path).stem
        need(name not in found, "Repeated coverage for " + name)
        lh, lf, bh, bf = (int(fields[k]) for k in ("LH", "LF", "BRH", "BRF"))
        need(0 <= lh <= lf and 0 <= bh <= bf and min(lf, bf) > 0, "Invalid coverage for " + name)
        found[name] = (lh, lf, bh, bf)
    need(set(found) == set(CONTRACTS), "Incomplete LCOV for LR2/src")
    return found


def suite(text):
    for line in text.splitlines():
        if line.lstrip().startswith("{"):
            data = json.JSONDecoder().raw_decode(text[text.index(line) :].lstrip())[0]
            if isinstance(data, dict) and any(
                isinstance(v, dict) and "test_results" in v for v in data.values()
            ):
                return [
                    (s.replace("\\", "/"), case, details["status"])
                    for s, obj in data.items()
                    for case, details in obj["test_results"].items()
                ]
    raise ValueError("Forge did not produce a test suite")


def forge(*args):
    p = subprocess.run(
        ["forge", *args],
        cwd=LR2,
        env=dict(os.environ, RUST_LOG="error", NO_COLOR="1"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode:
        raise RuntimeError(
            f"forge {args[0]} failed. Run forge {args[0]} in LR2 to see the diagnostics."
        )
    return p.stdout


def run():
    tests, coverage = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for rep, seed in enumerate(SEEDS, 1):
            flags = ["--fuzz-seed", f"0x{seed:064x}"]
            meta = dict(experiment="E11", repeat=rep, seed=seed, utc=utc())
            results = suite(forge("test", "--json", *flags))
            for name, case, status in results:
                tests.append(
                    dict(
                        **meta,
                        condition=name,
                        metric=case,
                        value=int(status == "Success"),
                        unit="test",
                        status=status,
                    )
                )
            save("tests.csv", tests)
            path = Path(tmp) / f"coverage{rep}.info"
            meta["utc"] = utc()
            forge("coverage", "--exclude-tests", "--report", "lcov", "--report-file", str(path), *flags)
            records = lcov(path.read_text(encoding="utf-8-sig"))
            records["Total"] = tuple(map(sum, zip(*records.values())))
            for name, (lh, lf, bh, bf) in records.items():
                for metric, hits, total in (("lines", lh, lf), ("branches", bh, bf)):
                    coverage.append(
                        dict(
                            **meta,
                            condition=name,
                            metric=metric,
                            value=100 * hits / total,
                            unit="%",
                            hits=hits,
                            total=total,
                            status="OK" if 100 * hits >= 85 * total else "BELOW",
                        )
                    )
            save("coverage.csv", coverage)
            print(
                f"E11 | {rep}/5 | {sum(t[-1] == 'Success' for t in results)}/{len(results)} tests | lines {lh}/{lf} | branches {bh}/{bf}",
                flush=True,
            )
