"""Decide a resource's use, including dependency-caused omissions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    asset: str
    action: str
    rule: str | None
    reason: str
    available: bool
    blocked_by: tuple

    def descriptor(self):
        return {
            "asset": self.asset,
            "action": self.action,
            "rule": self.rule,
            "reason": self.reason,
            "available": self.available,
            "blockedBy": list(self.blocked_by),
        }


def decide_asset(asset, profile, earlier):
    rule = profile.lookup(asset)
    action = rule.action if rule else profile.default
    source = rule.id if rule else None
    if asset.placeholder:
        return Decision(asset.id, "omit", source, "Fileless reservation",
                        False, ())
    if action == "omit":
        return Decision(asset.id, action, source,
                        rule.reason if rule else "Profile default",
                        False, ())
    missing = tuple(child for child in asset.depends if not earlier[child].available)
    if missing:
        return Decision(asset.id, action, source,
                        "A declared dependency is unavailable", False, missing)
    return Decision(asset.id, action, source,
                    rule.reason if rule else "Profile default", True, ())


def evaluate_uses(bundle, requirements, profile):
    decisions = {}
    for asset_id in requirements:
        asset = bundle.assets[asset_id]
        decisions[asset_id] = decide_asset(asset, profile, decisions)
    return decisions


def explain_omission(asset_id, decisions):
    pending = [asset_id]
    visited = set()
    causes = []
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        decision = decisions[current]
        if decision.available:
            continue
        if decision.blocked_by:
            pending.extend(reversed(decision.blocked_by))
        else:
            causes.append({"asset": current, "rule": decision.rule,
                           "reason": decision.reason})
    return causes


def rule_usage(profile, decisions):
    result = []
    for rule in profile.rules:
        matching = [d for d in decisions.values() if d.rule == rule.id]
        result.append({
            **rule.descriptor(),
            "matched": [d.asset for d in matching],
            "available": sum(d.available for d in matching),
            "omitted": sum(not d.available for d in matching),
        })
    return result
