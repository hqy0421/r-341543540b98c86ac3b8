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
    at TEXT NOT NULL,
    batch TEXT
);
CREATE TABLE IF NOT EXISTS batches(
    id TEXT PRIMARY KEY,
    created TEXT NOT NULL,
    manifest BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS confirmations(
    id TEXT PRIMARY KEY,
    request BLOB NOT NULL,
    request_hash TEXT NOT NULL,
    batch TEXT NOT NULL,
    created TEXT NOT NULL,
    result BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS batch_items(
    batch TEXT NOT NULL REFERENCES batches(id),
    entry TEXT NOT NULL,
    profile TEXT NOT NULL,
    plan TEXT NOT NULL,
    packet TEXT NOT NULL REFERENCES packets(id),
    receipt TEXT,
    PRIMARY KEY (batch, entry)
);
CREATE INDEX IF NOT EXISTS batch_items_packet ON batch_items(packet);
"""


class Shelf:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(movements)")}
        if "batch" not in columns:
            self.db.execute("ALTER TABLE movements ADD COLUMN batch TEXT")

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

    def _activate(self, entry, identifier, operation, batch=None):
        prior = self.active(entry)
        if prior == identifier:
            return False
        self.db.execute(
            "INSERT INTO shelf(entry,packet) VALUES(?,?) "
            "ON CONFLICT(entry) DO UPDATE SET packet=excluded.packet",
            (entry, identifier),
        )
        self.db.execute(
            "INSERT INTO movements(entry,prior,packet,operation,at,batch) "
            "VALUES(?,?,?,?,?,?)",
            (entry, prior, identifier, operation, timestamp(), batch),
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

    def lookup_confirmation(self, confirmation):
        """Return ``(canonical request bytes, stored result)`` for a retry."""
        row = self.db.execute(
            "SELECT request,result FROM confirmations WHERE id=?",
            (confirmation,),
        ).fetchone()
        if row is None:
            return None
        return row["request"], json.loads(row["result"])

    def commit_batch(self, request, manifest, packets):
        """Persist a joint opening and switch every slot in one transaction.

        The confirmation row is the idempotency guard: a repeated token with
        the same request returns the original result without another
        activation; a repeated token with a different request is rejected.
        """
        confirmation = request["confirmation"]
        request_bytes = canonical(request)
        batch_id = manifest["id"]
        with self.writing():
            previous = self.db.execute(
                "SELECT request,result FROM confirmations WHERE id=?",
                (confirmation,),
            ).fetchone()
            if previous is not None:
                if previous["request"] != request_bytes:
                    raise InputError(
                        "confirmation",
                        "confirmation token was already used with a different request",
                    )
                return json.loads(previous["result"])

            for packet in packets:
                for part in packet.parts:
                    self.db.execute("INSERT OR IGNORE INTO blobs VALUES(?,?)",
                                    (digest(part.body), part.body))
                self.db.execute(
                    "INSERT OR IGNORE INTO packets VALUES(?,?,?,?)",
                    (packet.id, packet.index["entry"], manifest["created"],
                     canonical(packet.index)),
                )
            self.db.execute(
                "INSERT OR IGNORE INTO batches VALUES(?,?,?)",
                (batch_id, manifest["created"], canonical(manifest)),
            )
            for row in manifest["items"]:
                self.db.execute(
                    "INSERT OR REPLACE INTO batch_items"
                    "(batch,entry,profile,plan,packet,receipt) VALUES(?,?,?,?,?,?)",
                    (batch_id, row["entry"], row["profile"], row["plan"],
                     row["packet"], row["receipt"]),
                )

            items = []
            for row in manifest["items"]:
                changed = self._activate(row["entry"], row["packet"],
                                         "batch-open", batch_id)
                items.append({
                    "entry": row["entry"],
                    "entryTitle": row["entryTitle"],
                    "profile": row["profile"],
                    "profileTitle": row["profileTitle"],
                    "plan": row["plan"],
                    "build": row["build"],
                    "policy": row["policy"],
                    "packet": row["packet"],
                    "receipt": row["receipt"],
                    "receiptClosed": row.get("receiptClosed"),
                    "changed": changed,
                    "url": f"/reader/{row['entry']}/",
                    "sealed": f"/sealed/{row['packet']}/",
                })
            result = {
                "schema": 1,
                "confirmation": confirmation,
                "batch": batch_id,
                "created": manifest["created"],
                "replayed": False,
                "count": len(items),
                "items": items,
                "urls": {row["entry"]: f"/sealed/{row['packet']}/"
                         for row in manifest["items"]},
            }
            self.db.execute(
                "INSERT INTO confirmations"
                "(id,request,request_hash,batch,created,result) VALUES(?,?,?,?,?,?)",
                (confirmation, request_bytes, digest(request_bytes), batch_id,
                 manifest["created"], canonical(result)),
            )
        return result

    def list_batches(self):
        rows = self.db.execute(
            "SELECT id,created,manifest FROM batches ORDER BY created DESC,id"
        ).fetchall()
        batches = []
        for row in rows:
            manifest = json.loads(row["manifest"])
            links = self.db.execute(
                "SELECT entry,profile,packet,receipt FROM batch_items "
                "WHERE batch=? ORDER BY entry", (row["id"],),
            ).fetchall()
            items = []
            for link in links:
                active_packet = self.active(link["entry"])
                items.append({
                    "entry": link["entry"],
                    "profile": link["profile"],
                    "packet": link["packet"],
                    "receipt": link["receipt"],
                    "active": active_packet == link["packet"],
                })
            batches.append({
                "id": row["id"],
                "created": row["created"],
                "confirmation": manifest.get("confirmation"),
                "entries": [item["entry"] for item in items],
                "items": items,
            })
        return batches

    def get_batch(self, batch_id):
        row = self.db.execute(
            "SELECT manifest FROM batches WHERE id=?", (batch_id,)
        ).fetchone()
        if row is None:
            raise InputError("batch", "unknown opening batch")
        manifest = json.loads(row["manifest"])
        links = {
            link["entry"]: dict(link)
            for link in self.db.execute(
                "SELECT entry,profile,plan,packet,receipt FROM batch_items "
                "WHERE batch=?", (batch_id,),
            ).fetchall()
        }
        for item in manifest["items"]:
            link = links.get(item["entry"])
            if link is not None:
                item["active"] = self.active(item["entry"]) == item["packet"]
        return manifest

    def batch_for_packet(self, identifier):
        row = self.db.execute(
            "SELECT batch,receipt FROM batch_items WHERE packet=? "
            "ORDER BY batch DESC LIMIT 1", (identifier,),
        ).fetchone()
        return dict(row) if row is not None else None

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
            "SELECT seq,entry,prior,packet,operation,at,batch FROM movements "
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
