"""One command, a disposable chain, the step 6 watcher and the local UI."""
import argparse
import json
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from web3 import Web3

from oracle import demo
from oracle.decision import LR2, ROOT, OUTPUT, version
from .api import App, ETHERS, serve


@contextmanager
def sandbox(wallet=None):
    if not ETHERS.exists():
        raise SystemExit("Run npm ci --ignore-scripts in LR3")
    subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=OUTPUT, prefix="demo-ui-"))
    try:
        with demo.anvil() as w:
            dao, reg, voters, admin, recipient, _ = demo.setup(w, folder)
            # Seed one real DAO decision for inspection. Further proposals start in the UI.
            pid = demo.vote(w, dao, admin, recipient, voters, len(voters))
            cli = [sys.executable, "-m", "oracle"]
            opts = ["--local-run", folder.name]
            subprocess.run(cli + ["once"] + opts, cwd=ROOT, check=True)
            demo.send(w, dao.functions.finalize(pid), admin)
            if wallet:
                addr = Web3.to_checksum_address(wallet)
                if addr in w.eth.accounts or int(addr, 16) == 0 or w.eth.get_code(addr):
                    raise SystemExit("Use a separate test wallet")
                token = demo.chain.contract(w, "GovernanceToken", dao.functions.token().call())
                demo.send(w, token.functions.transfer(addr, 400 * demo.DGT), voters[0])
                w.eth.wait_for_transaction_receipt(w.eth.send_transaction(
                    {"from": admin, "to": addr, "value": demo.DGT}))
                mapping = version.read(folder / "wallets.json")
                mapping[addr] = mapping.pop(voters[0])
                (folder / "wallets.json").write_text(json.dumps(mapping))
            users = [dict(address=admin, name="Автор пропозицій"),
                     dict(address=recipient, name="Отримувач виплати")]
            for i, address in enumerate(voters):
                if i == 0 and wallet:
                    continue
                units = [400, 120][i] if i < 2 else 16
                users.append(dict(address=address, name=f"Виборець {i+1} · {units} DGT"))
            app = App(w, dao, reg, folder, users)
            proc = subprocess.Popen(cli + ["watch"] + opts, cwd=ROOT)
            try:
                yield app
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
    finally:
        (folder / ".env").unlink(missing_ok=True)


def stop(*_):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, stop)
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--wallet", help="Optional public address to receive local test DGT")
    args = parser.parse_args()
    if args.wallet and not Web3.is_address(args.wallet):
        parser.error("Expected a public EVM address")
    try:
        with sandbox(args.wallet) as app, serve(app, args.port) as http:
            print(f"ANVIL | {app.cfg['rpc']} | chain 31337")
            print(f"READY | http://127.0.0.1:{http.server_port} | Ctrl+C to stop", flush=True)
            http.serve_forever()
    except KeyboardInterrupt:
        print("Stopped")


if __name__ == "__main__":
    main()
