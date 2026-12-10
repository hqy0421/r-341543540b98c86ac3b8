"""Choose a concrete recording assignment from an entry review round."""
from catalog.fields import InputError
from review.gate import evaluate_gate, recording_order


def assignment(plan, shelf, sessions):
    receipts = shelf.receipts(plan)
    gate = evaluate_gate(plan, receipts)
    order = recording_order(plan, gate)
    active = shelf.active(plan.entry.id)
    open_sessions = [s.id for s in sessions.sessions.values()
                     if s.plan.stamp == plan.stamp and s.state == "open"]
    return {
        **plan.identity(),
        "entryTitle": plan.entry.title,
        "profileTitle": plan.profile.title,
        "status": gate.status,
        "missing": list(gate.missing),
        "blockers": list(gate.blockers),
        "active": active,
        "isCurrent": bool(active and shelf.index(active)["plan"] == plan.stamp),
        "openSessions": open_sessions,
        "order": order,
    }


def worklist(book, shelf, sessions, profile):
    if profile not in book.profiles:
        raise InputError("profile", "unknown recording round")
    result = []
    counts = {"policy-hold": 0, "ready": 0, "awaiting-recording": 0}
    for entry in book.bundle.entries:
        plan = book.get(entry, profile)
        item = assignment(plan, shelf, sessions)
        counts[item["status"]] += 1
        result.append(item)
    return {"profile": profile, "counts": counts, "entries": result}


def next_recording(book, shelf, sessions, profile):
    queue = worklist(book, shelf, sessions, profile)
    for row in queue["entries"]:
        if row["status"] != "awaiting-recording":
            continue
        if row["openSessions"]:
            continue
        plan = book.get(row["entry"], profile)
        session = sessions.start(plan)
        return {
            "assigned": True,
            "entry": row["entry"],
            "session": session.describe(),
            "steps": row["order"]["steps"],
        }
    return {"assigned": False, "counts": queue["counts"],
            "reason": "No unclaimed recording in this round."}


def inventory_crosswalk(book):
    owners = {name: [] for name in book.bundle.assets}
    totals = {}
    unused_rules = {}
    for plan in book.all():
        key = (plan.entry.id, plan.profile.id)
        totals[key] = {"served": len(plan.members), "proof": len(plan.required_proof)}
        for name, requirement in plan.requirements.items():
            decision = plan.decisions[name]
            owners[name].append({
                "entry": plan.entry.id,
                "profile": plan.profile.id,
                "level": requirement.level,
                "stage": requirement.stage,
                "roots": list(requirement.roots),
                "action": decision.action,
                "rule": decision.rule,
                "served": name in plan.members,
            })
        matched = {d.rule for d in plan.decisions.values() if d.rule}
        for rule in plan.profile.rules:
            if rule.id not in matched:
                unused_rules.setdefault((plan.profile.id, rule.id), []).append(plan.entry.id)
    return {
        "assets": [{
            **asset.descriptor(),
            "uses": owners[name],
            "entryCount": len({row["entry"] for row in owners[name]}),
        } for name, asset in book.bundle.assets.items()],
        "unmatched": [{"profile": pair[0], "rule": pair[1], "entries": entries}
                      for pair, entries in unused_rules.items()],
        "totals": [{"entry": pair[0], "profile": pair[1], **counts}
                   for pair, counts in totals.items()],
    }
