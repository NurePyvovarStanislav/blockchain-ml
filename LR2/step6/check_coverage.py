"""Read the Forge LCOV summary and enforce the two LR2 thresholds independently."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MINIMUM = 85
REQUIRED = {f"src/{name}.sol" for name in ("DAOGovernance", "GovernanceToken", "SybilRegistry", "Treasury")}


def check(text):
    seen = set()
    lines = branches = hit_lines = hit_branches = 0
    for record in text.split("end_of_record"):
        fields = dict(line.split(":", 1) for line in record.splitlines() if ":" in line)
        if not fields:
            continue
        name = fields["SF"].replace("\\", "/").removeprefix("./")
        if name.startswith(ROOT.as_posix() + "/"):
            name = name[len(ROOT.as_posix()) + 1:]
        if not name.startswith("src/"):
            raise ValueError(f"Unexpected file {name}. Run forge coverage with --exclude-tests")
        if name in seen:
            raise ValueError("Duplicate LCOV record: " + name)
        seen.add(name)
        lh, lf, bh, bf = (int(fields[k]) for k in ("LH", "LF", "BRH", "BRF"))
        if not (0 <= lh <= lf and 0 <= bh <= bf) or (name in REQUIRED and lf == 0):
            raise ValueError("Invalid coverage counters: " + name)
        hit_lines += lh
        lines += lf
        hit_branches += bh
        branches += bf
    if not REQUIRED <= seen:
        raise ValueError("Missing contract(s): " + ", ".join(sorted(REQUIRED - seen)))
    passed = True
    for label, hit, total in (("Lines", hit_lines, lines), ("Branches", hit_branches, branches)):
        if total == 0:
            raise ValueError("No " + label.lower() + " measured")
        print(f"{label}: {hit}/{total} ({100 * hit / total:.2f}%) | minimum {MINIMUM}%")
        if 100 * hit < MINIMUM * total:
            passed = False
    return passed


if __name__ == "__main__":
    try:
        if not check((ROOT / "lcov.info").read_text(encoding="utf-8-sig")):
            sys.exit("Coverage below LR2 threshold")
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"Invalid LCOV report: {exc}")
