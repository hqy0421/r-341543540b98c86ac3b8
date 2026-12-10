"""Acceptance tests for the joint two-entry opening confirmation."""
import http.client
import json
import tempfile
import threading
import time
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

from catalog.fields import InputError
from evidence.timing import INITIATORS
from release.batch import confirm_batch as release_confirm_batch
from release.export import export_delivery, verify_delivery
from review import batch as batch_flow
from web.application import Desk
from web.server import ReviewServer

SAMPLE = Path(__file__).resolve().parents[1] / "sample"


class JointOpeningTests(unittest.TestCase):
    def setUp(self):
        temporary = SAMPLE.parent / "build"
        temporary.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=temporary)
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "desk.sqlite"
        self.desk = Desk(SAMPLE, self.db)
        self.addCleanup(self.desk.shelf.close)

    # -- fixtures ---------------------------------------------------------

    def record_ready(self, entry="exhibition", profile="public", delay=0.0):
        """Create a visit, serve every required proof asset and file it."""
        plan = self.desk.book.get(entry, profile)
        created = self.desk.change(["record", entry, profile], {})
        session = self.desk.sessions.get(created["id"])
        samples = []
        for i, name in enumerate(plan.required_proof):
            asset = session.plan.asset(name)
            body, headers = self.desk.preview([session.id, "assets", asset.file])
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
        if delay:
            time.sleep(delay)
        payload = {
            "browser": "Local joint-opening fixture",
            "timeOrigin": 1_800_000_000_000,
            "finishedAt": 1000,
            "samples": samples,
        }
        receipt = self.desk.change(["finish", session.id], payload)
        self.assertTrue(receipt["complete"])
        return plan, receipt

    def review(self, entry, profile):
        return self.desk.read(["review", entry, profile])

    def pin(self, entry, profile):
        report = self.review(entry, profile)
        return {
            "entry": entry,
            "profile": profile,
            "plan": report["plan"],
            "receipt": report["gate"]["receipt"],
        }

    def payload(self, confirmation="cfm-joint-1", entries=("exhibition", "library"),
                profiles=None):
        profiles = profiles or {}
        items = [self.pin(entry, profiles.get(entry, "public")) for entry in entries]
        payload = {"items": items}
        if confirmation is not None:
            payload["confirmation"] = confirmation
        return payload

    def confirm(self, payload, route=("batch", "confirm")):
        return self.desk.change(list(route), payload)

    def table_count(self, table):
        return self.desk.shelf.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def batch_open_moves(self, entry, batch_id=None):
        moves = [row for row in self.desk.shelf.history(entry)
                 if row["operation"] == "batch-open"]
        if batch_id is not None:
            moves = [row for row in moves if row["batch"] == batch_id]
        return moves

    # -- the requested behaviour -----------------------------------------

    def test_one_confirmation_switches_both_addresses_to_one_batch(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        payload = self.payload("cfm-open-both")

        result = self.confirm(payload)

        self.assertEqual(result["confirmation"], "cfm-open-both")
        self.assertEqual(result["count"], 2)
        self.assertFalse(result["replayed"])
        self.assertEqual({item["entry"] for item in result["items"]},
                         {"exhibition", "library"})
        for item in result["items"]:
            self.assertTrue(item["changed"], item)
            self.assertEqual(self.desk.shelf.active(item["entry"]), item["packet"])
            self.assertEqual(self.desk.reader_location(item["entry"]),
                             f'/sealed/{item["packet"]}/')
            self.assertTrue(item["receipt"])

        batch = self.desk.read(["batch", result["batch"]])
        self.assertEqual(batch["id"], result["batch"])
        self.assertEqual(batch["confirmation"], "cfm-open-both")
        self.assertEqual({item["entry"] for item in batch["items"]},
                         {"exhibition", "library"})
        self.assertEqual(self.table_count("batches"), 1)
        self.assertEqual(self.table_count("confirmations"), 1)
        self.assertEqual(self.table_count("batch_items"), 2)
        for entry in ("exhibition", "library"):
            moves = self.batch_open_moves(entry, result["batch"])
            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0]["operation"], "batch-open")
            self.assertIsNone(moves[0]["prior"])
            self.assertEqual(moves[0]["packet"],
                             next(i["packet"] for i in result["items"]
                                  if i["entry"] == entry))

        listed = self.desk.read(["batches"])["batches"]
        self.assertEqual([row["id"] for row in listed], [result["batch"]])
        preview = self.desk.read(["opening", "public"])
        self.assertTrue(preview["ready"])
        self.assertEqual({row["entry"] for row in preview["entries"]},
                         {"exhibition", "library"})

    def test_each_sealed_delivery_traces_its_actual_witness(self):
        _, ex_receipt = self.record_ready("exhibition", "public")
        _, lib_receipt = self.record_ready("library", "public")
        result = self.confirm(self.payload("cfm-trace"))

        expected = {"exhibition": ex_receipt["id"], "library": lib_receipt["id"]}
        for item in result["items"]:
            receipt_id = expected[item["entry"]]
            self.assertEqual(item["receipt"], receipt_id)

            index = self.desk.shelf.index(item["packet"])
            self.assertEqual(index["receipt"], receipt_id)
            self.assertEqual(index["entry"], item["entry"])
            self.assertEqual(index["profile"], "public")

            data = export_delivery(self.desk.shelf, item["packet"])
            stats = verify_delivery(data, item["packet"])
            self.assertEqual(stats["entry"], item["entry"])
            with zipfile.ZipFile(BytesIO(data)) as archive:
                packet_index = json.loads(archive.read("packet.json"))
                self.assertEqual(packet_index["receipt"], receipt_id)

            inspector = self.desk.read(["packet", item["packet"]])
            self.assertEqual(inspector["receipt"], receipt_id)
            self.assertEqual(inspector["batch"]["batch"], result["batch"])
            self.assertEqual(inspector["batch"]["receipt"], receipt_id)

        batch = self.desk.read(["batch", result["batch"]])
        for item in batch["items"]:
            self.assertEqual(item["witness"]["id"], expected[item["entry"]])
            self.assertEqual(item["packetDetail"]["receipt"],
                             expected[item["entry"]])
            self.assertTrue(item["active"])

        # The release-layer entry point is the same orchestration.
        self.assertIs(release_confirm_batch, batch_flow.confirm_batch)

    def test_retry_of_same_confirmation_activates_only_once(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        payload = self.payload("cfm-idempotent")

        first = self.confirm(payload)
        second = self.confirm(payload)
        third = self.confirm(payload, route=("batch", "publish"))

        for replay in (second, third):
            self.assertEqual(replay["batch"], first["batch"])
            self.assertEqual([item["packet"] for item in replay["items"]],
                             [item["packet"] for item in first["items"]])
            self.assertTrue(replay["replayed"])
        self.assertFalse(first["replayed"])

        self.assertEqual(self.table_count("confirmations"), 1)
        self.assertEqual(self.table_count("batches"), 1)
        self.assertEqual(self.table_count("batch_items"), 2)
        for entry in ("exhibition", "library"):
            self.assertEqual(len(self.batch_open_moves(entry)), 1)

    def test_identical_retry_without_token_is_deterministically_idempotent(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        payload = self.payload(confirmation=None)

        first = self.confirm(payload)
        second = self.confirm(payload)

        self.assertEqual(second["batch"], first["batch"])
        self.assertTrue(second["replayed"])
        self.assertEqual(self.table_count("confirmations"), 1)
        for entry in ("exhibition", "library"):
            self.assertEqual(len(self.batch_open_moves(entry)), 1)

    def test_token_reuse_with_different_request_is_rejected(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        payload = self.payload("cfm-reuse")
        first = self.confirm(payload)

        changed = json.loads(json.dumps(payload))
        changed["items"][0]["receipt"] = "different-witness-id"
        with self.assertRaisesRegex(InputError, "different request"):
            self.confirm(changed)

        self.assertEqual(self.table_count("confirmations"), 1)
        self.assertEqual(self.table_count("batches"), 1)
        for entry in ("exhibition", "library"):
            self.assertEqual(len(self.batch_open_moves(entry)), 1)
        self.assertEqual(self.desk.shelf.active("exhibition"),
                         first["items"][0]["packet"])

    def test_one_unqualified_entry_keeps_the_whole_batch_on_old_service(self):
        # Existing service for both addresses from the previous opening.
        ex_plan, _ = self.record_ready("exhibition", "public")
        lib_plan, _ = self.record_ready("library", "public")
        old_ex = self.desk.change(["publish", "exhibition", "public"],
                                  {"plan": ex_plan.stamp})
        old_lib = self.desk.change(["publish", "library", "public"],
                                   {"plan": lib_plan.stamp})
        self.assertEqual(self.desk.reader_location("exhibition"),
                         f'/sealed/{old_ex["packet"]}/')
        self.assertEqual(self.desk.reader_location("library"),
                         f'/sealed/{old_lib["packet"]}/')

        # The exhibition gets a newer complete witness and is ready to switch;
        # the reading room selection (Exhibition-only policy on the library)
        # is on policy hold.
        self.record_ready("exhibition", "public", delay=0.02)
        ex_review = self.review("exhibition", "public")
        library_hold = self.review("library", "gallery")
        self.assertEqual(library_hold["gate"]["status"], "policy-hold")

        payload = {
            "confirmation": "cfm-crown-abort",
            "items": [
                {"entry": "exhibition", "profile": "public",
                 "plan": ex_review["plan"],
                 "receipt": ex_review["gate"]["receipt"]},
                {"entry": "library", "profile": "gallery",
                 "plan": library_hold["plan"],
                 "receipt": library_hold["gate"]["receipt"]},
            ],
        }
        with self.assertRaises(InputError) as caught:
            self.confirm(payload)
        self.assertIn("library", str(caught.exception))
        self.assertIn("not ready", str(caught.exception))

        # Both reader addresses still serve the old batch's deliveries.
        self.assertEqual(self.desk.shelf.active("exhibition"), old_ex["packet"])
        self.assertEqual(self.desk.shelf.active("library"), old_lib["packet"])
        self.assertEqual(self.desk.reader_location("exhibition"),
                         f'/sealed/{old_ex["packet"]}/')
        self.assertEqual(self.desk.reader_location("library"),
                         f'/sealed/{old_lib["packet"]}/')
        self.assertEqual(self.table_count("batches"), 0)
        self.assertEqual(self.table_count("confirmations"), 0)
        self.assertEqual(self.table_count("batch_items"), 0)
        self.assertEqual(self.table_count("packets"), 2)
        for entry, old in (("exhibition", old_ex), ("library", old_lib)):
            moves = self.desk.shelf.history(entry)
            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0]["operation"], "publish")
            self.assertEqual(moves[0]["packet"], old["packet"])

    def test_plan_change_before_confirmation_aborts_entire_batch(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        payload = self.payload("cfm-plan-drift")
        payload["items"][0]["plan"] = self.desk.book.get(
            "exhibition", "quiet").stamp

        with self.assertRaisesRegex(InputError, "plan changed"):
            self.confirm(payload)

        self.assertIsNone(self.desk.shelf.active("exhibition"))
        self.assertIsNone(self.desk.shelf.active("library"))
        self.assertEqual(self.table_count("batches"), 0)
        self.assertEqual(self.table_count("confirmations"), 0)

    def test_witness_change_before_confirmation_aborts_then_refresh_reconfirms(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        stale_payload = self.payload("cfm-witness-drift")
        reviewed_ex_witness = stale_payload["items"][0]["receipt"]

        # A newer complete exhibition recording is filed after the review.
        _, new_ex_receipt = self.record_ready("exhibition", "public", delay=0.02)
        self.assertNotEqual(new_ex_receipt["id"], reviewed_ex_witness)

        with self.assertRaisesRegex(InputError, "witness changed"):
            self.confirm(stale_payload)
        self.assertEqual(self.table_count("batches"), 0)
        self.assertIsNone(self.desk.shelf.active("exhibition"))

        # Refresh the desk: a fresh confirmation with current pins succeeds.
        fresh = self.payload("cfm-witness-refresh")
        result = self.confirm(fresh)
        ex_item = next(item for item in result["items"] if item["entry"] == "exhibition")
        lib_item = next(item for item in result["items"] if item["entry"] == "library")
        self.assertEqual(ex_item["receipt"], new_ex_receipt["id"])
        self.assertEqual(lib_item["receipt"],
                         fresh["items"][1]["receipt"])
        self.assertEqual(self.desk.shelf.active("exhibition"), ex_item["packet"])
        self.assertEqual(self.desk.shelf.active("library"), lib_item["packet"])

    def test_batch_record_survives_restart(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        result = self.confirm(self.payload("cfm-restart"))

        another = Desk(SAMPLE, self.db)
        self.addCleanup(another.shelf.close)
        report = another.read(["batch", result["batch"]])
        self.assertEqual(len(report["items"]), 2)
        for item in report["items"]:
            self.assertEqual(another.shelf.active(item["entry"]), item["packet"])
            self.assertTrue(item["receipt"])
        self.assertEqual(len(another.read(["batches"])["batches"]), 1)

    def test_payload_aliases_and_dict_keyed_selections(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        ex = self.pin("exhibition", "public")
        lib = self.pin("library", "public")
        payload = {
            "id": "cfm-alias-shapes",
            "entries": {
                "exhibition": {"profileId": ex["profile"], "planStamp": ex["plan"],
                               "witnessId": ex["receipt"]},
                "library": {"policy": lib["profile"], "plan": lib["plan"],
                            "receiptId": lib["receipt"]},
            },
        }
        result = self.confirm(payload, route=("confirm",))
        self.assertEqual(result["confirmation"], "cfm-alias-shapes")
        self.assertEqual({item["entry"] for item in result["items"]},
                         {"exhibition", "library"})

    def test_http_batch_route_retry_and_error_mapping(self):
        self.record_ready("exhibition", "public")
        self.record_ready("library", "public")
        server = ReviewServer(self.desk, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin_port = server.server_port
        try:
            status, body = self._http_post(
                origin_port, "batch/confirm", self.payload("cfm-http"))
            self.assertEqual(status, 200, body)
            self.assertEqual(body["count"], 2)

            retry_status, retry_body = self._http_post(
                origin_port, "batch/confirm", self.payload("cfm-http"))
            self.assertEqual(retry_status, 200, retry_body)
            self.assertTrue(retry_body["replayed"])
            self.assertEqual(retry_body["batch"], body["batch"])

            bad_status, bad_body = self._http_post(
                origin_port, "batch/confirm",
                {"confirmation": "cfm-http-bad", "items": []})
            self.assertEqual(bad_status, 422)
            self.assertIn("error", bad_body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    @staticmethod
    def _http_post(port, route, payload):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request(
                "POST", "/api/" + route,
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
