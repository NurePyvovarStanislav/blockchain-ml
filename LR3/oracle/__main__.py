import argparse
import sys

from . import store
from .decision import OUTPUT, Refused, require
from .worker import Worker


def main():
    cli = argparse.ArgumentParser(description="LR3 oracle. Only demo starts a private Anvil.")
    cli.add_argument("command", choices=["demo", "once", "watch"])
    cli.add_argument("--proposal", type=int, help="only this proposal ID")
    cli.add_argument("--sepolia", action="store_true", help="enable signing on Sepolia for one ID")
    cli.add_argument("--local-run", help=argparse.SUPPRESS)
    cli.add_argument("--limit", type=int, help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.command == "demo":
        require(not args.sepolia and not args.proposal, "demo is local only")
        from .demo import run
        run()
        return
    if args.sepolia:
        require(not args.local_run and args.proposal and args.proposal > 0,
                "Sepolia requires an explicit --proposal ID")
    folder = OUTPUT
    if args.local_run:
        folder = (OUTPUT / args.local_run).resolve()
        require(folder.parent == OUTPUT and folder.name.startswith("demo-"), "Invalid local run")
    db = store.connect(folder)
    try:
        Worker(folder, db, args.sepolia).run(args.command == "watch", args.proposal, args.limit)
    except Exception as exc:
        store.log(db, "worker", "STOP | " + (str(exc) if isinstance(exc, Refused) else type(exc).__name__))
        raise SystemExit(1) from None
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped")
    except Exception as exc:
        sys.exit("STOP | " + (str(exc) if isinstance(exc, Refused) else type(exc).__name__))
