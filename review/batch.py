"""Joint opening confirmation for every reader entry in one batch.

The ordinary publish action activates one ``(entry, profile)`` sealed packet.
Confirming the exhibition hall and the reading room one at a time lets the two
reader addresses briefly serve different batches when one entry is replaced
and the other is still not qualified.

This module implements the joint opening:

* the publisher confirms every reader entry in a single request;
* each entry is judged against its own selected plan/profile and the witness
  receipt the desk reviewed for that exact plan;
* a pinned plan stamp or adopted witness that changed before commit aborts the
  whole batch -- no reader slot, packet or movement is written;
* the confirmation key is idempotent: retrying the same confirmation returns
  the original batch result and never activates a second time;
* on success both slots switch in one SQLite transaction to the batch's sealed
  packets, and the batch manifest keeps the exact witness adopted per entry.
"""
import re

from catalog.fields import InputError, canonical, fingerprint, key, string
from evidence.sessions import timestamp
from release.inspection import inspect_packet
from release.packet import build_packet
from review.gate import evaluate_gate


CONFIRMATION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")

ENTRY_ALIASES = ("entry", "entryId", "entry_id")
PROFILE_ALIASES = ("profile", "profileId", "profile_id", "policy", "policyId")
PLAN_ALIASES = ("plan", "planStamp", "plan_stamp", "planId", "plan_id")
RECEIPT_ALIASES = ("receipt", "receiptId", "receipt_id", "witness",
                   "witnessId", "proof", "proofReceipt")
CONFIRMATION_ALIASES = ("confirmation", "confirmationId", "confirmation_id",
                        "confirmId", "requestId", "request_id", "key", "id")
ITEMS_ALIASES = ("items", "selections", "entries", "confirmations",
                 "choices", "batch")


def _first(row, aliases):
    for name in aliases:
        if name in row and row[name] is not None:
            return row[name]
    return None


def confirmation_key(value, field="confirmation"):
    if not isinstance(value, str):
        raise InputError(field, "confirmation key must be text")
    value = value.strip()
    if not CONFIRMATION_PATTERN.match(value):
        raise InputError(field, "expected a 1-80 character confirmation token")
    return value


def normalize_item(raw, index):
    if not isinstance(raw, dict):
        raise InputError("batch", f"items[{index}] must be an object")
    entry = _first(raw, ENTRY_ALIASES)
    profile = _first(raw, PROFILE_ALIASES)
    plan = _first(raw, PLAN_ALIASES)
    receipt = _first(raw, RECEIPT_ALIASES)
    if entry is None:
        raise InputError("batch", f"items[{index}] is missing entry")
    if profile is None:
        raise InputError("batch", f"items[{index}] is missing profile")
    entry_id = key(str(entry), f"items[{index}].entry")
    profile_id = key(str(profile), f"items[{index}].profile")
    if not isinstance(plan, str) or not plan.strip():
        raise InputError("batch", f"{entry_id} selection is missing plan")
    plan_stamp = string(plan.strip(), f"items[{index}].plan", 128)
    receipt_id = None
    if receipt is not None:
        if not isinstance(receipt, str) or not receipt.strip():
            raise InputError("batch", f"{entry_id} witness must be text or null")
        receipt_id = string(receipt.strip(), f"items[{index}].receipt", 96)
    return {
        "entry": entry_id,
        "profile": profile_id,
        "plan": plan_stamp,
        "receipt": receipt_id,
    }


def _raw_items(payload):
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        raise InputError("batch", "expected a confirmation object")
    confirmation = None
    for name in CONFIRMATION_ALIASES:
        value = payload.get(name)
        if isinstance(value, str) and value.strip():
            confirmation = value.strip()
            break
        if isinstance(value, dict) and name == "confirmation":
            # Allow {"confirmation": {"id": "...", "items": [...]}} envelopes.
            nested = value.get("id") or value.get("confirmation")
            if isinstance(nested, str) and nested.strip():
                confirmation = nested.strip()
            for nested_name in ITEMS_ALIASES:
                if nested_name in value:
                    return value[nested_name], confirmation
    for name in ITEMS_ALIASES:
        if name in payload:
            return payload[name], confirmation
    raise InputError("batch", "confirmation requires an items list")


def normalize_confirmation(payload):
    """Validate the wire request and return its canonical stored form."""
    raw_items, confirmation = _raw_items(payload)
    if isinstance(raw_items, dict):
        expanded = []
        for entry_id, selection in raw_items.items():
            if isinstance(selection, dict):
                item = dict(selection)
                item.setdefault("entry", entry_id)
                expanded.append(item)
            else:
                expanded.append({"entry": entry_id, "profile": selection})
        raw_items = expanded
    if not isinstance(raw_items, list) or not raw_items:
        raise InputError("batch", "confirmation requires at least one entry")
    if len(raw_items) > 16:
        raise InputError("batch", "a confirmation covers at most 16 entries")
    items = [normalize_item(raw, index) for index, raw in enumerate(raw_items)]
    seen = set()
    for item in items:
        if item["entry"] in seen:
            raise InputError("batch", f"duplicate entry {item['entry']} in confirmation")
        seen.add(item["entry"])
    items.sort(key=lambda item: item["entry"])
    if confirmation is None:
        # Deterministic key for callers that retry the exact same request
        # without minting a confirmation token.
        confirmation = "auto-" + fingerprint({"items": items})[:32]
    else:
        confirmation = confirmation_key(confirmation)
    return {"confirmation": confirmation, "items": items}


def _not_ready_error(item, gate):
    if gate.status == "policy-hold":
        detail = "required roots unavailable: " + ", ".join(gate.blockers)
    elif gate.missing:
        detail = "missing witness for: " + ", ".join(gate.missing)
    else:
        detail = f"gate is {gate.status}"
    return InputError(
        "batch",
        f"{item['entry']} ({item['profile']}) is not ready for joint opening: {detail}",
    )


def prepare_batch(book, shelf, request):
    """Check every selection against current state and seal both packets.

    All checks and packet construction happen before any database write, so a
    rejected confirmation leaves the shelf exactly as it was.
    """
    prepared = []
    packets = []
    for item in request["items"]:
        plan = book.get(item["entry"], item["profile"])
        if item["plan"] != plan.stamp:
            raise InputError(
                "batch",
                f"{item['entry']}: plan changed after the review "
                f"(pinned {item['plan'][:16]}, current {plan.stamp[:16]}); "
                "refresh the desk and confirm again",
            )
        gate = evaluate_gate(plan, shelf.receipts(plan))
        if not gate.ready:
            raise _not_ready_error(item, gate)
        adopted = gate.selected["id"] if gate.selected else None
        if item["receipt"] is not None and item["receipt"] != adopted:
            raise InputError(
                "batch",
                f"{item['entry']}: adopted witness changed before confirmation "
                f"(reviewed {item['receipt'][:16]}, now {str(adopted)[:16]}); "
                "refresh the desk and confirm again",
            )
        packet = build_packet(plan, gate)
        prepared.append({
            "entry": plan.entry.id,
            "entryTitle": plan.entry.title,
            "profile": plan.profile.id,
            "profileTitle": plan.profile.title,
            "plan": plan.stamp,
            "build": plan.bundle.stamp,
            "policy": plan.profile.stamp,
            "receipt": adopted,
            "receiptClosed": gate.selected["closed"] if gate.selected else None,
            "packet": packet.id,
        })
        packets.append(packet)
    return prepared, tuple(packets)


def batch_id_for(request, prepared):
    return "batch-" + fingerprint({
        "schema": 1,
        "confirmation": request["confirmation"],
        "items": [
            {key: row[key] for key in
             ("entry", "profile", "plan", "build", "policy", "receipt", "packet")}
            for row in prepared
        ],
    })[:32]


def confirm_batch(book, shelf, payload):
    """Run one joint opening confirmation, idempotently and atomically."""
    request = normalize_confirmation(payload)
    request_bytes = canonical(request)

    # A retry of an already committed confirmation returns its original result
    # without re-evaluating (state may legitimately have moved on afterwards).
    stored = shelf.lookup_confirmation(request["confirmation"])
    if stored is not None:
        stored_request, result = stored
        if stored_request != request_bytes:
            raise InputError(
                "confirmation",
                "confirmation token was already used with a different request",
            )
        replay = dict(result)
        replay["replayed"] = True
        return replay

    prepared, packets = prepare_batch(book, shelf, request)
    batch_id = batch_id_for(request, prepared)
    manifest = {
        "schema": 1,
        "id": batch_id,
        "confirmation": request["confirmation"],
        "created": timestamp(),
        "items": prepared,
    }
    return shelf.commit_batch(request, manifest, packets)


# Descriptive aliases for callers that prefer the operation vocabulary.
publish_batch = confirm_batch
confirm_opening = confirm_batch
open_both_entries = confirm_batch


def opening_preview(book, shelf, profile):
    """Current joint-readiness overview for one policy across every entry."""
    if profile not in book.profiles:
        raise InputError("profile", f"unknown opening profile {profile}")
    rows = []
    for entry_id in book.bundle.entries:
        plan = book.get(entry_id, profile)
        gate = evaluate_gate(plan, shelf.receipts(plan))
        selected = gate.selected
        active = shelf.active(entry_id)
        rows.append({
            **plan.identity(),
            "entryTitle": plan.entry.title,
            "profileTitle": plan.profile.title,
            "status": gate.status,
            "ready": gate.ready,
            "receipt": selected["id"] if selected else None,
            "receiptClosed": selected["closed"] if selected else None,
            "missing": list(gate.missing),
            "blockers": list(gate.blockers),
            "activePacket": active,
            "activeCurrent": bool(active and shelf.index(active)["plan"] == plan.stamp),
        })
    return {
        "profile": profile,
        "profileTitle": book.profiles[profile].title,
        "ready": all(row["ready"] for row in rows),
        "entries": rows,
    }


def describe_batch(book, shelf, batch_id):
    """Batch manifest enriched with each sealed packet and adopted witness."""
    report = shelf.get_batch(batch_id)
    items = []
    for row in report["items"]:
        item = dict(row)
        try:
            item["packetDetail"] = inspect_packet(shelf, row["packet"])
        except InputError as error:
            item["packetDetail"] = {"id": row["packet"], "damaged": error.detail}
        if row.get("receipt"):
            try:
                receipt = shelf.receipt(row["receipt"])
                item["witness"] = {
                    "id": receipt["id"],
                    "closed": receipt["closed"],
                    "browser": receipt["browser"],
                    "complete": receipt["complete"],
                    "observed": receipt["observed"],
                }
            except InputError:
                item["witness"] = None
        else:
            item["witness"] = None
        items.append(item)
    report["items"] = items
    return report
