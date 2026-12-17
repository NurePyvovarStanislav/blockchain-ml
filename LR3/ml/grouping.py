"""LR1 group validation on the classifier's candidates only."""
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.spatial.distance import pdist, squareform
from sklearn.cluster import DBSCAN, HDBSCAN
from sklearn.model_selection import ParameterGrid

from .baseline import metrics
from .prepare import DATA, subset

GRIDS = {
    "DBSCAN": {"eps": [0.2, 0.35, 0.5], "min_samples": [3, 5]},
    "HDBSCAN": {"min_cluster_size": [3, 5, 10], "min_samples": [3, 5]},
}


WEIGHTS = (0.15, 0.55, 0.30)
PROFILES = {
    "original": ((0.4, 0.4, 0.2), False),
    "weighted": (WEIGHTS, False),
    "shared": (WEIGHTS, True),
}


def incidence(addresses, events, keys):
    # Each column is one source, proposal, or (proposal, historical choice).
    events = events.loc[events.address.isin(addresses)].drop_duplicates(["address", *keys])
    rows = addresses.get_indexer(events.address)
    cols = events.groupby(keys, sort=False).ngroup().to_numpy(dtype=int)
    return csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(addresses), len(set(cols))))


def disagreement(matches, total):
    # Missing evidence never counts as agreement, even if both sets are empty.
    return 1.0 - np.divide(matches, total, out=np.zeros_like(total, dtype=float), where=total > 0)


def distances(x, scale, links, votes, weights=WEIGHTS):
    if x.empty:
        return np.empty((0, 0))
    sources = incidence(x.index, links.dropna(subset=["source"]), ["source"])
    shared = (sources @ sources.T).toarray()
    counts = np.asarray(sources.sum(axis=1))
    funding = disagreement(shared, counts + counts.T - shared)

    votes = votes.dropna(subset=["proposal_id", "choice"])
    seen = incidence(x.index, votes, ["proposal_id"])
    choices = incidence(x.index, votes, ["proposal_id", "choice"])
    common = (seen @ seen.T).toarray()
    same = (choices @ choices.T).toarray()
    voting = disagreement(same, common)

    behavior = np.minimum(squareform(pdist(x)) / scale, 1)
    wb, wf, wv = weights
    d = wb * behavior + wf * funding + wv * voting
    np.fill_diagonal(d, 0)
    return d


def shared_links(links):
    # Only sources seen at two or more addresses in the same historical window.
    return links.loc[links.groupby("source").address.transform("nunique") >= 2]


def cluster(method, params, d):
    if len(d) < max(params["min_samples"], params.get("min_cluster_size", 0)):
        return np.full(len(d), -1)
    if method == "DBSCAN":
        model = DBSCAN(metric="precomputed", **params)
    else:
        model = HDBSCAN(metric="precomputed", cluster_selection_method="eom", copy=True, **params)
    return model.fit_predict(d)


def pairs(counts):
    return int((counts * (counts - 1) // 2).sum())


def group_metrics(labels, predicted):
    # Count true pairs across the entire validation split, even for missed addresses.
    groups = predicted[predicted >= 0]
    truth = labels["group"]
    true_pairs = pairs(truth.value_counts())
    pred_pairs = pairs(groups.value_counts())
    correct = pairs(groups.groupby([groups, truth.reindex(groups.index)]).size())
    marked = labels.index.isin(groups.index)
    return dict(clusters=int(groups.nunique()), marked=len(groups),
                **metrics(labels.label.to_numpy(), marked),
                true_pairs=true_pairs, pred_pairs=pred_pairs, correct_pairs=correct,
                pair_f1=2 * correct / max(true_pairs + pred_pairs, 1))


def group_rank(row):
    return row["pair_f1"], row["f1"], row["precision"]


def history(addresses):
    # LR1 funding_links contains only known non-service sources before the cutoff.
    links = subset(DATA / "funding_links.csv", "address", addresses)
    votes = subset(DATA / "votes.csv", "address", addresses,
                   ["address", "proposal_id", "choice"])
    return links, votes


def search_groups(train, candidates, labels, links, votes):
    scale = float(np.percentile(pdist(train), 95)) or 1.0
    rows = []
    for profile, (weights, shared_only) in PROFILES.items():
        graph = shared_links(links) if shared_only else links
        d = distances(candidates, scale, graph, votes, weights)
        for name, grid in GRIDS.items():
            for params in ParameterGrid(grid):
                predicted = pd.Series(cluster(name, params, d), index=candidates.index)
                rows.append(dict(profile=profile, method=name, params=params,
                                 **group_metrics(labels, predicted)))
    return rows, max(rows, key=group_rank), scale


def group_thresholds(val, scores, thresholds, labels, chosen, scale, links, votes):
    """Keep the selected clustering settings fixed and refit for each candidate set."""
    weights, shared_only = PROFILES[chosen["profile"]]
    graph = shared_links(links) if shared_only else links
    pool = scores >= min(thresholds)
    x = val.loc[pool]
    d = distances(x, scale, graph, votes, weights)
    rows = []
    for threshold in sorted(thresholds):
        keep = scores[pool] >= threshold
        groups = cluster(chosen["method"], chosen["params"], d[np.ix_(keep, keep)])
        predicted = pd.Series(groups, index=x.index[keep])
        rows.append(dict(threshold=threshold, candidates=len(predicted),
                         **group_metrics(labels, predicted)))
    return pd.DataFrame(rows)
