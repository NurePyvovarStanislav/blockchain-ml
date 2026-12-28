import argparse
import os

os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
from threadpoolctl import threadpool_limits

from . import OUT
from .common import environment, save


def experiments():
    from ml import evaluate, grouping, version

    from . import quality, registry, sensitivity, speed

    OUT.mkdir(parents=True, exist_ok=True)
    env = environment()
    model = version.load_model(version.MODEL, version.release_hash())
    features, votes, labels = evaluate.histories()
    windows = {k: features[features.split == k] for k in ("train", "validation", "test")}
    if (
        [len(w) for w in windows.values()] != [3600, 1200, 1200]
        or model["lr"]["params"]["C"] != 10
        or model["lr"]["threshold"] != 0.5
    ):
        raise ValueError("Expected frozen LR1 windows and LR3 release")
    raw = {k: evaluate.raw_features(f, votes) for k, f in windows.items()}
    with threadpool_limits(limits=1):
        speed.run(model, raw)
        matrices = {k: version.matrix(model, r) for k, r in raw.items()}
        x = matrices["test"]
        links, history = grouping.history(x.index)
        expected = quality.compare(model, features, labels, matrices, links, history)
        truth = labels.loc[x.index]
        sensitivity.noise(model, windows["test"], votes, links, truth, expected)
        sensitivity.learning(model, windows["train"], votes, labels, raw["validation"])
        xt = matrices["train"]
        registry.run(model, xt, labels.loc[xt.index, "label"], x, links, history, truth, expected)
    from .summary import fingerprints

    env["data_sha256"] = fingerprints()
    save("environment.json", env)


def main():
    parser = argparse.ArgumentParser(description="LR4 step 4. Local CPU and disposable Anvil.")
    parser.add_argument("command", choices=["local", "report"])
    args = parser.parse_args()
    if args.command == "local":
        experiments()
    from . import summary

    summary.build(update=args.command == "local")


if __name__ == "__main__":
    main()
