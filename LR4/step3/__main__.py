"""Run from LR4. Never connects to Sepolia and never uses a user wallet."""

import argparse
import csv
import subprocess
from unittest.mock import patch
from . import OUTPUT
from .common import api, LR2, utc
from . import load, scenario, summary


def run_load():
    # The failed client already has its own CSV row, even if the server writes after timeout.
    respond = api.Handler.respond

    def handle_disconnect(handler, *args, **kwargs):
        try:
            return respond(handler, *args, **kwargs)
        except ConnectionError:
            handler.close_connection = True

    with patch.object(api.Handler, "respond", handle_disconnect):
        load.run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["local", "e03", "e04", "report"])
    parser.add_argument(
        "--browser-path", help="Optional installed Chrome or Chromium executable"
    )
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if args.mode != "report":
        if not api.ETHERS.is_file():
            parser.error("First run npm ci --ignore-scripts in LR3")
        subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
    if args.mode in ("local", "e03"):
        measure("e03", run_load)
    if args.mode in ("local", "e04"):
        measure("e04", scenario.run, args.browser_path)
    if args.mode in ("local", "report"):
        if any(
            (OUTPUT / (label + "_incomplete.csv")).exists() for label in ["e03", "e04"]
        ):
            parser.error(
                "Incomplete run. Repeat only its label with python -m step3 e03 or e04"
            )
        if not all(
            (OUTPUT / name).is_file()
            for name in ["e03_operations.csv", "e04_runs.csv", "e04_transactions.csv"]
        ):
            parser.error("Run python -m step3 local first")
        summary.build()


def measure(label, fn, *args):
    marker = OUTPUT / (label + "_incomplete.csv")

    def status(message):
        with marker.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(
                [["experiment", "utc", "status"], [label, utc(), message]]
            )

    status("RUNNING")
    try:
        fn(*args)
    except (Exception, KeyboardInterrupt) as exc:
        status(type(exc).__name__)
        print(f"STOP | {label} | repeat with python -m step3 {label}")
        raise
    marker.unlink()


if __name__ == "__main__":
    main()
