"""Score independently labeled JSONL traces. Missing judgments stay undefined."""
import argparse
import json
import math
import statistics


def score(rows, k):
    if not rows or k < 1:
        raise ValueError("Require queries and positive K")
    recalls, latency = [], []
    total = supported = claims = grounded = 0
    costs = []
    for row in rows:
        relevant = set(row["relevant"])
        if relevant:
            recalls.append(len(relevant.intersection(row["retrieved"][:k])) / len(relevant))
        citations, facts = row["citation_supported"], row["claim_supported"]
        if any(type(value) is not bool for value in citations + facts):
            raise ValueError("Expected boolean judgments")
        total += len(citations)
        supported += sum(citations)
        claims += len(facts)
        grounded += sum(facts)
        latency.append(row["latency_ms"])
        if row.get("cost_usd") is not None:
            costs.append(row["cost_usd"])
    if any(not math.isfinite(v) or v < 0 for v in latency + costs):
        raise ValueError("Expected nonnegative finite measurements")
    return {f"recall@{k}": statistics.mean(recalls) if recalls else None,
            "queries": len(rows), "judged_queries": len(recalls),
            "citation_precision": supported / total if total else None,
            "faithfulness": grounded / claims if claims else None,
            "p50_ms": statistics.median(latency),
            "p95_ms": sorted(latency)[math.ceil(.95 * len(rows)) - 1],
            "total_usd": sum(costs) if len(costs) == len(rows) else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("traces", type=argparse.FileType())
    parser.add_argument("-k", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(score([json.loads(line) for line in args.traces], args.k)))
