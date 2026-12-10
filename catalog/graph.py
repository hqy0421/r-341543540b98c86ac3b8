"""Propagate entry uses along declared browser resource dependencies."""
from dataclasses import dataclass

from catalog.fields import InputError


@dataclass(frozen=True)
class Requirement:
    asset: str
    roots: tuple
    parents: tuple
    required_by: tuple
    opening_by: tuple

    @property
    def level(self):
        return "required" if self.required_by else "optional"

    @property
    def stage(self):
        return "opening" if self.opening_by else "detail"

    def descriptor(self):
        return {
            "asset": self.asset,
            "roots": list(self.roots),
            "parents": list(self.parents),
            "requiredBy": list(self.required_by),
            "openingBy": list(self.opening_by),
            "level": self.level,
            "stage": self.stage,
        }


def dependency_order(assets):
    complete = set()
    stack = []
    order = []

    def visit(node):
        if node in complete:
            return
        if node in stack:
            chain = " / ".join(stack[stack.index(node):] + [node])
            raise InputError("depends", f"circular resource declaration {chain}")
        stack.append(node)
        for child in assets[node].depends:
            visit(child)
        stack.pop()
        complete.add(node)
        order.append(node)

    for asset_id in assets:
        visit(asset_id)
    return tuple(order)


def expand_entry(bundle, entry):
    claims = {}
    for use in entry.uses:
        pending = [(use.asset, None)]
        expanded = set()
        while pending:
            asset_id, parent = pending.pop()
            claim = claims.setdefault(asset_id, {
                "roots": set(), "parents": set(), "required": set(), "opening": set(),
            })
            claim["roots"].add(use.asset)
            if parent is not None:
                claim["parents"].add(parent)
            if use.level == "required":
                claim["required"].add(use.asset)
            if use.stage == "opening":
                claim["opening"].add(use.asset)
            if asset_id in expanded:
                continue
            expanded.add(asset_id)
            for child in bundle.assets[asset_id].depends:
                pending.append((child, asset_id))
    result = {}
    for asset_id in dependency_order(bundle.assets):
        if asset_id in claims:
            claim = claims[asset_id]
            result[asset_id] = Requirement(
                asset_id, tuple(sorted(claim["roots"])),
                tuple(sorted(claim["parents"])), tuple(sorted(claim["required"])),
                tuple(sorted(claim["opening"])),
            )
    return result


def root_coverage(entry, requirements, available):
    roots = []
    for use in entry.uses:
        members = [row.asset for row in requirements.values() if use.asset in row.roots]
        missing = [member for member in members if member not in available]
        roots.append({
            "root": use.asset,
            "level": use.level,
            "stage": use.stage,
            "members": members,
            "missing": missing,
            "complete": not missing,
        })
    return roots
