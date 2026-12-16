"""CLI for one isolated Anvil run or a resumable deployment to Sepolia."""

import argparse
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from offchain.oracle import require
from offchain.step3 import local_anvil
from . import deploy, seed, scenario, rpc
from web3.exceptions import Web3RPCError
from .evidence import audit, publish, verify
from .network import (CHAIN, ROOT, ROLES, SEPOLIA, WORK, Chain, accounts, admin_file, artifacts,
                      check, connection, fee_cap, getpass, unlocked, write_file)


@contextmanager
def exclusive(path):
    # OS releases the lock even if the process is interrupted.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def execute(c, mode, retry=False):
    deploy.deploy(c)
    if mode == "deploy":
        return
    seed.seed(c)
    if mode == "seed":
        return
    scenario.run(c, retry)
    audit(c.w, c.state)
    target = ROOT / "deployments" / "31337.json" if c.local else c.work / "public.json"
    publish(c.state, target)
    if not c.local:
        print("Now run: python -m step8 verify")


def cli(single):
    parser = argparse.ArgumentParser(description=__doc__)
    if not single:
        parser.add_argument("mode", choices=["local", "check", "sepolia", "verify"])
    parser.add_argument("--resume", action="store_true",
                        help="Require an existing Sepolia journal and check it before continuing")
    parser.add_argument("--broadcast", action="store_true", help="Sign and send Sepolia transactions")
    parser.add_argument("--new-proposal", action="store_true", help="Replace an expired proposal, reusing contracts")
    parser.add_argument("--sourcify", action="store_true", help="Verify using Sourcify only, without an API key")
    args = parser.parse_args()
    mode = single or args.mode
    require(not args.sourcify or mode == "verify", "Use --sourcify with verify only")
    require(not args.resume or mode in ("check", "sepolia", "deploy", "seed", "scenario"),
            "Use --resume for Sepolia or check only")
    require(not args.new_proposal or mode in ("sepolia", "scenario"), "Use --new-proposal with scenario only")
    if mode == "local":
        require(not args.broadcast, "The local command does not need --broadcast")
        builds = artifacts()
        WORK.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=WORK) as tmp, local_anvil() as url:
            w = connection(url, CHAIN)
            require(w.eth.block_number == 0, "Expected a fresh Anvil")
            c = Chain(w, builds, Path(tmp), dict(zip(ROLES, w.eth.accounts)))
            execute(c, "local")
            for f in ("model.json", "snapshot.json", "report.json"):
                write_file(WORK / "local" / f, (c.work / f).read_bytes())
        return
    if mode not in ("check", "verify"):
        require(args.broadcast, "Sepolia writes require --broadcast. Run python -m step8 check first.")
    require(not args.broadcast or mode not in ("check", "verify"), "This command does not use --broadcast")
    work = WORK / "sepolia"
    with exclusive(work / "run.lock"):
        progress = work / "progress.json"
        state = json.loads(progress.read_bytes()) if progress.exists() else {}
        require(not args.resume or state.get("tx"),
                "No saved transactions. Restore runtime/step8/sepolia/progress.json before resuming")
        url = os.environ.get("SEPOLIA_RPC_URL", "https://ethereum-sepolia-rpc.publicnode.com")
        w = connection(url, SEPOLIA)
        if mode == "check" and args.resume:
            cap = fee_cap()
            check(w, state["roles"]["admin"], cap, False)
            deploy.check_resume(w, state, artifacts(), cap)
            return
        if mode == "check":
            admin = unlocked(admin_file(), getpass.getpass("Foundry keystore password: "))
            check(w, admin.address, fee_cap(), not state.get("tx"))
            if state:
                require((admin.address, fee_cap()) == (state["roles"]["admin"], state["capWei"]),
                        "Use the original deployer and LR2_MAX_GWEI to resume")
            print("CHECK OK | no transactions sent")
            return
        if mode == "verify":
            verify(w, work, args.sourcify)
            return
        require(state or not (ROOT / "deployments/11155111.json").exists(),
                "A public deployment already exists. Restore your local progress before resuming.")
        if mode in ("seed", "scenario"):
            require(len(state.get("contracts", {})) == 4, "Run the deploy stage first")
        builds = artifacts()
        cap = fee_cap()
        if args.resume:
            deploy.check_resume(w, state, builds, cap)
            backup = work / "progress.before-rpc-fix.json"
            if not backup.exists():
                write_file(backup, progress.read_bytes())
        keys, vault = accounts(w, state, cap)
        roles = {name: account.address for name, account in keys.items()}
        c = Chain(w, builds, work, roles, keys, vault, cap)
        execute(c, mode, args.new_proposal)


def main(single=None):
    try:
        cli(single)
    except KeyboardInterrupt:
        sys.exit("Interrupted. Keep the local progress, then repeat the same command.")
    except Web3RPCError as exc:
        advice = ("Retry verification only." if "verify" in sys.argv else "Run python -m step8 check --resume.")
        sys.exit("Step 8 stopped: " + rpc.details(exc) + ". Keep progress.json. " + advice)
    except Exception as exc:
        # Provider errors can include URLs or signed payloads. Do not echo them.
        detail = str(exc) if type(exc) in (ValueError, FileNotFoundError) else type(exc).__name__
        advice = (" Keep progress.json. Retry verification only." if "verify" in sys.argv
                  else " Keep progress.json. Check RPC and the last transaction.")
        sys.exit("Step 8 stopped: " + detail.rstrip(".") + "." + advice)
