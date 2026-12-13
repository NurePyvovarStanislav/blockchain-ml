"""Read-only verification for one downloaded file. Does not open the local DB."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

from .chain import references
from .storage import file_hash


def verify_file(path: Path, expected: str) -> bool:
    actual = file_hash(path)
    match = actual == expected.lower()
    print(f"[{'MATCH' if match else 'MISMATCH'}] {path.name} ({path.stat().st_size} bytes)")
    print(f"  file SHA-256  {actual}")
    return match


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-url", required=True)
    parser.add_argument("--chain-id", required=True, type=int)
    parser.add_argument("--dao", required=True)
    parser.add_argument("--proposal", required=True, type=int)
    parser.add_argument("kind", choices=("data", "report", "model"))
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.dao) or args.proposal <= 0:
        parser.error("Expected a DAO address and a positive proposal ID")
    try:
        block, expected = references(args.rpc_url, args.chain_id, args.dao, args.proposal)
        print(f"chain={args.chain_id} dao={args.dao} proposal={args.proposal} block={block}")
        print(f"  on-chain      {expected[args.kind]}")
        return 0 if verify_file(args.file, expected[args.kind]) else 1
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Verification error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
