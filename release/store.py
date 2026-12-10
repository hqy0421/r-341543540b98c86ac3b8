"""Transactional shelf for reader deliveries, proof and activation history."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from catalog.fields import InputError, canonical, digest, fingerprint
from evidence.sessions import timestamp
from release.packet import Part


SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings(
    id TEXT PRIMARY KEY,
    plan TEXT NOT NULL,
    closed TEXT NOT NULL,
    document BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS recordings_by_plan ON recordings(plan, closed);
CREATE TABLE IF NOT EXISTS blobs(
    checksum TEXT PRIMARY KEY,
    content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS packets(
    id TEXT PRIMARY KEY,
    entry TEXT NOT NULL,
    created TEXT NOT NULL,
    inventory BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS packets_by_entry ON packets(entry, created);
CREATE TABLE IF NOT EXISTS shelf(
    entry TEXT PRIMARY KEY,
    packet TEXT NOT NULL REFERENCES packets(id)
);
CREATE TABLE IF NOT EXISTS movements(
    seq INTEGER PRIMARY KEY,
    entry TEXT NOT NULL,
    prior TEXT,
    packet TEXT NOT NULL REFERENCES packets(id),
    operation TEXT NOT NULL,
    at TEXT NOT NULL
);
"""


class Shelf:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    @contextmanager
    def writing(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

    def record(self, receipt):
        data = canonical(receipt)
        with self.writing():
            prior = self.db.execute(
                "SELECT document FROM recordings WHERE id=?", (receipt["id"],)
            ).fetchone()
            if prior is not None:
                if prior["document"] != data:
                    raise InputError("receipt", "recording id already used")
                return
            self.db.execute(
                "INSERT INTO recordings VALUES(?,?,?,?)",
                (receipt["id"], receipt["plan"], receipt["closed"], data),
            )

    def receipts(self, plan):
        rows = self.db.execute(
            "SELECT document FROM recordings WHERE plan=? ORDER BY closed,id",
            (plan.stamp,),
        )
        return [json.loads(row["document"]) for row in rows]

    def receipt(self, identifier):
        row = self.db.execute("SELECT document FROM recordings WHERE id=?",
                              (identifier,)).fetchone()
        if row is None:
            raise InputError("receipt", "unknown filed recording")
        return json.loads(row["document"])

    def active(self, entry):
        row = self.db.execute("SELECT packet FROM shelf WHERE entry=?", (entry,)).fetchone()
        return row["packet"] if row else None

    def active_entries(self):
        return [row["entry"] for row in self.db.execute("SELECT entry FROM shelf ORDER BY entry")]

    def index(self, identifier):
        row = self.db.execute("SELECT inventory FROM packets WHERE id=?",
                              (identifier,)).fetchone()
        if row is None:
            raise InputError("delivery", "unknown reader packet")
        inventory = json.loads(row["inventory"])
        if fingerprint(inventory) != identifier:
            raise InputError("delivery", "stored inventory failed integrity check")
        return inventory

    def _activate(self, entry, identifier, operation):
        prior = self.active(entry)
        if prior == identifier:
            return False
        self.db.execute(
            "INSERT INTO shelf(entry,packet) VALUES(?,?) "
            "ON CONFLICT(entry) DO UPDATE SET packet=excluded.packet",
            (entry, identifier),
        )
        self.db.execute(
            "INSERT INTO movements(entry,prior,packet,operation,at) VALUES(?,?,?,?,?)",
            (entry, prior, identifier, operation, timestamp()),
        )
        return True

    def publish(self, packet):
        entry = packet.index["entry"]
        with self.writing():
            if packet.index["receipt"]:
                self.receipt(packet.index["receipt"])
            for part in packet.parts:
                self.db.execute("INSERT OR IGNORE INTO blobs VALUES(?,?)",
                                (digest(part.body), part.body))
            self.db.execute(
                "INSERT OR IGNORE INTO packets VALUES(?,?,?,?)",
                (packet.id, entry, timestamp(), canonical(packet.index)),
            )
            changed = self._activate(entry, packet.id, "publish")
        return {"packet": packet.id, "entry": entry, "changed": changed,
                "url": f"/reader/{entry}/"}

    def restore(self, entry, identifier):
        with self.writing():
            inventory = self.index(identifier)
            if inventory["entry"] != entry:
                raise InputError("restore", "packet belongs to another entry")
            self.check_parts(inventory)
            changed = self._activate(entry, identifier, "restore")
        return {"packet": identifier, "entry": entry, "changed": changed,
                "url": f"/reader/{entry}/"}

    def _load_part(self, descriptor):
        row = self.db.execute("SELECT content FROM blobs WHERE checksum=?",
                              (descriptor["sha256"],)).fetchone()
        if row is None:
            raise InputError("delivery", "packet content missing")
        body = row["content"]
        if len(body) != descriptor["size"] or digest(body) != descriptor["sha256"]:
            raise InputError("delivery", "packet content failed integrity check")
        return Part(descriptor["path"], body, descriptor["mime"], descriptor["headers"])

    def check_parts(self, inventory):
        for descriptor in inventory["parts"]:
            self._load_part(descriptor)

    def read_part(self, identifier, path):
        inventory = self.index(identifier)
        for descriptor in inventory["parts"]:
            if descriptor["path"] == path:
                return self._load_part(descriptor)
        raise InputError("resource", "file is outside the sealed delivery")

    def history(self, entry):
        rows = self.db.execute(
            "SELECT seq,entry,prior,packet,operation,at FROM movements "
            "WHERE entry=? ORDER BY seq DESC", (entry,),
        )
        return [dict(row) for row in rows]

    def packages(self, entry):
        active = self.active(entry)
        result = []
        rows = self.db.execute(
            "SELECT id,created,inventory FROM packets WHERE entry=? ORDER BY created DESC,id",
            (entry,),
        )
        for row in rows:
            index = json.loads(row["inventory"])
            result.append({
                "id": row["id"],
                "created": row["created"],
                "entry": entry,
                "active": active == row["id"],
                "profile": index["profile"],
                "version": index["version"],
                "receipt": index["receipt"],
                "resources": len(index["resources"]),
                "size": sum(part["size"] for part in index["parts"]),
            })
        return result

    def usage(self):
        blobs = self.db.execute("SELECT count(*),coalesce(sum(length(content)),0) FROM blobs").fetchone()
        slots = self.db.execute("SELECT count(*) FROM shelf").fetchone()[0]
        deliveries = self.db.execute("SELECT count(*) FROM packets").fetchone()[0]
        receipts = self.db.execute("SELECT count(*) FROM recordings").fetchone()[0]
        return {"uniqueFiles": blobs[0], "storedBytes": blobs[1],
                "activeEntries": slots, "deliveries": deliveries, "recordings": receipts}
