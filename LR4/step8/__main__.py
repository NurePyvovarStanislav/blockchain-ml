import argparse
from pathlib import Path

from . import OUT, report


def main():
    parser = argparse.ArgumentParser(
        description="E14. Offline replay or new read-only quotes."
    )
    parser.add_argument(
        "mode", choices=["report", "sample"], nargs="?", default="report"
    )
    parser.add_argument(
        "--out", type=Path, help="Folder with quotes.json, or a NEW folder for sample"
    )
    args = parser.parse_args()
    if args.mode == "sample":
        if args.out is None or args.out.exists():
            parser.error("Specify a new directory with --out")
        from .sample import run

        run(args.out)
    report(args.out or OUT)


if __name__ == "__main__":
    main()
