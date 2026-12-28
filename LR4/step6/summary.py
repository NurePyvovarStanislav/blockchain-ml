"""Validate the saved observations before producing any NFR values."""

import json
from collections import Counter
from itertools import product
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd

from . import BAD, CONTRACTS, FAILURES, FILES, OUT, ROOT, SEEDS, digest, metadata, need

REPS = range(1, 6)
SHOTS = ("file", "transaction", "rpc", "sqlite", "deadline")


def pct(v):
    return f"{v:.2f}".replace(".", ",") + " %"


def inputs():
    a, b = [json.loads(metadata(k).read_text(encoding="utf-8")) for k in FILES]
    for run, (key, files) in zip((a, b), FILES.items()):
        need(run["stage"] == key and run["status"] == "OK", f"Repeat {key} before reporting")
        need(run["sha256_lf"] == {f: digest(OUT / f) for f in files}, f"Changed {key} data")
    for k in (
        "os",
        "cpu",
        "python",
        "anvil",
        "forge",
        "model_sha256",
        "data_sha256",
        "versions",
        "seeds",
    ):
        need(a[k] == b[k], "Different environments: " + k)
    for k, v in a["code_sha256"].items():
        if not k.startswith("LR4/step6/"):
            need(b["code_sha256"].get(k) == v, "Different inputs: " + k)
    return b, [pd.read_csv(OUT / f, keep_default_na=False) for names in FILES.values() for f in names]


def e11(tests, cov):
    expected = set(product(REPS, (*CONTRACTS, "Total"), ("lines", "branches")))
    need(
        len(cov) == len(expected) and set(zip(cov["repeat"], cov.condition, cov.metric)) == expected,
        "Contract missing or duplicated",
    )
    need(
        set(tests["repeat"]) == set(REPS)
        and not tests.duplicated(["repeat", "condition", "metric"]).any(),
        "Incomplete test suite",
    )
    need(tests.value.eq(tests.status.eq("Success").astype(int)).all(), "Invalid test values")
    need(
        tests.groupby(["condition", "metric"]).size().eq(len(REPS)).all(),
        "Test list changed between runs",
    )
    counts = []
    for rep, seed in enumerate(SEEDS, 1):
        t = tests[tests["repeat"] == rep]
        c = cov[cov["repeat"] == rep]
        need((t.seed == seed).all() and (c.seed == seed).all(), "Unexpected seed")
        counts.append(int((t.status == "Success").sum()))
        for metric in ("lines", "branches"):
            g = c[c.metric == metric]
            need(
                (g.hits >= 0).all() and (g.total > 0).all() and (g.hits <= g.total).all(),
                "Bad counters",
            )
            need(np.allclose(g.value, 100 * g.hits / g.total), "Wrong percentage")
            for col in ("total", "hits"):
                need(
                    g[g.condition == "Total"][col].item() == g[g.condition != "Total"][col].sum(),
                    "Wrong weighted total",
                )
    overall = cov[cov.condition == "Total"]
    return (
        min(counts) >= 35
        and tests.status.eq("Success").all()
        and bool((100 * overall.hits >= 85 * overall.total).all())
    )


def e12(rows, tx):
    need(
        len(rows) == 25 and set(zip(rows["repeat"], rows.condition)) == set(product(REPS, BAD)),
        "Incomplete E12",
    )
    errors = {
        "file": "Хеш не збігається",
        "version": "VersionMismatch",
        "role": "InvalidOracle",
        "duplicate": "DuplicateFlag",
        "closed": "WrongPhase(2,3)",
    }
    for r in rows.itertuples():
        need(r.control and r.observed == errors[r.condition], "Missing control or wrong reason")
        if r.condition == "file":
            need(not r.tx_hash, "Unexpected transaction for local verification")
        else:
            q = tx[(tx["repeat"] == r.repeat) & (tx.tx_hash == r.tx_hash)]
            need(
                len(q) == 1 and q.status.item() == "REVERT" and q.experiment.item() == "E12",
                "Missing rollback",
            )
    return bool(
        rows.status.eq("OK").all() and rows.value.eq(1).all() and rows.before.eq(rows.after).all()
    )


def controls(rows):
    need(
        len(rows) == 10
        and set(zip(rows["repeat"], rows.condition)) == set(product(REPS, ("api", "model"))),
        "Incomplete API or model controls",
    )
    for r in rows.itertuples():
        expected = "HTTP 403" if r.condition == "api" else "Model SHA-256 mismatch"
        need(
            r.control and r.observed == expected and r.status == "OK" and r.value == 1,
            "Invalid control result",
        )


def e13(rows, tx):
    need(
        set(tx["repeat"]) == set(REPS) and tx.status.isin(["REVERT", "OK"]).all(),
        "Missing transactions",
    )
    grid = {(i, "replay", n) for i in REPS for n in REPS} | {(i, k, 1) for i in REPS for k in FAILURES}
    need(
        len(rows) == 45 and set(zip(rows["repeat"], rows.condition, rows.delivery)) == grid,
        "Incomplete E13",
    )
    need(
        not tx.duplicated(["repeat", "tx_hash"]).any() and tx.gasUsed.gt(0).all(),
        "Invalid transaction record",
    )
    for rep, g in tx.groupby("repeat"):
        failed = g[g.status == "REVERT"]
        need(len(failed) == 5 and len(g[g.method == "claim"]) == 1, "Unexpected claims or reverts")
        need(
            Counter(g.loc[g.status == "OK", "method"])
            == Counter(
                propose=4,
                commitVote=128,
                revealVote=128,
                beginAnalysis=4,
                submitMarks=7,
                completeAnalysis=3,
                finalize=1,
                pause=1,
                unpause=1,
                execute=1,
                claim=1,
            ),
            "Unexpected transaction counts",
        )
    for r in rows.itertuples():
        expired = r.condition == "deadline"
        partial = r.condition in ("rpc", "sqlite", "deadline")
        need(
            r.applied_before == (5 if partial else 10) and r.applied_after == (5 if expired else 10),
            "Unexpected mark count",
        )
        need(
            r.phase_after == (7 if expired else 4 if r.condition == "transaction" else 3), "Wrong phase"
        )
        need(
            r.completed_after == int(not expired)
            and r.started_after == 1
            and r.adjusted_after == r.applied_after,
            "Wrong events",
        )
        need(
            r.txs_before == (2 if partial else 4) and r.txs_after == (2 if expired else 4),
            "Unexpected worker writes",
        )
        need(
            (r.rolling_after == r.marks_hash) == (not expired) and r.journal_after >= r.journal_before,
            "Invalid checkpoint",
        )
        need(
            r.balance_wei_before == r.balance_wei_after
            and not any(
                (
                    r.reserved_wei_before,
                    r.reserved_wei_after,
                    r.claimable_wei_before,
                    r.claimable_wei_after,
                    r.reserved_after,
                )
            ),
            "Unexpected payout",
        )
        if r.condition in ("replay", "transaction", "deadline"):
            need(r.rolling_before == r.rolling_after, "Unplanned update")
        if r.condition != "replay":
            need(bool(r.notice), "Missing UI notice")
        if r.condition == "transaction":
            q = tx[(tx["repeat"] == r.repeat) & (tx.tx_hash == r.failed_tx)]
            need(
                len(q) == 1 and q.method.item() == "execute" and q.status.item() == "REVERT",
                "No rejected receipt",
            )
    replay = rows[rows.condition == "replay"]
    need(
        replay.groupby("repeat")[["job", "report_hash", "data_hash", "rolling_after"]]
        .nunique()
        .eq(1)
        .all()
        .all(),
        "Different replay job",
    )
    return bool(
        rows.status.eq("OK").all()
        and rows.value.eq(1).all()
        and rows[["duplicates", "lost", "wrong_payouts"]].eq(0).all().all()
    )


def stats(tests, cov, guards, recovery):
    rows = []

    def series(case, condition, metric, values):
        need(len(values) == 5, "Missing repeats")
        q = np.quantile(values, [0, 0.25, 0.5, 0.75, 1])
        rows.append(
            dict(
                experiment=case,
                condition=condition,
                metric=metric,
                n=5,
                **dict(zip(("min", "q1", "median", "q3", "max"), q)),
            )
        )

    series("E11", "Forge", "passed", tests.groupby("repeat").value.sum())
    for (name, key), g in cov.groupby(["condition", "metric"]):
        series("E11", name, key + "_pct", g.value)
    for name, g in guards.groupby("condition"):
        series(g.experiment.iloc[0], name, "rejected_pct", 100 * g.value)
    for name, g in recovery.groupby("condition"):
        for field in ("duplicates", "lost", "wrong_payouts", "value"):
            series(
                "E13",
                name,
                field if field != "value" else "checks_ok",
                g.groupby("repeat")[field].sum(),
            )
    pd.DataFrame(rows).to_csv(OUT / "statistics.csv", index=False)


def nfr(checks, update):
    path = ROOT / "nfr.csv"
    data = pd.read_csv(path, dtype=str, keep_default_na=False)
    for id, (ok, actual, reason) in checks.items():
        mask = data.iloc[:, 0] == id
        need(mask.sum() == 1, "Missing requirement " + id)
        data.loc[mask, ["Фактичне значення", "Виконано", "Пояснення"]] = [
            actual,
            "Так" if ok else "Ні",
            reason,
        ]
        print(id, "MET" if ok else "NOT MET", actual)
    data[data.iloc[:, 0].isin(checks)].to_csv(OUT / "nfr_step6.csv", index=False, encoding="utf-8-sig")
    if update:
        tmp = path.with_suffix(".step6.tmp")
        tmp.write_bytes(
            data.to_csv(
                index=False, lineterminator="\r\n" if b"\r\n" in path.read_bytes() else "\n"
            ).encode("utf-8-sig")
        )
        tmp.replace(path)


def build(update=False):
    from . import report

    meta, (t, c, g, r, tx, extra) = inputs()
    controls(extra)
    ok1, ok2, ok3 = e11(t, c), e12(g, tx), e13(r, tx)
    totals = c[c.condition == "Total"].groupby("metric").value.min()
    tests = t.groupby("repeat").value.sum().min()
    checks = {
        "NFR-06": (
            ok1,
            f"Мінімум {tests} успішних, невдалих {(t.status == 'Failure').sum()}. Рядки {pct(totals['lines'])}, гілки {pct(totals['branches'])}.",
            "5 запусків Forge. Сумарні лічильники чотирьох контрактів LR2/src.",
        ),
        "NFR-07": (
            ok2,
            f"Відхилено {g.value.sum()} із 25 ({pct(100 * g.value.mean())}).",
            "5 сценаріїв із позитивним контролем. Перевірено причину, стан DAO та баланс скарбниці.",
        ),
        "NFR-08": (
            ok3,
            f"Дублікатів {r.duplicates.sum()} за 25 доставок. Хибних виплат {r.wrong_payouts.sum()}, втрат {r.lost.sum()}.",
            "По 5 перевірок RPC, SQLite, Expired і відхилення execute. Перевірено повідомлення у браузері.",
        ),
    }
    stats(t, c, pd.concat([g, extra], ignore_index=True), r)
    report.make(meta, t, c, g, r, extra, (ok1, ok2, ok3))
    nfr(checks, update)
    dest = OUT.parent / "LR4_Step6_Results.zip"
    public = (
        [f for files in FILES.values() for f in files]
        + [metadata(k).name for k in FILES]
        + [n + ".png" for n in SHOTS]
        + ["statistics.csv", "nfr_step6.csv", "E11.png", "E12.png", "E13.png"]
    )
    with ZipFile(dest, "w", ZIP_DEFLATED) as z:
        for name in public:
            z.write(OUT / name, "LR4/results/step6/" + name)
    print("STEP 6 OK | results/step6/LR4_Step6.docx | results/" + dest.name)
