"""Load one self-contained build manifest and pin its resource bytes."""
from dataclasses import dataclass
from pathlib import Path

from catalog.fields import (InputError, choice, digest, filename, fingerprint,
                            index_by_id, key, keys, read_document, record, rows, string)

TYPES = {
    "script": ("js", "text/javascript; charset=utf-8"),
    "style": ("css", "text/css; charset=utf-8"),
    "image": ("png", "image/png"),
    "data": ("json", "application/json; charset=utf-8"),
}
STAGES = ("opening", "detail")
LEVELS = ("required", "optional")


@dataclass(frozen=True)
class Asset:
    id: str
    title: str
    kind: str
    group: str
    file: str | None
    depends: tuple
    content: bytes | None

    @property
    def placeholder(self):
        return self.file is None

    @property
    def mime(self):
        return TYPES[self.kind][1]

    def descriptor(self):
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "group": self.group,
            "file": self.file,
            "depends": list(self.depends),
            "sha256": None if self.placeholder else digest(self.content),
            "size": 0 if self.placeholder else len(self.content),
        }


@dataclass(frozen=True)
class Use:
    asset: str
    level: str
    stage: str

    def descriptor(self):
        return {"asset": self.asset, "level": self.level, "stage": self.stage}


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    uses: tuple

    def descriptor(self):
        return {"id": self.id, "title": self.title,
                "uses": [use.descriptor() for use in self.uses]}


@dataclass(frozen=True)
class Bundle:
    name: str
    version: str
    assets: dict
    entries: dict
    stamp: str

    def entry(self, entry_id):
        if entry_id not in self.entries:
            raise InputError("entry", f"unknown entry {entry_id}")
        return self.entries[entry_id]

    def inventory(self):
        return {
            "name": self.name,
            "version": self.version,
            "stamp": self.stamp,
            "assets": [asset.descriptor() for asset in self.assets.values()],
            "entries": [entry.descriptor() for entry in self.entries.values()],
        }


def load_asset(item, root, field):
    record(item, field, ("id", "title", "kind", "group", "file", "depends"))
    kind = choice(item["kind"], field + ".kind", TYPES)
    name = item["file"]
    content = None
    if name is not None:
        name = filename(name, field + ".file")
        if name.split(".")[-1] != TYPES[kind][0]:
            raise InputError(field, f"incompatible extension for {kind}")
        path = (root / name).resolve()
        if path.parent != root or not path.is_file():
            raise InputError(field, f"missing local asset {name}")
        if path.stat().st_size > 2_000_000:
            raise InputError(field, "asset exceeds local catalog limit")
        content = path.read_bytes()
        if not content:
            raise InputError(field, "empty asset")
    depends = keys(item["depends"], field + ".depends")
    if name is None and depends:
        raise InputError(field, "reserved markers cannot load dependencies")
    return Asset(key(item["id"], field), string(item["title"], field), kind,
                 key(item["group"], field), name, depends, content)


def load_entry(item, field):
    record(item, field, ("id", "title", "uses"))
    uses = []
    seen = set()
    for index, row in enumerate(rows(item["uses"], field + ".uses")):
        where = f"{field}.uses[{index}]"
        record(row, where, ("asset", "level", "stage"))
        use = Use(key(row["asset"], where), choice(row["level"], where, LEVELS),
                  choice(row["stage"], where, STAGES))
        if use.asset in seen:
            raise InputError(where, "duplicate root use")
        seen.add(use.asset)
        uses.append(use)
    if not uses:
        raise InputError(field, "entry has no declared uses")
    return Entry(key(item["id"], field), string(item["title"], field), tuple(uses))


def load_bundle(directory):
    directory = Path(directory).resolve()
    manifest = read_document(directory / "build.json")
    record(manifest, "build", ("name", "version", "assets", "entries"))
    root = (directory / "assets").resolve()
    if root.parent != directory:
        raise InputError("assets", "asset folder must be inside the build")
    assets = index_by_id(
        (load_asset(row, root, f"assets[{i}]")
         for i, row in enumerate(rows(manifest["assets"], "assets"))), "assets")
    entries = index_by_id(
        (load_entry(row, f"entries[{i}]")
         for i, row in enumerate(rows(manifest["entries"], "entries"))), "entries")
    names = [asset.file for asset in assets.values() if not asset.placeholder]
    if len(set(names)) != len(names):
        raise InputError("assets", "two assets name the same file")
    for asset in assets.values():
        for dependency in asset.depends:
            if dependency not in assets:
                raise InputError(asset.id, f"unknown dependency {dependency}")
    for entry in entries.values():
        for use in entry.uses:
            if use.asset not in assets:
                raise InputError(entry.id, f"unknown resource {use.asset}")
    from catalog.graph import dependency_order
    dependency_order(assets)
    name = string(manifest["name"], "name")
    version = string(manifest["version"], "version", 64)
    stamp = fingerprint({"manifest": manifest, "files": {
        asset.id: asset.descriptor()["sha256"] for asset in assets.values()}})
    return Bundle(name, version, assets, entries, stamp)
