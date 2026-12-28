"""E14. Replay the saved read-only fee observations with integer wei arithmetic."""

import csv
import json
from datetime import datetime
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "step8"
N = 1000 * 30
NAMES = ("GovernanceToken", "Treasury", "SybilRegistry", "DAOGovernance")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def profile(network):
    file = ROOT / "results" / "step2" / f"E01_{network}_confirmation.csv"
    with file.open(encoding="utf-8-sig", newline="") as f:
        data = [
            r
            for r in csv.DictReader(f)
            if r["method"] == "commitVote"
            and r["role"] == "alice"
            and r["status"] == "ok"
        ]
    if len(data) != 5 or len({r["repeat"] for r in data}) != 5:
        raise ValueError("E01 series")
    return median(int(r["gasUsed"]) for r in data)


def validate(samples):
    if [s["repeat"] for s in samples] != list(range(1, 6)):
        raise ValueError("Expected pairs 1..5")
    last = {}
    for s in samples:
        if (
            s["experiment"] != "E14"
            or s["status"] != "OK"
            or int(s["eth_gasPrice"], 16) != s["price_wei"]
            or s["price_wei"] <= 0
        ):
            raise ValueError("L1 quote")
        t = datetime.fromisoformat(s["utc"])
        if (
            t.tzinfo is None
            or not t < datetime.fromisoformat(s["end"])
            or ("end" in last and t <= last["end"])
        ):
            raise ValueError("UTC")
        last["end"] = datetime.fromisoformat(s["end"])
        for network in ("ethereum", "arbitrum"):
            h = s[network]["height"]
            if h <= last.get(network, 0):
                raise ValueError("Block did not advance")
            last[network] = h
        if s["components"]["commitVote"]["bytes"] != 68:
            raise ValueError("Calldata")
        for name in ("commitVote", *NAMES):
            part = s["components"][name]
            raw = bytes.fromhex(part["raw"][2:])
            fields = [part["l1_gas"], part["base_wei"], part["parent_estimate_wei"]]
            if (
                len(raw) != 96
                or [int.from_bytes(raw[i : i + 32], "big") for i in (0, 32, 64)]
                != fields
                or min(fields) <= 0
            ):
                raise ValueError("NodeInterface quote")
            if (
                part["payload_sha256"]
                != samples[0]["components"][name]["payload_sha256"]
            ):
                raise ValueError("Changed payload")


def fees(gas, price, part):
    # The first field is already in L2 gas units. Include it exactly once.
    return gas * price, (gas + part["l1_gas"]) * part["base_wei"]


def rows(samples):
    validate(samples)
    tx = read(ROOT.parent / "LR2" / "deployments" / "31337.json")["transactions"]
    gas = {name: tx["deploy." + name]["gasUsed"] for name in NAMES}
    g = profile("Anvil")
    alt = profile("Sepolia")
    out = []
    for s in samples:
        parts = s["components"]
        p = s["price_wei"]
        c = parts["commitVote"]
        l1, l2 = fees(g, p, c)
        a, b = fees(alt, p, c)
        deploy1, deploy2 = map(sum, zip(*(fees(gas[k], p, parts[k]) for k in gas)))
        out.append(
            dict(
                repeat=s["repeat"],
                utc=s["utc"],
                ethereum_block=s["ethereum"]["height"],
                arbitrum_block=s["arbitrum"]["height"],
                gas=g,
                gas_price_wei=p,
                l2_base_wei=c["base_wei"],
                data_gas=c["l1_gas"],
                l2_publication_wei=c["l1_gas"] * c["base_wei"],
                l1_wei=l1,
                l2_wei=l2,
                diff_wei=l1 - l2,
                month_l1_wei=l1 * N,
                month_l2_wei=l2 * N,
                month_diff_wei=(l1 - l2) * N,
                deploy_gas=sum(gas.values()),
                deploy_l1_wei=deploy1,
                deploy_l2_wei=deploy2,
                alternate_gas=alt,
                alternate_month_l1_wei=a * N,
                alternate_month_l2_wei=b * N,
            )
        )
    return out


def stats(data):
    summary = []
    for key in data[0]:
        if not key.endswith("_wei"):
            continue
        values = [r[key] for r in data]
        # For 5 observations the inclusive quartiles are order statistics.
        _, q1, m, q3, _ = sorted(values)
        summary.append(
            dict(
                metric=key,
                minimum=min(values),
                q1=int(q1),
                median=int(m),
                q3=int(q3),
                maximum=max(values),
            )
        )
    return summary


def write(path, data):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)


def plot(data, path):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, ax = plt.subplots(figsize=(9, 3.55))
    x = list(range(5))
    for shift, field, title, color in [
        (-0.19, "l1_wei", "Ethereum", "#254C72"),
        (0.19, "l2_wei", "Arbitrum One", "#008474"),
    ]:
        values = [r[field] / 1e12 for r in data]
        bars = ax.bar([j + shift for j in x], values, 0.37, label=title, color=color)
        ax.bar_label(
            bars, [f"{v:.2f}".replace(".", ",") for v in values], padding=3, fontsize=11
        )
    ax.set_xticks(x, [r["utc"][11:19] for r in data], fontsize=11)
    ax.set_ylabel("Комісія за виклик, мкETH", fontsize=12)
    ax.set_xlabel("Початок зрізу, UTC (28.12.2026)", fontsize=12)
    ax.set_ylim(0, 1.25 * max(max(r["l1_wei"], r["l2_wei"]) for r in data) / 1e12)
    ax.grid(axis="y", alpha=0.28)
    ax.set_axisbelow(True)
    ax.spines[["right", "top"]].set_visible(False)
    ax.legend(
        loc="lower center", bbox_to_anchor=(0.5, 1), frameon=False, ncol=2, fontsize=12
    )
    fig.tight_layout(pad=0.5)
    fig.savefig(path, dpi=210)
    plt.close(fig)


def report(dest=OUT):
    data = rows(read(dest / "quotes.json")["samples"])
    summary = stats(data)
    write(dest / "pairs.csv", data)
    write(dest / "summary.csv", summary)
    plot(data, dest / "fees.png")
    m = {r["metric"]: r["median"] for r in summary}
    print("E14 | 5 paired quotes | commitVote |", data[0]["gas"], "gas | 68 B")
    print(
        "30,000 calls | Ethereum %.8f ETH | Arbitrum One %.8f ETH"
        % (m["month_l1_wei"] / 1e18, m["month_l2_wei"] / 1e18)
    )
    print(
        "Median paired saving %+.8f ETH | hypothesis %s"
        % (
            m["month_diff_wei"] / 1e18,
            "supported" if m["diff_wei"] > 0 else "not supported",
        )
    )
    print("STEP 8 OK |", dest)
