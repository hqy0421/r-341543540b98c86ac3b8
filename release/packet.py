"""Build an immutable reader packet, or an offline static review archive."""
import io
import json
import zipfile
from dataclasses import dataclass

from catalog.fields import InputError, canonical, digest, fingerprint
from policy.headers import resource_headers
from web.documents import document_packet


@dataclass(frozen=True)
class Part:
    path: str
    body: bytes
    mime: str
    headers: dict

    def index(self):
        return {
            "path": self.path,
            "sha256": digest(self.body),
            "size": len(self.body),
            "mime": self.mime,
            "headers": self.headers,
        }


@dataclass(frozen=True)
class Packet:
    id: str
    index: dict
    parts: tuple


def build_packet(plan, gate):
    if not gate.ready:
        raise InputError("publication", f"gate is {gate.status}")
    doc = document_packet(plan)
    parts = [Part("index.html", doc["body"], "text/html; charset=utf-8", doc["headers"])]
    for name in plan.members:
        asset = plan.asset(name)
        if asset.placeholder:
            raise InputError("publication", "expected a material resource")
        parts.append(Part("assets/" + asset.file, asset.content, asset.mime,
                          resource_headers(asset.mime, digest(asset.content))))
    index = {
        "schema": 1,
        **plan.identity(),
        "title": plan.entry.title,
        "version": plan.bundle.version,
        "resources": doc["resources"],
        "receipt": gate.selected["id"] if gate.selected else None,
        "parts": [part.index() for part in parts],
    }
    return Packet(fingerprint(index), index, tuple(parts))


def zip_entry(archive, name, content):
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, content)


def build_review_archive(book):
    stream = io.BytesIO()
    summary = []
    with zipfile.ZipFile(stream, "w") as archive:
        for plan in book.all():
            prefix = f"{plan.entry.id}/{plan.profile.id}/"
            doc = document_packet(plan)
            zip_entry(archive, prefix + "index.html", doc["body"])
            zip_entry(archive, prefix + "headers.json", canonical(doc["headers"]))
            zip_entry(archive, prefix + "review.json", canonical(plan.audit()))
            for name in plan.members:
                asset = plan.asset(name)
                zip_entry(archive, prefix + "assets/" + asset.file, asset.content)
            summary.append({
                "directory": prefix,
                **plan.summary(),
            })
        zip_entry(archive, "catalog.json", canonical({
            "format": "static-review-1",
            "build": book.bundle.stamp,
            "previews": summary,
        }))
    data = stream.getvalue()
    return data, {"sha256": digest(data), "bytes": len(data), "plans": len(summary)}


def verify_archive(data):
    with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
        if archive.testzip():
            raise InputError("archive", "CRC mismatch")
        summary = json.loads(archive.read("catalog.json"))
        expected = {"catalog.json"}
        members = 0
        for row in summary["previews"]:
            prefix = row["directory"]
            audit = json.loads(archive.read(prefix + "review.json"))
            if audit["plan"] != row["plan"]:
                raise InputError("archive", "catalog and review disagree")
            expected.update(prefix + name for name in ("index.html", "headers.json", "review.json"))
            for asset in audit["resources"]:
                if not asset["served"]:
                    continue
                name = prefix + "assets/" + asset["file"]
                expected.add(name)
                if digest(archive.read(name)) != asset["sha256"]:
                    raise InputError("archive", "resource checksum mismatch")
                members += 1
        if sorted(expected) != sorted(archive.namelist()):
            raise InputError("archive", "unexpected or duplicated member")
        return {"build": summary["build"], "plans": len(summary["previews"]),
                "resourceCopies": members, "files": len(expected)}
