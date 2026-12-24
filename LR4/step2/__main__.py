"""From LR4: python -m step2 local | check | sepolia --broadcast | report"""

import argparse
import sys

from step8 import network, rpc
from step8.cli import exclusive

from . import PUBLIC, RUNTIME, gas, latency, sepolia, summary
from .common import environment, metadata, utc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("local", "check", "sepolia", "report"))
    parser.add_argument("--broadcast", action="store_true", help="Sign and send test transactions on Sepolia")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Allow one replacement for a missed phase, expired proposal or incomplete timing series",
    )
    args = parser.parse_args()
    if args.broadcast != (args.mode == "sepolia") or (args.replace and not args.broadcast):
        parser.error("Only 'sepolia --broadcast' can send testnet transactions or use --replace")
    with exclusive(RUNTIME / "run.lock"):
        if args.mode == "check":
            sepolia.run(network.artifacts())
            return
        if args.mode == "local":
            builds = network.artifacts()
            info = environment("Anvil", builds)
            latency.local(builds, info)
            gas.run(builds)
            info["gasFinishedUTC"] = utc()
            metadata("Anvil", info)
        if args.mode in ("sepolia", "report") and not (PUBLIC / "E02_gas.csv").is_file():
            parser.error("Run python -m step2 local first")
        if args.mode == "sepolia":
            summary.times("Anvil", summary.read(PUBLIC / "E01_Anvil_confirmation.csv"))
            summary.gas_values(summary.read(PUBLIC / "E02_gas.csv"))
            sepolia.run(network.artifacts(), True, args.replace)
        summary.run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Interrupted. Keep local progress and resume with the same command.")
    except Exception as exc:
        msg = str(exc) if type(exc) is ValueError and "://" not in str(exc) else rpc.details(exc)
        sys.exit(f"Step 2 stopped | {msg} | keep runtime/step2 and results/step2")
