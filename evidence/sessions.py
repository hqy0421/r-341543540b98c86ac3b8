"""Live local preview sessions. Only delivered catalog files can earn evidence."""
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from catalog.fields import InputError, fingerprint, record, string
from evidence.timing import milliseconds, parse_samples, timing_summary


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class Session:
    id: str
    plan: object
    created: str
    state: str = "open"
    deliveries: Counter = field(default_factory=Counter)
    receipt: dict | None = None
    submission: str | None = None

    @property
    def base(self):
        return f"/preview/{self.id}/"

    def describe(self):
        return {
            "id": self.id,
            **self.plan.identity(),
            "created": self.created,
            "state": self.state,
            "url": self.base,
            "deliveries": dict(self.deliveries),
            "receipt": self.receipt,
        }

    def serve(self, leaf):
        for name in self.plan.members:
            asset = self.plan.asset(name)
            if asset.file == leaf:
                if self.state == "open":
                    self.deliveries[name] += 1
                return asset
        raise InputError("resource", "file is outside the session plan")

    def finish(self, payload):
        submitted = fingerprint(payload)
        if self.state == "finished" and self.submission == submitted:
            return self.receipt
        if self.state != "open":
            raise InputError("session", "recording already closed")
        record(payload, "observation", ("samples", "browser", "timeOrigin", "finishedAt"))
        browser = string(payload["browser"], "browser", 360)
        origin = payload["timeOrigin"]
        if type(origin) not in (int, float) or not 1e12 <= origin < 1e13:
            raise InputError("timeOrigin", "expected browser epoch milliseconds")
        finished = milliseconds(payload["finishedAt"], "finishedAt")
        samples = parse_samples(payload["samples"], self.plan, self.base + "assets/")
        claims = Counter(sample.asset for sample in samples)
        for name, count in claims.items():
            if count > self.deliveries[name]:
                raise InputError(name, "more samples than local responses")
        if any(sample.end > finished for sample in samples):
            raise InputError("finishedAt", "recording closed before resource response")
        missing = [name for name in self.plan.required_proof if not claims[name]]
        receipt = {
            "id": self.id,
            **self.plan.identity(),
            "created": self.created,
            "closed": timestamp(),
            "browser": browser,
            "timeOrigin": origin,
            "finishedAt": finished,
            "samples": [sample.descriptor() for sample in samples],
            "deliveries": dict(self.deliveries),
            "observed": sorted(claims),
            "missing": missing,
            "complete": not missing,
            "metrics": timing_summary(samples),
        }
        self.receipt = receipt
        self.submission = submitted
        self.state = "finished"
        return receipt

    def cancel(self):
        if self.state == "finished":
            raise InputError("session", "a finished recording cannot be cancelled")
        self.state = "cancelled"
        return self.describe()


class SessionDesk:
    def __init__(self, capacity=64):
        self.capacity = capacity
        self.sessions = {}

    def start(self, plan):
        if len(self.sessions) >= self.capacity:
            expired = next((s for s in self.sessions.values() if s.state != "open"), None)
            if expired is None:
                raise InputError("sessions", "close an open recording first")
            del self.sessions[expired.id]
        identifier = secrets.token_hex(12)
        session = Session(identifier, plan, timestamp())
        self.sessions[identifier] = session
        return session

    def get(self, identifier):
        if identifier not in self.sessions:
            raise InputError("session", "unknown recording")
        return self.sessions[identifier]

    def for_plan(self, plan):
        return [session.describe() for session in reversed(self.sessions.values())
                if session.plan.stamp == plan.stamp]
