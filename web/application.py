"""The local review desk, shared by the command line and HTTP controller."""
from pathlib import Path
from threading import RLock

from catalog.bundle import load_bundle
from catalog.fields import InputError, digest, record
from evidence.sessions import SessionDesk
from evidence.transcript import describe_receipt
from policy.headers import resource_headers
from policy.profiles import load_profiles
from release.export import export_delivery
from release.inspection import compare_packet, inspect_packet, shelf_report
from release.packet import build_packet
from release.store import Shelf
from review import batch as batch_flow
from review.batch import describe_batch, opening_preview
from review.gate import evaluate_gate, review_sheet
from review.plan import PlanBook
from review.worklist import inventory_crosswalk, next_recording, worklist
from web.documents import document_packet


class Desk:
    def __init__(self, directory, database):
        self.directory = Path(directory)
        self.book = PlanBook(load_bundle(directory), load_profiles(directory))
        self.shelf = Shelf(database)
        self.sessions = SessionDesk()
        self.lock = RLock()

    def catalog(self):
        return {
            "name": self.book.bundle.name,
            "version": self.book.bundle.version,
            "build": self.book.bundle.stamp,
            "entries": [entry.descriptor() for entry in self.book.bundle.entries.values()],
            "profiles": [profile.descriptor() for profile in self.book.profiles.values()],
            "storage": self.shelf.usage(),
        }

    def read(self, parts):
        if parts == ["catalog"]:
            return self.catalog()
        if parts == ["inventory"]:
            return inventory_crosswalk(self.book)
        if parts == ["shelf"]:
            return shelf_report(self.book, self.shelf)
        if parts in (["batches"], ["batch"]):
            return {"batches": self.shelf.list_batches()}
        if len(parts) == 2 and parts[0] == "batch":
            return describe_batch(self.book, self.shelf, parts[1])
        if len(parts) == 2 and parts[0] == "opening":
            return opening_preview(self.book, self.shelf, parts[1])
        if len(parts) == 2 and parts[0] == "queue":
            return worklist(self.book, self.shelf, self.sessions, parts[1])
        if len(parts) == 2 and parts[0] == "session":
            return self.sessions.get(parts[1]).describe()
        if len(parts) == 2 and parts[0] == "receipt":
            receipt = self.shelf.receipt(parts[1])
            plan = None
            if receipt["entry"] in self.book.bundle.entries and receipt["profile"] in self.book.profiles:
                plan = self.book.get(receipt["entry"], receipt["profile"])
            return describe_receipt(receipt, plan)
        if len(parts) == 2 and parts[0] == "packet":
            report = inspect_packet(self.shelf, parts[1])
            report["batch"] = self.shelf.batch_for_packet(parts[1])
            return report
        if len(parts) == 2 and parts[0] == "history":
            self.book.bundle.entry(parts[1])
            return {
                "entry": parts[1],
                "packages": self.shelf.packages(parts[1]),
                "movements": self.shelf.history(parts[1]),
            }
        if len(parts) == 3 and parts[0] == "review":
            plan = self.book.get(parts[1], parts[2])
            report = review_sheet(plan, self.shelf.receipts(plan))
            report["sessions"] = self.sessions.for_plan(plan)
            report["active"] = self.shelf.active(parts[1])
            return report
        if len(parts) == 4 and parts[0] == "compare":
            return self.book.compare(*parts[1:])
        if len(parts) == 4 and parts[0] == "delta":
            plan = self.book.get(parts[1], parts[2])
            return compare_packet(self.shelf, parts[3], plan)
        raise InputError("route", "unknown desk resource")

    BATCH_ROUTES = {
        ("batch", "confirm"), ("batch", "publish"), ("batch", "open"),
        ("opening", "confirm"), ("opening", "publish"), ("opening", "open"),
        ("confirm",), ("publish-batch",), ("batch-confirm",), ("open-batch",),
        ("batch",), ("opening",),
    }

    def confirm_batch(self, payload):
        """One idempotent confirmation that opens every selected entry together."""
        with self.lock:
            return batch_flow.confirm_batch(self.book, self.shelf, payload)

    publish_batch = confirm_batch
    confirm_opening = confirm_batch

    def change(self, parts, payload):
        if tuple(parts) in self.BATCH_ROUTES:
            return self.confirm_batch(payload)
        if len(parts) == 2 and parts[0] == "next":
            record(payload, "assignment", ())
            return next_recording(self.book, self.shelf, self.sessions, parts[1])
        if len(parts) == 3 and parts[0] == "record":
            record(payload, "recording", ())
            plan = self.book.get(parts[1], parts[2])
            return self.sessions.start(plan).describe()
        if len(parts) == 2 and parts[0] == "cancel":
            record(payload, "cancel", ())
            return self.sessions.get(parts[1]).cancel()
        if len(parts) == 2 and parts[0] == "finish":
            session = self.sessions.get(parts[1])
            receipt = session.finish(payload)
            self.shelf.record(receipt)
            return receipt
        if len(parts) == 3 and parts[0] == "publish":
            record(payload, "publication", ("plan",))
            plan = self.book.get(parts[1], parts[2])
            if plan.stamp != payload["plan"]:
                raise InputError("publication", "review the current plan before publication")
            receipts = self.shelf.receipts(plan)
            gate = evaluate_gate(plan, receipts)
            packet = build_packet(plan, gate)
            return self.shelf.publish(packet)
        if len(parts) == 3 and parts[0] == "restore":
            record(payload, "restoration", ())
            return self.shelf.restore(parts[1], parts[2])
        raise InputError("route", "unknown review operation")

    def preview(self, parts):
        if not parts:
            raise InputError("preview", "recording identifier missing")
        session = self.sessions.get(parts[0])
        if session.state == "cancelled":
            raise InputError("preview", "recording has been cancelled")
        if len(parts) == 1:
            packet = document_packet(session.plan, session)
            return packet["body"], {"Content-Type": "text/html; charset=utf-8", **packet["headers"]}
        if len(parts) == 3 and parts[1] == "assets":
            asset = session.serve(parts[2])
            return asset.content, resource_headers(asset.mime, digest(asset.content))
        raise InputError("route", "unknown preview resource")

    def reader_location(self, entry):
        identifier = self.shelf.active(entry)
        if not identifier:
            raise InputError("publication", "entry has no reader delivery")
        return f"/sealed/{identifier}/"

    def download(self, identifier):
        data = export_delivery(self.shelf, identifier)
        return data, {
            "Content-Type": "application/zip",
            "Content-Disposition": f'attachment; filename="reader-{identifier[:16]}.zip"',
        }

    def sealed(self, parts):
        if len(parts) == 1:
            path = "index.html"
        elif len(parts) == 3 and parts[1] == "assets":
            path = "assets/" + parts[2]
        else:
            raise InputError("route", "unknown sealed resource")
        part = self.shelf.read_part(parts[0], path)
        return part.body, {"Content-Type": part.mime, **part.headers}
