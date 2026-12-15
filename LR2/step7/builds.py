"""Build isolated snapshots of LR2. No checkout/reset and no writes to src or out."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from offchain.chain import ROOT
from offchain.oracle import require

# LR2/src/DAOGovernance.sol from 2bf28a1834456d1c769c7e63fc2577779d15f68d.
# A blob ID works before, during and after committing the patch.
BASE_BLOB = "21d797f693951c2b6f3e0f0157071e07da827f44"
CONTRACTS = ("GovernanceToken", "Treasury", "SybilRegistry", "DAOGovernance")


def sources():
    path = ROOT / "src" / "DAOGovernance.sol"
    result = subprocess.run(["git", "cat-file", "blob", BASE_BLOB], cwd=ROOT, capture_output=True)
    require(result.returncode == 0, "Missing Step 6 Git history. Run in the full blockchain-ml clone.")
    old = result.stdout.decode("utf-8").replace("\r\n", "\n")
    new = path.read_text(encoding="utf-8")

    # Two intermediate controls isolate the effect of each change. Copy only
    # the indicated sections from the actual sources, without patching either file.
    def section(src, start, end):
        first = src.index(start)
        return src[first:src.index(end, first)]

    proposal = ("struct StoredProposal {", "struct Ballot {")
    submit = ("function submitMarks(", "function _applyMark(")
    first = old.replace(section(old, *proposal), section(new, *proposal), 1)
    second = new.replace(section(new, *submit), section(old, *submit), 1)
    require(len({old, first, second, new}) == 4, "Expected all three changes in DAOGovernance.sol")
    return {"before": old, "proposal": first, "ballot": second, "after": new}


def compile_all():
    with tempfile.TemporaryDirectory(prefix="lr2-gas-") as temp:
        root = Path(temp)
        shutil.copyfile(ROOT / "foundry.toml", root / "foundry.toml")
        shutil.copytree(ROOT / "src", root / "src")
        oz = Path("node_modules/@openzeppelin/contracts")
        shutil.copytree(ROOT / oz, root / oz)
        # Normalize Windows checkouts, including Solidity metadata inputs.
        for path in root.rglob("*.sol"):
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))

        builds = {}
        for name, source in sources().items():
            print("Building", name, flush=True)
            (root / "src" / "DAOGovernance.sol").write_bytes(source.encode("utf-8"))
            subprocess.run(["forge", "build", "--root", str(root), "--force", "--quiet"],
                           cwd=root, check=True, timeout=180)
            artifacts = {}
            for contract in CONTRACTS:
                file = root / "out" / (contract + ".sol") / (contract + ".json")
                artifact = json.loads(file.read_bytes())
                meta = artifact["metadata"]
                config = meta["settings"]
                require(meta["compiler"]["version"].split("+")[0] == "0.8.28"
                        and config["evmVersion"] == "cancun" and config["optimizer"]["enabled"]
                        and config["optimizer"]["runs"] == 200 and not config.get("viaIR"),
                        "Unexpected build profile")
                artifacts[contract] = {"abi": artifact["abi"], "bytecode": artifact["bytecode"]["object"]}
                if builds:
                    ref = builds["before"][contract]
                    require(artifact["abi"] == ref["abi"], f"ABI mismatch in {contract}")
                    if contract != "DAOGovernance":
                        require(artifacts[contract] == ref, f"Unrelated bytecode change in {contract}")
            builds[name] = artifacts
        return builds
