"""Deliver and verify a portable copy of an already sealed reader packet."""
import io
import json
import zipfile
from pathlib import PurePosixPath

from catalog.fields import InputError, canonical, digest, fingerprint
from release.packet import zip_entry

PACKET_INDEX = "packet.json"
RESPONSE_INDEX = "responses.json"


def export_delivery(shelf, identifier):
    index = shelf.index(identifier)
    expected = index["parts"]
    output = io.BytesIO()
    responses = {}
    with zipfile.ZipFile(output, "w") as archive:
        for descriptor in expected:
            path = descriptor["path"]
            part = shelf.read_part(identifier, path)
            responses[path] = {
                "Content-Type": part.mime,
                **part.headers,
            }
            zip_entry(archive, "web/" + path, part.body)
        zip_entry(archive, PACKET_INDEX, canonical(index))
        zip_entry(archive, RESPONSE_INDEX, canonical(responses))
    data = output.getvalue()
    verify_delivery(data, identifier)
    return data


def require_document(archive, name):
    try:
        value = json.loads(archive.read(name).decode("utf-8"))
    except (KeyError, ValueError, UnicodeError) as error:
        raise InputError("delivery", f"invalid {name}") from error
    if not isinstance(value, dict):
        raise InputError("delivery", f"{name} must be an object")
    return value


def check_path(name):
    if not isinstance(name, str):
        raise InputError("delivery", "part name must be text")
    path = PurePosixPath(name)
    if (path.is_absolute() or str(path) != name or ".." in path.parts
            or len(path.parts) not in (1, 2)):
        raise InputError("delivery", "invalid sealed path")
    if name != "index.html" and (len(path.parts) != 2 or path.parts[0] != "assets"):
        raise InputError("delivery", "part is outside the reader inventory")
    return name


def verify_delivery(data, expected_id=None):
    try:
        return _verify_delivery(data, expected_id)
    except (zipfile.BadZipFile, KeyError, TypeError, AttributeError) as error:
        raise InputError("delivery", "invalid sealed archive") from error


def _verify_delivery(data, expected_id):
    with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
        if archive.testzip() is not None:
            raise InputError("delivery", "archive checksum mismatch")
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise InputError("delivery", "two copies of the same archive part")
        index = require_document(archive, PACKET_INDEX)
        identifier = fingerprint(index)
        if expected_id is not None and identifier != expected_id:
            raise InputError("delivery", "archive belongs to another sealed packet")
        if index["schema"] != 1:
            raise InputError("delivery", "unknown packet schema")
        responses = require_document(archive, RESPONSE_INDEX)
        paths = set()
        total = 0
        for descriptor in index["parts"]:
            path = check_path(descriptor["path"])
            if path in paths:
                raise InputError("delivery", "duplicate part in inventory")
            paths.add(path)
            body = archive.read("web/" + path)
            if digest(body) != descriptor["sha256"] or len(body) != descriptor["size"]:
                raise InputError("delivery", f"checksum mismatch for {path}")
            headers = {"Content-Type": descriptor["mime"], **descriptor["headers"]}
            if responses.get(path) != headers:
                raise InputError("delivery", f"response declaration mismatch for {path}")
            total += len(body)
        if "index.html" not in paths:
            raise InputError("delivery", "missing reader document")
        if paths != set(responses):
            raise InputError("delivery", "response table has an extra or missing member")
        expected_names = {PACKET_INDEX, RESPONSE_INDEX} | {"web/" + p for p in paths}
        if set(names) != expected_names:
            raise InputError("delivery", "archive files differ from packet inventory")
        assets = ["assets/" + resource["file"] for resource in index["resources"]]
        if len(assets) != len(set(assets)) or set(assets) != paths - {"index.html"}:
            raise InputError("delivery", "resource list differs from archive inventory")
        return {
            "packet": identifier,
            "entry": index["entry"],
            "version": index["version"],
            "profile": index["profile"],
            "files": len(paths),
            "bytes": total,
        }
