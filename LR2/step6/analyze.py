"""Generate LR2 security reports from the current sources. No RPC or wallet required."""

import json
import os
import subprocess
import sys
from collections import Counter
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runtime" / "step6"

# Reviewed Medium results in review.md. Match the detector, source, function and
# exact Slither expression, not a line number, severity count or whole detector.
REVIEWED = {
    ("incorrect-equality", "src/DAOGovernance.sol", "propose", "block.number == 0"),
    ("incorrect-equality", "src/DAOGovernance.sol", "propose", "supply == 0"),
    ("unused-return", "src/GovernanceToken.sol", "_update",
     "_balancesAt[from].push(key,SafeCast.toUint208(balanceOf(from)))"),
    ("unused-return", "src/GovernanceToken.sol", "_update",
     "_balancesAt[to].push(key,SafeCast.toUint208(balanceOf(to)))"),
    ("unused-return", "src/GovernanceToken.sol", "_update",
     "_supplyAt.push(key,SafeCast.toUint208(totalSupply()))"),
}
LEVELS = ("High", "Medium", "Low", "Informational", "Optimization")


def filename(element):
    path = element["source_mapping"]["filename_relative"].replace("\\", "/")
    return path.removeprefix("./")


def signature(finding):
    parts = finding["elements"]
    if len(parts) != 2 or [e["type"] for e in parts] != ["function", "node"]:
        return None
    fn, node = parts
    if filename(fn) != filename(node):
        return None
    return finding["check"], filename(fn), fn["name"], node["name"]


def location(finding):
    elements = finding["elements"]
    if finding["check"] == "pragma":
        return " / ".join(sorted({p["name"] for p in elements}))
    if not elements:
        return "see slither.txt"
    nodes = [p for p in elements if p["type"] == "node"] or elements[:1]
    lines = sorted({p["source_mapping"]["lines"][0] for p in nodes if p["source_mapping"]["lines"]})
    return Path(filename(nodes[0])).name + ":" + ",".join(map(str, lines))


def summarize(findings):
    counts = Counter(f["impact"] for f in findings)
    rows = ["Slither: " + "   ".join(f"{k} {counts[k]}" for k in LEVELS)]
    remaining = set(REVIEWED)
    blocked = 0
    for f in sorted(findings, key=lambda x: (LEVELS.index(x["impact"]), x["check"], location(x))):
        level = f["impact"]
        note = ""
        if level == "High":
            blocked += 1
            note = "  BLOCK"
        if level == "Medium":
            key = signature(f)
            if key in remaining:
                remaining.remove(key)  # A duplicate deserves a new review.
                note = "  reviewed"
            else:
                blocked += 1
                note = "  REVIEW"
        rows.append(f"  {level:14} {f['check']:21} {location(f)}{note}")
    return rows, blocked


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    report = OUT / "slither.json"
    for name in ("slither.json", "slither.txt", "forge-lint.jsonl", "forge-lint.log", "summary.txt"):
        (OUT / name).unlink(missing_ok=True)

    slither_version = version("slither-analyzer")
    env = dict(os.environ, NO_COLOR="1", PYTHONUTF8="1")
    forge = subprocess.check_output(["forge", "--version"], cwd=ROOT, env=env, encoding="utf-8")
    print("Running Slither and Forge lint on LR2/src ...", flush=True)
    cmd = [sys.executable, "-m", "slither", ".", "--exclude-dependencies", "--disable-color",
           "--fail-high", "--json", str(report)]
    with (OUT / "slither.txt").open("wb") as log:
        slither = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    with (OUT / "forge-lint.jsonl").open("wb") as out, (OUT / "forge-lint.log").open("wb") as log:
        lint = subprocess.run(["forge", "lint", "src", "--json"], cwd=ROOT, env=env, stdout=out, stderr=log)

    if not report.is_file():
        raise ValueError("Slither produced no JSON. See runtime/step6/slither.txt")
    data = json.loads(report.read_bytes())
    if data.get("success") is not True or data.get("error") or not isinstance(data.get("results"), dict):
        raise ValueError("Slither analysis failed. See runtime/step6/slither.txt")
    findings = data["results"].get("detectors", [])
    if not isinstance(findings, list):
        raise ValueError("Invalid Slither results")
    diagnostics = [json.loads(line) for line in (OUT / "forge-lint.jsonl").read_bytes().splitlines()
                   if line.strip()]
    warnings = Counter(d["code"]["code"] for d in diagnostics if d.get("level") == "warning")
    errors = sum(d.get("level") == "error" for d in diagnostics)
    rows, blocked = summarize(findings)
    rows.insert(0, f"Slither {slither_version} | {forge.splitlines()[0]} | {len(findings)} Slither results")
    # Preserve Slither's own summary alongside the machine-readable counts.
    raw = (OUT / "slither.txt").read_text(encoding="utf-8", errors="replace")
    for line in raw.splitlines():
        if " analyzed (" in line and "detectors)" in line:
            rows.append(line.strip())
    rows.append(f"Forge lint: {sum(warnings.values())} warnings, {errors} errors")
    rows.extend(f"  {code}: {n}" for code, n in sorted(warnings.items()))
    failed = bool(slither.returncode or lint.returncode or blocked or errors)
    rows.append(f"Status: {'FAIL' if failed else 'PASS'} | High or unreviewed Medium: {blocked}")
    summary = "\n".join(rows)
    (OUT / "summary.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    if failed:
        print("Inspect runtime/step6/ for the full reports and tool errors.", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PackageNotFoundError:
        sys.exit("Install the analyzer: python -m pip install -r step6/requirements.txt")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Analysis failed: {exc}")
