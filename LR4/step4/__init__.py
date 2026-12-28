"""LR4, step 4. Offline experiments on LR1 data and local Anvil."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "step4"
LR3 = ROOT.parent / "LR3"
sys.path.insert(0, str(LR3))
SEEDS = range(20261210, 20261215)
FINAL = "LR+DBSCAN"
