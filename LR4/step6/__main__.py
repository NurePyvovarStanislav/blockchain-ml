"""Run all measurements locally, repeat a stage or rebuild the document offline."""

import argparse

from . import BASE, LR2, OUT, measure, need
from .summary import build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("local", "coverage", "integration", "report"))
    parser.add_argument("--browser-path", help="Optional Chromium executable for local/integration")
    parser.add_argument(
        "--update-nfr", action="store_true", help="Write NFR-06..08 when rebuilding a report"
    )
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    if args.action in ("coverage", "local"):
        need(
            (LR2 / "lib/forge-std/src/Test.sol").is_file(),
            "Install forge-std v1.9.7 in LR2 (see LR4 README).",
        )
    if args.action in ("local", "integration"):
        need(
            (BASE / "LR3/node_modules/ethers/dist/ethers.umd.min.js").is_file(),
            "Run npm ci in LR3 first.",
        )
    if args.action in ("local", "coverage"):
        measure("coverage")
    if args.action in ("local", "integration"):
        measure("local", args.browser_path)
    if args.action in ("local", "report"):
        build(update=args.action == "local" or args.update_nfr)


if __name__ == "__main__":
    main()
