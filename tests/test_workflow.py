import json
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

from catalog.fields import InputError
from evidence.timing import INITIATORS
from release.export import export_delivery, verify_delivery
from review.gate import evaluate_gate
from web.application import Desk

SAMPLE = Path(__file__).resolve().parents[1] / "sample"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = SAMPLE.parent / "build"
        temporary.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=temporary)
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "desk.sqlite"
        self.desk = Desk(SAMPLE, self.db)
        self.addCleanup(self.desk.shelf.close)

    def plan(self, entry="exhibition", profile="public"):
        return self.desk.book.get(entry, profile)

    def visit(self, entry="exhibition", profile="public"):
        return self.desk.change(["record", entry, profile], {})

    def payload(self, session_id, names):
        session = self.desk.sessions.get(session_id)
        samples = []
        for i, name in enumerate(names):
            asset = session.plan.asset(name)
            body, headers = self.desk.preview([session_id, "assets", asset.file])
            self.assertEqual(body, asset.content)
            self.assertEqual(headers["Content-Type"], asset.mime)
            samples.append({
                "path": session.base + "assets/" + asset.file,
                "initiator": INITIATORS[asset.kind][0],
                "start": i * 10.0,
                "end": i * 10.0 + 3,
                "transferred": len(body) + 200,
                "decoded": len(body),
            })
        return {
            "browser": "Local test fixture",
            "timeOrigin": 1_800_000_000_000,
            "finishedAt": 1000,
            "samples": samples,
        }

    def finish(self, session_id, names):
        payload = self.payload(session_id, names)
        return self.desk.change(["finish", session_id], payload)

    def make_ready(self, entry="exhibition", profile="public"):
        plan = self.plan(entry, profile)
        created = self.visit(entry, profile)
        self.finish(created["id"], plan.required_proof)
        return plan

    def publish(self, plan):
        return self.desk.change(["publish", plan.entry.id, plan.profile.id], {"plan": plan.stamp})

    def test_fileless_placeholder_never_rendered(self):
        visit = self.visit()
        page, headers = self.desk.preview([visit["id"]])
        self.assertIn(b"cover.png", page)
        self.assertNotIn(b"reserved", page)
        self.assertNotIn(b"study.png", page)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])

    def test_complete_recording_idempotence_and_transcript(self):
        session = self.visit()["id"]
        plan = self.plan()
        payload = self.payload(session, plan.required_proof)
        first = self.desk.change(["finish", session], payload)
        second = self.desk.change(["finish", session], payload)
        self.assertEqual(first, second)
        self.assertTrue(first["complete"])
        transcript = self.desk.read(["receipt", session])
        self.assertEqual(len(transcript["timeline"]), len(plan.required_proof))
        self.assertTrue(transcript["matchesCurrentPlan"])
        self.assertEqual(self.desk.shelf.usage()["recordings"], 1)

    def test_observation_without_matched_delivery_is_rejected(self):
        one = self.visit()["id"]
        two = self.visit()["id"]
        payload = self.payload(one, ["cover"])
        payload["samples"][0]["path"] = f"/preview/{two}/assets/cover.png"
        with self.assertRaises(InputError):
            self.desk.change(["finish", two], payload)

    def test_incomplete_sessions_not_joined(self):
        plan = self.plan()
        self.finish(self.visit()["id"], plan.required_proof[:2])
        self.finish(self.visit()["id"], plan.required_proof[2:])
        gate = evaluate_gate(plan, self.desk.shelf.receipts(plan))
        self.assertEqual(gate.status, "awaiting-recording")
        with self.assertRaises(InputError):
            self.publish(plan)

    def test_policy_hold_survives_complete_observation(self):
        plan = self.make_ready(profile="gallery")
        gate = evaluate_gate(plan, self.desk.shelf.receipts(plan))
        self.assertEqual(gate.status, "policy-hold")
        with self.assertRaises(InputError):
            self.publish(plan)

    def test_release_and_restore_frozen_packet(self):
        public = self.publish(self.make_ready())
        quiet = self.publish(self.make_ready(profile="quiet"))
        self.assertNotEqual(public["packet"], quiet["packet"])
        self.assertEqual(self.desk.reader_location("exhibition"), f'/sealed/{quiet["packet"]}/')
        original = self.desk.sealed([public["packet"]])
        self.desk.change(["restore", "exhibition", public["packet"]], {})
        self.assertEqual(self.desk.reader_location("exhibition"), f'/sealed/{public["packet"]}/')
        self.assertEqual(self.desk.sealed([public["packet"]]), original)
        history = self.desk.read(["history", "exhibition"])
        self.assertEqual([row["operation"] for row in history["movements"]],
                         ["restore", "publish", "publish"])
        with self.assertRaises(InputError):
            self.desk.change(["restore", "library", public["packet"]], {})

    def test_complete_proof_survives_restart(self):
        self.make_ready()
        another = Desk(SAMPLE, self.db)
        self.addCleanup(another.shelf.close)
        review = another.read(["review", "exhibition", "public"])
        self.assertTrue(review["gate"]["ready"])
        self.assertFalse(review["sessions"])
        packet = another.change(["publish", "exhibition", "public"], {"plan": review["plan"]})
        self.assertEqual(another.shelf.active("exhibition"), packet["packet"])

    def test_queue_claims_distinct_entries(self):
        first = self.desk.change(["next", "public"], {})
        second = self.desk.change(["next", "public"], {})
        third = self.desk.change(["next", "public"], {})
        self.assertEqual(first["entry"], "exhibition")
        self.assertEqual(second["entry"], "library")
        self.assertFalse(third["assigned"])
        self.desk.change(["cancel", first["session"]["id"]], {})
        self.assertEqual(self.desk.change(["next", "public"], {})["entry"], "exhibition")

    def test_packet_export_contains_only_selected_bytes(self):
        plan = self.make_ready()
        result = self.publish(plan)
        data = export_delivery(self.desk.shelf, result["packet"])
        stats = verify_delivery(data, result["packet"])
        self.assertEqual(stats["files"], 1 + len(plan.members))
        with zipfile.ZipFile(BytesIO(data)) as archive:
            self.assertIn("web/assets/cover.png", archive.namelist())
            self.assertNotIn("web/assets/study.png", archive.namelist())
            self.assertNotIn("web/assets/observer.js", archive.namelist())
            index = json.loads(archive.read("packet.json"))
            self.assertEqual(index["receipt"], self.desk.shelf.receipts(plan)[0]["id"])
        with self.assertRaises(InputError):
            verify_delivery(data, "different-packet")

    def test_packet_delta_reports_membership(self):
        plan = self.make_ready()
        result = self.publish(plan)
        report = self.desk.read(["delta", "exhibition", "quiet", result["packet"]])
        self.assertEqual(report["changes"], [
            {"asset": "painting-labels", "status": "removed", "fields": ["membership"]}])
        self.assertFalse(report["samePlan"])

    def test_shelf_handover_checks_active_bytes_and_current_catalog(self):
        result = self.publish(self.make_ready())
        handover = self.desk.read(["shelf"])
        self.assertEqual(handover["counts"], {"aligned": 1, "unpublished": 1})
        self.assertEqual(handover["entries"][0]["packet"], result["packet"])
        index = self.desk.shelf.index(result["packet"])
        checksum = index["parts"][0]["sha256"]
        self.desk.shelf.db.execute("DELETE FROM blobs WHERE checksum=?", (checksum,))
        handover = self.desk.read(["shelf"])
        self.assertEqual(handover["counts"]["damaged"], 1)


if __name__ == "__main__":
    unittest.main()
