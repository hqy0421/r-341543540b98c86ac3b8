"""Read filed evidence as a per-resource transcript for the shift reviewer."""
from collections import defaultdict


def group_samples(receipt):
    groups = defaultdict(list)
    for sample in receipt["samples"]:
        groups[sample["asset"]].append(sample)
    for samples in groups.values():
        samples.sort(key=lambda row: (row["start"], row["end"]))
    return groups


def resource_trace(plan, receipt):
    groups = group_samples(receipt)
    lines = []
    for name in plan.members:
        asset = plan.asset(name)
        samples = groups.get(name, [])
        first = samples[0]["start"] if samples else None
        last = max((s["end"] for s in samples), default=None)
        served = receipt["deliveries"].get(name, 0)
        if samples:
            status = "observed"
        elif served:
            status = "response-only"
        elif name in plan.required_proof:
            status = "missing"
        else:
            status = "unobserved"
        lines.append({
            "asset": name,
            "title": asset.title,
            "file": asset.file,
            "stage": plan.requirements[name].stage,
            "needsProof": name in plan.required_proof,
            "status": status,
            "served": served,
            "samples": len(samples),
            "first": first,
            "last": last,
            "bytes": sum(row["decoded"] for row in samples),
        })
    return lines


def delivery_balance(receipt):
    observed = group_samples(receipt)
    names = sorted(set(observed) | set(receipt["deliveries"]))
    balance = []
    for name in names:
        served = receipt["deliveries"].get(name, 0)
        measured = len(observed[name])
        balance.append({
            "asset": name,
            "responses": served,
            "timings": measured,
            "unmeasured": served - measured,
        })
    return balance


def chronological(receipt):
    cursor = 0
    timeline = []
    for sample in sorted(receipt["samples"], key=lambda s: (s["start"], s["end"])):
        gap = max(0, sample["start"] - cursor)
        overlap = max(0, min(cursor, sample["end"]) - sample["start"])
        timeline.append({
            "asset": sample["asset"],
            "initiator": sample["initiator"],
            "start": sample["start"],
            "end": sample["end"],
            "duration": sample["duration"],
            "quietBefore": round(gap, 3),
            "overlap": round(overlap, 3),
            "decoded": sample["decoded"],
        })
        cursor = max(cursor, sample["end"])
    return timeline


def describe_receipt(receipt, plan):
    result = {
        "id": receipt["id"],
        "entry": receipt["entry"],
        "profile": receipt["profile"],
        "plan": receipt["plan"],
        "browser": receipt["browser"],
        "opened": receipt["created"],
        "closed": receipt["closed"],
        "missingAtClose": receipt["missing"],
        "metrics": receipt["metrics"],
        "balance": delivery_balance(receipt),
        "timeline": chronological(receipt),
        "matchesCurrentPlan": receipt["plan"] == plan.stamp if plan else False,
    }
    if result["matchesCurrentPlan"]:
        result["resources"] = resource_trace(plan, receipt)
    else:
        result["resources"] = []
    return result
