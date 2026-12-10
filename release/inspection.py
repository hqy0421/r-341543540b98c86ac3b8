"""Inspect a sealed delivery without reopening its catalog source files."""
from catalog.fields import InputError


def indexed_resources(inventory):
    parts = {p["path"]: p for p in inventory["parts"]}
    result = {}
    for member in inventory["resources"]:
        path = "assets/" + member["file"]
        if path not in parts:
            raise InputError("packet", f"missing resource descriptor {path}")
        part = parts[path]
        result[member["id"]] = {
            **member,
            "sha256": part["sha256"],
            "size": part["size"],
            "mime": part["mime"],
        }
    return result


def inspect_packet(shelf, identifier):
    index = shelf.index(identifier)
    shelf.check_parts(index)
    members = indexed_resources(index)
    by_kind = {}
    for row in members.values():
        bucket = by_kind.setdefault(row["kind"], {"files": 0, "bytes": 0, "opening": 0})
        bucket["files"] += 1
        bucket["bytes"] += row["size"]
        if row["stage"] == "opening":
            bucket["opening"] += 1
    html = next(row for row in index["parts"] if row["path"] == "index.html")
    return {
        "id": identifier,
        "entry": index["entry"],
        "profile": index["profile"],
        "plan": index["plan"],
        "build": index["build"],
        "version": index["version"],
        "title": index["title"],
        "receipt": index["receipt"],
        "active": shelf.active(index["entry"]) == identifier,
        "headers": html["headers"],
        "byKind": by_kind,
        "members": list(members.values()),
    }


def compare_packet(shelf, identifier, plan):
    index = shelf.index(identifier)
    if index["entry"] != plan.entry.id:
        raise InputError("comparison", "choose a packet for the same entry")
    before = indexed_resources(index)
    after = {name: plan.asset(name) for name in plan.members}
    changes = []
    for name in sorted(before.keys() | after.keys()):
        if name not in before:
            changes.append({"asset": name, "status": "added", "fields": ["membership"]})
            continue
        if name not in after:
            changes.append({"asset": name, "status": "removed", "fields": ["membership"]})
            continue
        asset = after[name]
        current = asset.descriptor()
        use = plan.requirements[name]
        current.update({"level": use.level, "stage": use.stage})
        fields = [key for key in ("file", "kind", "level", "stage", "sha256")
                  if current[key] != before[name][key]]
        if fields:
            changes.append({"asset": name, "status": "changed", "fields": fields})
    return {
        "packet": identifier,
        **plan.identity(),
        "samePlan": plan.stamp == index["plan"],
        "changes": changes,
        "previousProof": index["receipt"],
        "requiredNow": list(plan.required_proof),
    }


def shelf_report(book, shelf):
    """Account for every reader slot during a handover to another operator."""
    rows = []
    entries = dict.fromkeys([*book.bundle.entries, *shelf.active_entries()])
    for entry in entries:
        identifier = shelf.active(entry)
        catalog_entry = book.bundle.entries.get(entry)
        summary = {
            "entry": entry,
            "title": catalog_entry.title if catalog_entry else entry,
            "packet": identifier,
            "packetVersion": None,
            "profile": None,
            "status": "unpublished",
            "changes": [],
            "requiredProof": [],
            "reason": "No reader packet has been activated",
        }
        if identifier is not None:
            inspect_slot(summary, book, shelf)
        rows.append(summary)
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {"entries": rows, "counts": counts, "storage": shelf.usage()}


def inspect_slot(row, book, shelf):
    try:
        index = shelf.index(row["packet"])
        shelf.check_parts(index)
    except InputError as error:
        row.update(status="damaged", reason=error.detail)
        return
    row["packetVersion"] = index["version"]
    row["profile"] = index["profile"]
    if row["entry"] not in book.bundle.entries:
        row.update(status="retired-entry", reason="Entry absent from current catalog")
        return
    if index["profile"] not in book.profiles:
        row.update(status="retired-policy", reason="Policy absent from current declarations")
        return
    plan = book.get(row["entry"], index["profile"])
    row["requiredProof"] = list(plan.required_proof)
    comparison = compare_packet(shelf, row["packet"], plan)
    row["changes"] = comparison["changes"]
    if comparison["samePlan"]:
        row.update(status="aligned", reason="Packet matches current catalog and policy")
    elif plan.blockers:
        row.update(status="historical-hold",
                   reason="Current declarations would hold required roots")
    elif comparison["changes"]:
        row.update(status="historical",
                   reason="Reader resources differ from current review")
    else:
        row.update(status="historical",
                   reason="Catalog or policy identity has changed")
