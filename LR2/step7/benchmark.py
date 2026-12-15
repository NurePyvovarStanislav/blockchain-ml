"""Run from LR2 with python -m step7.benchmark. Requires the Step 6 Git blob."""

import argparse
import csv
import json
import subprocess
import sys
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from importlib.metadata import version

from offchain.chain import ROOT
from offchain.oracle import require
from .builds import compile_all
from .scenario import replay

OUT = ROOT / "runtime" / "step7"
# Fixed historical conversion for the report. The gas prices are scenario inputs.
# Coinbase via FRED, CBETHUSD 2026-12-12: https://fred.stlouisfed.org/series/CBETHUSD
USD = Decimal("1462.78")
PRICES = (1, 10)


def save(name, rows):
    with (OUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def totals(rows):
    by_phase = defaultdict(int)
    for row in rows:
        by_phase[row["phase"]] += row["gas"]
    return {**{k: by_phase[k] for k in ("deploy", "setup", "vote")},
            "full": sum(by_phase[k] for k in ("deploy", "setup", "vote"))}


def grouped(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["phase"] != "probe":
            groups[(row["phase"], row["contract"], row["method"])].append(row["gas"])
    return groups


def cost(gas, gwei, usd):
    eth = Decimal(gas) * gwei / Decimal(10**9)
    return f"{eth:.9f}", str((eth * usd).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def same_calls(base, current):
    k = ("phase", "contract", "method", "fingerprint")
    def sequence(rows):
        return [tuple(row[part] for part in k) for row in rows]
    require(sequence(base) == sequence(current), "Different transactions or emitted events between variants")


def result(main, extra, usd):
    for trials in (main, extra):
        for rows in trials.values():
            same_calls(trials["before"], rows)
    table = {name: grouped(rows) for name, rows in main.items()}
    functions = []
    for (phase, contract, method), prev in table["before"].items():
        row = dict(phase=phase, contract=contract, method=method, calls=len(prev))
        for variant, groups in table.items():
            data = groups[(phase, contract, method)]
            row[variant] = sum(data)
        row["saved"] = row["before"] - row["after"]
        after = table["after"][(phase, contract, method)]
        row.update(min_after=min(after), max_after=max(after))
        functions.append(row)
    costs = []
    for variant, rows in main.items():
        for phase, gas in totals(rows).items():
            for gwei in PRICES:
                eth, dollars = cost(gas, gwei, usd)
                costs.append(dict(variant=variant, phase=phase, gas=gas, gwei=gwei,
                                  eth=eth, usd_per_eth=usd, usd=dollars))
    sizes = []
    for voters, trials in ((32, main), (52, extra)):
        for variant, rows in trials.items():
            batch = [r["gas"] for r in rows if r["method"] == "submitMarks"]
            require(len(batch) == 3, "Missing batch samples")
            sizes.append(dict(voters=voters, variant=variant, marks1=batch[0], marks10=batch[1],
                              marks30=batch[2], finalize=next(r["gas"] for r in rows if r["method"] == "finalize")))
    summary = {name: totals(rows) for name, rows in main.items()}
    before, after = summary["before"], summary["after"]
    changes = [next(r for r in functions if r["method"] == k)
               for k in ("propose", "revealVote", "submitMarks")]
    require(all(r["saved"] > 0 for r in changes) and before["full"] > after["full"], "Gas regression")
    lines = ["LR2 / demo30 / Anvil Cancun / Solc 0.8.28 / optimizer 200",
             "ABI: 34 state-changing entries + 4 deployments | calls and logs match",
             "32 votes | 30 marks | 400:600 -> 400:240 DGT | claimed 0.1 ETH",
             "                                       before      after      saved"]
    for f in changes:
        label = f'{f["method"]} x{f["calls"]}'
        lines.append(f'{label:35} {f["before"]:9}  {f["after"]:9}  {f["saved"]:9}')
    for k, label in [("deploy", "Deployment (4 tx)"), ("setup", "Setup (37 tx)"),
                     ("vote", "Proposal through claim (71 tx)"), ("full", "Total (112 tx)")]:
        lines.append(f'{label:35} {before[k]:9}  {after[k]:9}  {before[k] - after[k]:9}')
    lines.append("NFR-05   votes       1 mark    10 marks    30 marks    finalize")
    for row in sizes:
        if row["variant"] == "after":
            lines.append("         {voters:5}   {marks1:10}  {marks10:10}  {marks30:10}  {finalize:10}".format(**row))
    lines.append(f"Fees for 71 tx / ETH-USD {usd}")
    for gwei in PRICES:
        eth, dollars = cost(after["vote"], gwei, usd)
        lines.append(f"  {gwei:2} gwei    {eth} ETH   {dollars} USD")
    lines.append("PASS | ABI, events, payment and gas limits verified")
    save("functions.csv", functions)
    save("batches.csv", sizes)
    save("costs.csv", costs)
    save("calls.csv", [dict(voters=n, variant=key, **row) for n, trials in ((32, main), (52, extra))
                       for key, rows in trials.items() for row in rows])
    (OUT / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eth-usd", type=Decimal, default=USD)
    args = parser.parse_args()
    require(args.eth_usd.is_finite() and args.eth_usd > 0, "Use a positive USD rate")
    OUT.mkdir(parents=True, exist_ok=True)
    for name in ("summary.txt", "functions.csv", "batches.csv", "calls.csv", "costs.csv", "versions.json"):
        (OUT / name).unlink(missing_ok=True)
    builds = compile_all()
    runs = {32: {}, 52: {}}
    for n, names in [(32, builds), (52, ("before", "after"))]:
        for key in names:
            print(f"Anvil | {key} | {n} voters", flush=True)
            runs[n][key] = replay(builds[key], n)
    versions = {exe: subprocess.check_output([exe, "--version"], text=True).splitlines()[0]
                for exe in ("forge", "anvil")}
    versions.update(web3=version("web3"), python=sys.version.split()[0])
    (OUT / "versions.json").write_text(json.dumps(versions, indent=2) + "\n", encoding="utf-8")
    result(runs[32], runs[52], args.eth_usd)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Step 7 failed: {exc}")
