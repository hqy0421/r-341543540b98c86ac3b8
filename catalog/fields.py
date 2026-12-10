"""Small validators for the closed, local exhibition catalog format."""
import hashlib
import json
import re
from pathlib import Path


class InputError(ValueError):
    def __init__(self, field, detail):
        self.field = field
        self.detail = detail
        super().__init__(f"{field}: {detail}")


def record(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise InputError(field, "expected an object")
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing:
        raise InputError(field, "missing " + ", ".join(sorted(missing)))
    if extra:
        raise InputError(field, "unknown " + ", ".join(sorted(extra)))
    return value


def string(value, field, maximum=160):
    if not isinstance(value, str):
        raise InputError(field, "expected text")
    if not value.strip() or value.strip() != value:
        raise InputError(field, "expected nonempty trimmed text")
    if len(value) > maximum or any(ord(c) < 32 for c in value):
        raise InputError(field, "invalid text length or control character")
    return value


def key(value, field):
    string(value, field, 48)
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", value):
        raise InputError(field, "expected a lower-case catalog key")
    return value


def choice(value, field, options):
    if not isinstance(value, str) or value not in options:
        raise InputError(field, "expected one of " + ", ".join(options))
    return value


def rows(value, field, maximum=256):
    if not isinstance(value, list) or len(value) > maximum:
        raise InputError(field, f"expected a list with at most {maximum} items")
    return value


def keys(value, field):
    result = []
    for index, item in enumerate(rows(value, field)):
        name = key(item, f"{field}[{index}]")
        if name in result:
            raise InputError(field, f"duplicate reference {name}")
        result.append(name)
    return tuple(result)


def index_by_id(items, field):
    result = {}
    for item in items:
        if item.id in result:
            raise InputError(field, f"duplicate id {item.id}")
        result[item.id] = item
    if not result:
        raise InputError(field, "at least one item is required")
    return result


def pairs_to_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise InputError(name, "duplicate JSON field")
        result[name] = value
    return result


def decode(data, field):
    try:
        return json.loads(data, object_pairs_hook=pairs_to_object,
                          parse_constant=lambda x: invalid_number(field, x))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(field, "invalid UTF-8 JSON") from error


def invalid_number(field, text):
    raise InputError(field, f"unsupported number {text}")


def read_document(path):
    path = Path(path)
    if path.stat().st_size > 2_000_000:
        raise InputError(path.name, "document exceeds local catalog limit")
    return decode(path.read_text(encoding="utf-8"), path.name)


def canonical(document):
    return json.dumps(document, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(document):
    return digest(canonical(document))


def filename(value, field):
    string(value, field, 96)
    if not re.fullmatch(r"[a-z][a-z0-9-]*\.[a-z0-9]+", value):
        raise InputError(field, "expected a single local asset filename")
    return value
