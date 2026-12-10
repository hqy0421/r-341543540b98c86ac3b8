"""Make a publication decision from the plan and ONE complete recording."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Gate:
    status: str
    selected: dict | None
    missing: tuple
    blockers: tuple
    considered: int

    @property
    def ready(self):
        return self.status == "ready"

    def descriptor(self):
        return {
            "status": self.status,
            "ready": self.ready,
            "receipt": self.selected["id"] if self.selected else None,
            "missing": list(self.missing),
            "blockers": list(self.blockers),
            "considered": self.considered,
        }


def belongs(plan, receipt):
    identity = plan.identity()
    return all(receipt.get(key) == value for key, value in identity.items())


def evaluate_gate(plan, receipts):
    matching = [r for r in receipts if belongs(plan, r)]
    matching.sort(key=lambda r: (r["closed"], r["id"]), reverse=True)
    if plan.blockers:
        return Gate("policy-hold", None, (), plan.blockers, len(matching))
    if not plan.required_proof:
        return Gate("ready", None, (), (), len(matching))
    best = None
    best_missing = plan.required_proof
    for receipt in matching:
        seen = set(receipt["observed"])
        missing = tuple(name for name in plan.required_proof if name not in seen)
        if not missing:
            return Gate("ready", receipt, (), (), len(matching))
        if best is None or len(missing) < len(best_missing):
            best = receipt
            best_missing = missing
    return Gate("awaiting-recording", best, best_missing, (), len(matching))


def recording_order(plan, gate):
    if gate.status == "policy-hold":
        return {
            "action": "revise-declaration",
            "roots": list(gate.blockers),
            "steps": [],
            "reason": "A required root has no complete permitted dependency set.",
        }
    if gate.ready:
        return {
            "action": "publish",
            "roots": [],
            "steps": [],
            "reason": "Publication has all required resource evidence.",
        }
    steps = []
    for stage, label in (("opening", "Open the exhibit"), ("detail", "Open the detail card")):
        members = [name for name in plan.required_proof
                   if plan.requirements[name].stage == stage]
        if members:
            steps.append({"stage": stage, "label": label, "members": members})
    return {
        "action": "record",
        "roots": [row["root"] for row in plan.roots if row["complete"]],
        "steps": steps,
        "reason": "Capture all required resources in one visit.",
    }


def review_sheet(plan, receipts):
    gate = evaluate_gate(plan, receipts)
    result = plan.audit()
    result.update({
        "gate": gate.descriptor(),
        "order": recording_order(plan, gate),
        "recordings": [
            {"id": row["id"], "closed": row["closed"], "browser": row["browser"],
             "missing": row["missing"], "complete": row["complete"],
             "metrics": row["metrics"]}
            for row in reversed(receipts) if belongs(plan, row)
        ],
    })
    return result
