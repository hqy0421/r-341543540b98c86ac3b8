"""Normalize PerformanceResourceTiming observations for our own preview."""
import math
from dataclasses import dataclass

from catalog.fields import InputError, choice, record, rows, string

INITIATORS = {
    "image": ("img",),
    "script": ("script",),
    "style": ("link",),
    "data": ("fetch",),
}


def milliseconds(value, field):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise InputError(field, "expected a finite browser clock value")
    if not 0 <= value <= 86_400_000:
        raise InputError(field, "browser clock value outside one recording day")
    return float(value)


def byte_count(value, field):
    if type(value) is not int or not 0 <= value <= 8_000_000:
        raise InputError(field, "invalid resource size")
    return value


@dataclass(frozen=True)
class Sample:
    asset: str
    path: str
    initiator: str
    start: float
    end: float
    transferred: int
    decoded: int

    @property
    def duration(self):
        return round(self.end - self.start, 3)

    def descriptor(self):
        return {
            "asset": self.asset,
            "path": self.path,
            "initiator": self.initiator,
            "start": self.start,
            "end": self.end,
            "duration": self.duration,
            "transferred": self.transferred,
            "decoded": self.decoded,
        }


def parse_samples(payload, plan, base_path):
    result = []
    assets = {base_path + plan.asset(name).file: plan.asset(name)
              for name in plan.members}
    for index, item in enumerate(rows(payload, "samples", 1024)):
        field = f"samples[{index}]"
        record(item, field, ("path", "initiator", "start", "end", "transferred", "decoded"))
        path = string(item["path"], field + ".path", 240)
        asset = assets.get(path)
        if asset is None:
            raise InputError(field, "resource does not belong to this preview")
        initiator = choice(item["initiator"], field + ".initiator", INITIATORS[asset.kind])
        start = milliseconds(item["start"], field + ".start")
        end = milliseconds(item["end"], field + ".end")
        if end < start:
            raise InputError(field, "response ended before it started")
        transferred = byte_count(item["transferred"], field + ".transferred")
        decoded = byte_count(item["decoded"], field + ".decoded")
        if decoded != len(asset.content):
            raise InputError(field, "decoded length differs from served file")
        result.append(Sample(asset.id, path, initiator, start, end, transferred, decoded))
    return tuple(sorted(result, key=lambda sample: (sample.start, sample.asset)))


def timing_summary(samples):
    if not samples:
        return {"requests": 0, "unique": 0, "first": None, "last": None,
                "span": 0, "transferred": 0, "decoded": 0, "initiators": {}}
    first = min(sample.start for sample in samples)
    last = max(sample.end for sample in samples)
    by_type = {}
    for sample in samples:
        by_type[sample.initiator] = by_type.get(sample.initiator, 0) + 1
    return {
        "requests": len(samples),
        "unique": len({sample.asset for sample in samples}),
        "first": first,
        "last": last,
        "span": round(last - first, 3),
        "transferred": sum(sample.transferred for sample in samples),
        "decoded": sum(sample.decoded for sample in samples),
        "initiators": by_type,
    }
