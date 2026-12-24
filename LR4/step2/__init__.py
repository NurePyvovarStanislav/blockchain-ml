"""LR4, step 2. Reuse the original LR2 contracts, fixtures and scenario."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LR2 = ROOT.parent / "LR2"
sys.path.insert(0, str(LR2))
RUNTIME = ROOT / "runtime" / "step2"
PUBLIC = ROOT / "results" / "step2"
REPS = 5
SIZES = (1, 10, 30)
VOTERS = (32, 52, 102)
METHODS = {
    "commit.alice": "commitVote",
    "reveal.alice": "revealVote",
    "finalize": "finalize",
    "execute": "execute",
    "claim": "claim",
}
POLL = 1.0
