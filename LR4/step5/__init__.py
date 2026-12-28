"""E10. Paired measurements on the local machine only."""

from step3 import ROOT

OUT = ROOT / "results" / "step5"
SYSTEMS = ("Anvil", "SQLite")
REPEATS = range(1, 6)


def order(rep):
    return SYSTEMS if rep % 2 else SYSTEMS[::-1]
