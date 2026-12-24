"""E02. Three independent first batches, paired on a pre-analysis snapshot."""

from offchain.oracle import GROUP, MODEL, VERSION, classify, members, require
from offchain.step3 import CHAIN, DGT, local_anvil
from step7.scenario import DAO, Trial, digest
from web3 import Web3

from . import PUBLIC, REPS, SIZES, VOTERS
from .common import csv_file, utc


class GasTrial(Trial):
    def send(self, phase, name, method, *args, **kwargs):
        if name == DAO and method == "constructor":
            # Automining advances time once per ballot. Each phase must fit 102 tx.
            args = (*args[:-4], 180, 180, 600, 60)
        start = utc()
        receipt = super().send(phase, name, method, *args, **kwargs)
        if method in ("submitMarks", "finalize"):
            self.sample.append(
                dict(
                    method=method,
                    sentUTC=start,
                    receiptUTC=utc(),
                    tx=Web3.to_hex(receipt.transactionHash),
                    block=receipt.blockNumber,
                    blockHash=Web3.to_hex(receipt.blockHash),
                    gasUsed=receipt.gasUsed,
                )
            )
        return receipt

    def batch(self, voters, k, rep):
        self.sample = []
        weights = [dict(voter=v.lower(), weight=str(units * DGT)) for v, units, _ in voters]
        candidates = classify(weights, members(MODEL.read_bytes()))
        require(len(candidates) == 30 and self.proposal().revealedCount == len(voters), "Wrong electorate")
        flags = candidates[:k]
        data = digest({"proposal": 1, "voters": weights})
        report = digest({"dataHash": data.hex(), "flags": flags})
        who = [Web3.to_checksum_address(f["voter"]) for f in flags]
        group = Web3.to_bytes(hexstr=GROUP)
        encode = self.w.codec.encode
        mark = Web3.keccak(
            encode(
                ["uint256", "address", "uint256", "bytes32", "bytes32", "bytes32", "uint256"],
                [CHAIN, self.dao.address, 1, Web3.to_bytes(hexstr=VERSION), data, report, k],
            )
        )
        for addr in who:
            mark = Web3.keccak(encode(["bytes32", "address", "bytes32"], [mark, addr, group]))
        self.send("vote", DAO, "beginAnalysis", 1, VERSION, data, report, mark, k, actor=self.oracle)
        self.send("vote", DAO, "submitMarks", 1, who, [group] * k, actor=self.oracle)
        self.send("vote", DAO, "completeAnalysis", 1, actor=self.oracle)
        self.send("vote", DAO, "finalize", 1)
        p = self.proposal()
        a = p.analysis
        require(
            a.completed
            and a.appliedCount == a.expectedCount == k
            and a.rollingHash == a.marksHash == mark
            and p.adjustedFor == 400 * DGT
            and p.adjustedAgainst == (600 - 12 * k) * DGT
            and p.outcome == (4 if k == 30 else 5),
            "Analysis or outcome mismatch",
        )
        return [
            dict(
                experiment="E02",
                network="Anvil",
                repeat=rep,
                voters=len(voters),
                batch=k,
                metric="gasUsed",
                unit="gas",
                status="ok",
                outcome="Queued" if p.outcome == 4 else "Rejected",
                dataHash=Web3.to_hex(data),
                reportHash=Web3.to_hex(report),
                marksHash=Web3.to_hex(mark),
                dao=self.dao.address,
                **r,
            )
            for r in self.sample
        ]


def run(builds):
    simple = {n: dict(abi=b["abi"], bytecode=b["bytecode"]["object"]) for n, b in builds.items()}
    rows = []
    for i, count in enumerate(VOTERS):
        for rep in range(1, REPS + 1):
            k = 0
            try:
                with local_anvil() as url:
                    trial = GasTrial(url, simple)
                    trial.rpc("anvil_setNonce", trial.admin, hex(i * REPS + rep))
                    voters = trial.setup(count - 32)
                    trial.vote(voters)
                    trial.rpc("evm_mine")
                    for k in SIZES:
                        checkpoint = trial.rpc("evm_snapshot")
                        rows.extend(trial.batch(voters, k, rep))
                        require(trial.rpc("evm_revert", checkpoint), "Cannot restore pre-analysis snapshot")
            except (Exception, KeyboardInterrupt) as exc:
                csv_file(
                    PUBLIC / "E02_error.csv",
                    [
                        dict(
                            experiment="E02",
                            network="Anvil",
                            utc=utc(),
                            repeat=rep,
                            voters=count,
                            batch=k,
                            status="error",
                            error=type(exc).__name__,
                        )
                    ],
                )
                raise
            print(f"E02 | {count} voters | {rep}/{REPS} | batches 1, 10, 30 OK", flush=True)
    csv_file(PUBLIC / "E02_gas.csv", rows)
