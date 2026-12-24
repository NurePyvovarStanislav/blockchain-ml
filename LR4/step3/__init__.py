"""LR4 E03 + E04, local Anvil only."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LR3 = ROOT.parent / "LR3"
sys.path.insert(0, str(LR3))
OUTPUT = ROOT / "results" / "step3"
