"""Closed vocabulary for a museum's resource permissions."""
from dataclasses import dataclass
from pathlib import Path

from catalog.bundle import TYPES
from catalog.fields import (InputError, choice, fingerprint, index_by_id, key,
                            read_document, record, rows, string)

ACTIONS = ("allow", "witness", "omit")


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str
    group: str
    action: str
    reason: str

    def descriptor(self):
        return {"id": self.id, "kind": self.kind, "group": self.group,
                "action": self.action, "reason": self.reason}


@dataclass(frozen=True)
class Profile:
    id: str
    title: str
    default: str
    rules: tuple
    stamp: str

    def lookup(self, asset):
        for rule in self.rules:
            if rule.kind == asset.kind and rule.group == asset.group:
                return rule
        return None

    def descriptor(self):
        return {
            "id": self.id,
            "title": self.title,
            "default": self.default,
            "rules": [rule.descriptor() for rule in self.rules],
            "stamp": self.stamp,
        }


def parse_rule(row, field):
    record(row, field, ("id", "kind", "group", "action", "reason"))
    return Rule(
        key(row["id"], field + ".id"),
        choice(row["kind"], field + ".kind", TYPES),
        key(row["group"], field + ".group"),
        choice(row["action"], field + ".action", ACTIONS),
        string(row["reason"], field + ".reason"),
    )


def parse_profile(row, field):
    record(row, field, ("id", "title", "default", "rules"))
    rules = []
    selectors = set()
    names = set()
    for i, rule_row in enumerate(rows(row["rules"], field + ".rules")):
        rule = parse_rule(rule_row, f"{field}.rules[{i}]")
        selector = (rule.kind, rule.group)
        if selector in selectors:
            raise InputError(field, f"ambiguous declaration for {selector}")
        if rule.id in names:
            raise InputError(field, f"duplicate declaration {rule.id}")
        selectors.add(selector)
        names.add(rule.id)
        rules.append(rule)
    return Profile(
        key(row["id"], field + ".id"),
        string(row["title"], field + ".title"),
        choice(row["default"], field + ".default", ACTIONS),
        tuple(rules),
        fingerprint(row),
    )


def load_profiles(directory):
    doc = read_document(Path(directory) / "profiles.json")
    record(doc, "policy", ("profiles",))
    return index_by_id(
        (parse_profile(row, f"profiles[{i}]")
         for i, row in enumerate(rows(doc["profiles"], "profiles"))),
        "profiles",
    )
