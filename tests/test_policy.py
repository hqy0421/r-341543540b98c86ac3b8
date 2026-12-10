import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from catalog.bundle import load_bundle
from catalog.fields import InputError, fingerprint
from catalog.graph import expand_entry
from policy.profiles import load_profiles, parse_profile
from release.packet import build_review_archive, verify_archive
from review.plan import PlanBook

SAMPLE = Path(__file__).resolve().parents[1] / "sample"


class PolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = SAMPLE.parent / "build"
        temporary.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(dir=temporary)
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / "catalog"
        shutil.copytree(SAMPLE, self.root)

    def book(self):
        return PlanBook(load_bundle(self.root), load_profiles(self.root))

    def modify(self, change):
        path = self.root / "build.json"
        manifest = json.loads(path.read_text())
        change(manifest)
        path.write_text(json.dumps(manifest))

    def test_catalog_and_content_identity(self):
        bundle = self.book().bundle
        self.assertEqual(set(bundle.entries), {"exhibition", "library"})
        self.assertTrue(bundle.assets["reserved"].placeholder)
        self.assertEqual(bundle.assets["cover"].mime, "image/png")
        path = self.root / "assets" / "base.css"
        path.write_bytes(path.read_bytes() + b"\n")
        self.assertNotEqual(bundle.stamp, self.book().bundle.stamp)

    def test_unknown_dependency_rejected(self):
        self.modify(lambda doc: doc["assets"][0]["depends"].append("unknown"))
        with self.assertRaisesRegex(InputError, "unknown dependency"):
            self.book()

    def test_cycle_rejected(self):
        self.modify(lambda doc: doc["assets"][0]["depends"].append("room-script"))
        with self.assertRaisesRegex(InputError, "circular resource"):
            self.book()

    def test_shared_claims(self):
        bundle = self.book().bundle
        requirements = expand_entry(bundle, bundle.entry("exhibition"))
        base = requirements["base"]
        self.assertEqual(base.parents, ("gallery-style", "room-script"))
        self.assertEqual(base.required_by, ("gallery-style", "room-script"))

    def test_scoped_public_selection(self):
        plan = self.book().get("exhibition", "public")
        self.assertEqual(set(plan.members), {
            "base", "room-script", "gallery-style", "cover", "painting-labels", "notes"
        })
        self.assertEqual(set(plan.required_proof), {"base", "room-script", "gallery-style",
                                                    "cover", "notes"})
        self.assertEqual(set(plan.kinds), {"script", "style", "image", "data"})
        self.assertEqual(plan.blockers, ())
        with self.assertRaises(InputError):
            plan.asset("reserved")
        with self.assertRaises(InputError):
            plan.asset("study")

    def test_gallery_profile_holds_required_detail(self):
        plan = self.book().get("exhibition", "gallery")
        self.assertEqual(plan.blockers, ("notes",))
        self.assertNotIn("notes", plan.members)
        self.assertIn("painting-labels", plan.required_proof)

    def test_optional_omission_keeps_other_roots(self):
        plan = self.book().get("exhibition", "quiet")
        self.assertNotIn("painting-labels", plan.members)
        self.assertIn("notes", plan.members)
        self.assertEqual(plan.blockers, ())

    def test_unavailable_dependency_masks_parent(self):
        def modify(doc):
            doc["assets"][1]["depends"].append("reserved")
        self.modify(modify)
        plan = self.book().get("exhibition", "public")
        self.assertIn("room-script", plan.blockers)
        self.assertNotIn("room-script", plan.members)
        self.assertIn("base", plan.members)
        row = next(r for r in plan.resource_table() if r["id"] == "room-script")
        self.assertEqual(row["causes"][0]["asset"], "reserved")

    def test_duplicate_declared_selector_rejected(self):
        profile = self.book().profiles["public"].descriptor()
        del profile["stamp"]
        duplicate = copy.copy(profile["rules"][0])
        duplicate["id"] = "another-rule"
        profile["rules"].append(duplicate)
        with self.assertRaises(InputError):
            parse_profile(profile, "example")

    def test_comparison_and_build(self):
        book = self.book()
        diff = book.compare("exhibition", "public", "gallery")
        notes = next(row for row in diff["changes"] if row["id"] == "notes")
        self.assertTrue(notes["wasServed"])
        self.assertFalse(notes["nowServed"])
        archive, summary = build_review_archive(book)
        again, _ = build_review_archive(book)
        self.assertEqual(again, archive)
        result = verify_archive(archive)
        self.assertEqual(result["plans"], 6)
        self.assertEqual(result["build"], book.bundle.stamp)
        self.assertGreater(result["resourceCopies"], 10)


if __name__ == "__main__":
    unittest.main()
