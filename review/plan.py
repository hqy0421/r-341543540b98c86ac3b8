"""Compile one entry/profile pair into the exact local preview inventory."""
from dataclasses import dataclass
from functools import cached_property

from catalog.fields import InputError, fingerprint
from catalog.graph import expand_entry, root_coverage
from policy.decisions import evaluate_uses, explain_omission, rule_usage
from policy.headers import policy_matrix


@dataclass(frozen=True)
class Plan:
    bundle: object
    entry: object
    profile: object
    requirements: dict
    decisions: dict
    members: tuple
    roots: list
    stamp: str

    @cached_property
    def required_proof(self):
        return tuple(
            name for name in self.members
            if self.decisions[name].action == "witness"
            or (self.requirements[name].level == "required"
                and self.requirements[name].stage == "opening")
        )

    @cached_property
    def blockers(self):
        return tuple(row["root"] for row in self.roots
                     if row["level"] == "required" and not row["complete"])

    @cached_property
    def kinds(self):
        return tuple(sorted({self.bundle.assets[name].kind for name in self.members}))

    def asset(self, asset_id):
        if asset_id not in self.members:
            raise InputError("asset", "resource is outside this preview")
        return self.bundle.assets[asset_id]

    def resource_table(self):
        result = []
        for name, req in self.requirements.items():
            asset = self.bundle.assets[name]
            decision = self.decisions[name]
            result.append({
                **asset.descriptor(),
                "use": req.descriptor(),
                "policy": decision.descriptor(),
                "served": name in self.members,
                "needsProof": name in self.required_proof,
                "causes": explain_omission(name, self.decisions),
            })
        return result

    def identity(self):
        return {
            "plan": self.stamp,
            "build": self.bundle.stamp,
            "entry": self.entry.id,
            "profile": self.profile.id,
            "policy": self.profile.stamp,
        }

    def summary(self):
        return {
            **self.identity(),
            "entryTitle": self.entry.title,
            "profileTitle": self.profile.title,
            "members": list(self.members),
            "kinds": list(self.kinds),
            "proof": list(self.required_proof),
            "blockers": list(self.blockers),
            "omittedRoots": [r["root"] for r in self.roots if not r["complete"]],
        }

    def audit(self):
        return {
            **self.summary(),
            "resources": self.resource_table(),
            "roots": self.roots,
            "rules": rule_usage(self.profile, self.decisions),
            "readerDirectives": policy_matrix(self.kinds),
            "previewDirectives": policy_matrix(self.kinds, observer=True),
        }


def compile_plan(bundle, entry, profile):
    requirements = expand_entry(bundle, entry)
    decisions = evaluate_uses(bundle, requirements, profile)
    available = {d.asset for d in decisions.values() if d.available}
    roots = root_coverage(entry, requirements, available)
    live = {name for root in roots if root["complete"] for name in root["members"]}
    members = tuple(name for name in requirements if name in live)
    identity = {
        "format": 1,
        "build": bundle.stamp,
        "entry": entry.id,
        "policy": profile.stamp,
        "members": members,
    }
    return Plan(bundle, entry, profile, requirements, decisions,
                members, roots, fingerprint(identity))


class PlanBook:
    def __init__(self, bundle, profiles):
        self.bundle = bundle
        self.profiles = profiles
        self._plans = {}

    def get(self, entry_id, profile_id):
        entry = self.bundle.entry(entry_id)
        if profile_id not in self.profiles:
            raise InputError("profile", f"unknown policy profile {profile_id}")
        pair = (entry_id, profile_id)
        if pair not in self._plans:
            self._plans[pair] = compile_plan(self.bundle, entry, self.profiles[profile_id])
        return self._plans[pair]

    def all(self):
        for entry_id in self.bundle.entries:
            for profile_id in self.profiles:
                yield self.get(entry_id, profile_id)

    def compare(self, entry_id, left_id, right_id):
        left = self.get(entry_id, left_id)
        right = self.get(entry_id, right_id)
        result = []
        for name in left.requirements:
            before = left.decisions[name]
            after = right.decisions[name]
            old = (name in left.members, name in left.required_proof)
            new = (name in right.members, name in right.required_proof)
            if old == new and before.rule == after.rule and before.action == after.action:
                continue
            result.append({
                "id": name,
                "title": self.bundle.assets[name].title,
                "before": before.descriptor(),
                "after": after.descriptor(),
                "wasServed": old[0],
                "nowServed": new[0],
                "wasWitnessed": old[1],
                "needsWitness": new[1],
            })
        return {
            "left": left.summary(),
            "right": right.summary(),
            "changes": result,
        }
