"""Reproduce Step 6 gas comparison without modifying the working tree.
Run from PZ2: python step6/measure.py
Requires the project's installed dependencies and Forge. Only local EVM tests run.
"""
from pathlib import Path
import csv
import os
import re
import shutil
import subprocess
import tempfile
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "step6"
OUT = HERE / "results"
BASE = HERE / "baseline"
FILES = ("DAOGovernance.sol", "Treasury.sol")
VARIANTS = ("before", "packing", "after")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SAMPLE = re.compile(r"^\s*(\w+#\d+):\s*([\d,]+)\s*$", re.M)


def run(args, cwd, filename):
    print(f"[{cwd.name}] {' '.join(args)}", flush=True)
    env = dict(os.environ, NO_COLOR="1", TERM="dumb", FOUNDRY_PROFILE="default",
               FOUNDRY_FUZZ_SEED="0x0000000000000000000000000000000000000000000000000000000000000006")
    p = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env=env)
    output = ANSI.sub("", p.stdout.decode("utf-8", errors="replace"))
    (OUT / filename).write_text(output, encoding="utf-8")
    if p.returncode != 0:
        print(output[-6000:])
        raise SystemExit(f"Command failed: see {OUT / filename}")
    return output


def samples(text):
    result = {k: int(v.replace(",", "")) for k, v in SAMPLE.findall(text)}
    expected = {f"{name}#{i}" for name, n in (("transfer",2),("deposit",1),("propose",2),("commitVote",4),
                ("revealVote",4),("finalize",2),("execute",2),("claim",2))
                for i in range(1,n+1)}
    if result.keys() != expected:
        raise SystemExit("Could not read every benchmark sample; inspect gas logs. No invented numbers.")
    return result


def save_csv(name, headers, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)


def gas_table(text):
    # Forge's display varies between ASCII and Unicode box borders.
    current = None
    data = {}
    for line in text.splitlines():
        cells = [s.strip() for s in re.split(r"[|│]", line) if s.strip()]
        if not cells:
            continue
        m = re.search(r"(?:src[/\\])?(DAOGovernance|GovernanceToken|Treasury)\.sol:\1\s+Contract", cells[0])
        if " Contract" in cells[0]:
            current = m.group(1) if m else None
            continue
        if current and len(cells) == 6 and all(re.fullmatch(r"[\d,]+", x) for x in cells[1:]):
            data[(current, cells[0])] = tuple(int(x.replace(",", "")) for x in cells[1:])
    return data


def main():
    if not shutil.which("forge"):
        raise SystemExit("Forge not found on PATH.")
    for needed in ("src", "test", "foundry.toml", "lib/forge-std", "node_modules/@openzeppelin/contracts"):
        if not (ROOT / needed).exists():
            raise SystemExit(f"Missing {needed}; install dependencies first.")
    OUT.mkdir(parents=True, exist_ok=True)
    run(["forge", "--version"], ROOT, "forge-version.txt")
    observed, tables = {}, {}
    with tempfile.TemporaryDirectory(prefix="pz2-step6-") as tmp:
        # Copy only the files required to compile/tests. Never read .env, keys, .git or broadcast.
        work = Path(tmp) / "experiment"
        work.mkdir()
        for name in ("src", "test", "lib", "node_modules"):
            shutil.copytree(ROOT / name, work / name, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        for name in ("foundry.toml", "remappings.txt"):
            if (ROOT / name).exists():
                shutil.copy2(ROOT / name, work / name)
        for variant in VARIANTS:
            for name in FILES:
                original = variant == "before" or (variant == "packing" and name == "Treasury.sol")
                source = BASE / (name + ".txt") if original else ROOT / "src" / name
                shutil.copy2(source, work / "src" / name)
            text = run(["forge", "test", "--match-contract", "^Step6GasTest$", "--gas-report", "-vv"],
                       work, f"gas-{variant}.txt")
            observed[variant] = samples(text)
            # Full per-function reports and regression suite on baseline/final only.
            if variant != "packing":
                full = run(["forge", "test", "--gas-report"], work, f"full-{variant}.txt")
                tables[variant] = gas_table(full)
    rows = []
    for name in observed["before"]:
        a,b,c = (observed[v][name] for v in VARIANTS)
        rows.append((name,a,b,c,a-c,round((a-c)/a*100,2)))
    save_csv("gas-comparison.csv", ["sample","before","packing_only","after","saved","saved_percent"], rows)
    byfn = {}
    for name in observed["before"]:
        byfn.setdefault(name.split("#")[0], []).append(name)
    summary = []
    for fn, keys in byfn.items():
        a,b,c = (statistics.mean(observed[v][k] for k in keys) for v in VARIANTS)
        summary.append((fn,len(keys),round(a,2),round(b,2),round(c,2),round(a-c,2),round((a-c)/a*100,2)))
    summary.sort(key=lambda x: x[2], reverse=True)
    save_csv("gas-summary.csv", ["function","calls","before_mean","packing_mean","after_mean","saved_mean","saved_percent"],summary)
    for variant, table in tables.items():
        save_csv(f"functions-{variant}.csv", ["contract","function","min","avg","median","max","calls"],
                 [(k[0],k[1],*v) for k,v in sorted(table.items())])
        if not table:
            print(f"WARNING: gas table format not recognized for {variant}; use full-{variant}.txt.")
    if tables.get("before") and tables.get("after"):
        comparable = []
        for key in sorted(tables["before"].keys() & tables["after"].keys()):
            x, y = tables["before"][key], tables["after"][key]
            comparable.append((*key, x[1], y[1], x[1]-y[1],
                               round((x[1]-y[1])/x[1]*100,2) if x[1] else "", x[4], y[4]))
        save_csv("functions-comparison.csv", ["contract","function","avg_before","avg_after","saved","saved_percent","calls_before","calls_after"], comparable)
    print("\nControlled successful calls (gasleft delta, not transaction fee):")
    print(f"{'Function':<16}{'Before':>12}{'Packing':>12}{'After':>12}{'Saving %':>12}")
    for fn, n, a,b,c,d,pct in summary:
        print(f"{fn:<16}{a:>12.1f}{b:>12.1f}{c:>12.1f}{pct:>12.2f}")
    print("Top two in this lifecycle:", ", ".join(x[0] for x in summary[:2]))
    print("Results:", OUT)
    if set(x[0] for x in summary[:2]) != {"propose", "execute"}:
        print("NOTE: ranking differs from hypothesis; document actual ranking and reassess optimization targets.")
    for k in ("propose#1", "propose#2"):
        if observed["packing"][k] >= observed["before"][k]:
            print("NOTE: packing did not improve", k)
    if observed["after"]["execute#2"] >= observed["packing"]["execute#2"]:
        print("NOTE: bitmap did not improve execute#2; do not claim a saving without investigation.")


if __name__ == "__main__":
    main()
