import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch

from scripts.catalog import write_json
from scripts.import_queue import file_hash, load_queue, next_item
from scripts.models import Course
from scripts.review import Review
from scripts.review_server import export


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("scripts.review_extract.ask", side_effect=RuntimeError("Offline test")))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "input").mkdir()
        (self.root / "data").mkdir()
        for name in ("courses", "sessions"):
            write_json(self.root / "data" / f"{name}.json", [])
        self.review = Review(self.root)
        self.pages = patch("scripts.review.page_text", return_value=["Kurskod A1 Testkurs"])
        self.pages.start()
        self.addCleanup(self.pages.stop)

    def document(self, name, code):
        pdf = self.root / "input" / name
        pdf.write_bytes(code.encode())
        row = Course(canonical_kurskod=code, kursbenamning="Testkurs", kursgrupp="Övrigt")
        write_json(self.root / ".cache/extractions" / f"{file_hash(pdf)}.json",
                   {"courses": [row.model_dump()], "sessions": [], "origin": "fixture"})
        return pdf

    def change(self, action, **kwargs):
        self.review.change(dict(action=action, revision=self.review.state()["revision"], **kwargs))

    def test_discovery_renames_removals_and_new_versions(self):
        path = self.document("brand new.PDF", "A1")
        key = next_item(self.root)["sha256"]
        self.change("prepare")
        renamed = path.rename(path.with_name("new name.pdf"))
        self.assertIsNotNone(self.review.state()["package"])
        self.document("another.pdf", "A1")
        self.assertEqual(len(load_queue(self.root)["documents"]), 1)
        renamed.unlink()
        self.document("another.pdf", "NEW")
        self.assertNotEqual(next_item(self.root)["sha256"], key)
        self.assertIsNone(self.review.state()["package"])
        (self.root / "input/another.pdf").unlink()
        self.assertIsNone(next_item(self.root))

    def test_bulk_acceptance_rejects_stale_or_already_reviewed_items(self):
        self.document("first.pdf", "A1")
        self.change("prepare")
        pid = self.review.state()["package"]["items"][0]["id"]
        with self.assertRaises(ValueError):
            self.change("bulk", ids=[pid, "not-a-proposal"])
        self.change("bulk", ids=[pid])
        with self.assertRaises(ValueError):
            self.change("bulk", ids=[pid])
        self.change("finish")
        self.document("another.pdf", "B2")
        self.change("prepare")
        match = self.review.state()["package"]["items"][0]
        with self.assertRaises(ValueError):
            self.change("bulk", ids=[match["id"]])

    def test_approval_clears_old_comments_but_keeps_manual_notes(self):
        pdf = self.document("first.pdf", "A1")
        cache = self.root / ".cache/extractions" / f"{file_hash(pdf)}.json"
        document = json.loads(cache.read_bytes())
        document["courses"][0].update(review_note="kursgrupp: Osäker grupp", needs_human_review=True)
        write_json(cache, document)
        self.change("prepare")
        item = self.review.state()["package"]["items"][0]
        self.assertEqual(set(item["flags"]), {"kursgrupp"})
        with self.assertRaises(ValueError):
            self.change("bulk", ids=[item["id"]])
        for note, expected in [(item["candidate"]["review_note"], None), ("Följ upp", "Följ upp")]:
            row = dict(item["candidate"], review_note=note)
            self.change("save", id=item["id"], decision=dict(action="accept", marks=[], row=row))
            saved = self.review.state()["package"]["items"][0]["decision"]["row"]
            self.assertEqual(saved["review_note"], expected)
            self.assertEqual(saved["needs_human_review"], bool(expected))

    def test_saved_decisions_gate_next_document_and_keep_reviewed_edits(self):
        first = self.document("one.pdf", "A1")
        self.change("prepare")
        first_state = self.review.state()
        self.document("next.pdf", "B2")
        item = first_state["package"]["items"][0]
        decision = dict(action="later", row={**item["candidate"], "syfte": "Reviewed"}, marks=["syfte"])
        self.change("save", id=item["id"], decision=decision)
        self.review = Review(self.root)
        saved = self.review.state()["package"]["items"][0]["decision"]
        self.assertEqual(saved, decision)
        with self.assertRaises(ValueError):
            self.change("finish")
        with self.assertRaises(ValueError):
            self.review.change({"action": "finish", "revision": first_state["revision"]})
        decision["action"] = "accept"
        self.change("save", id=item["id"], decision=decision)
        self.change("finish")
        first.unlink()
        self.change("prepare")
        state = self.review.state()
        self.assertEqual(state["catalog"]["courses"][0]["syfte"], "Reviewed")
        new = state["package"]["items"][0]
        self.assertEqual(new["matches"], ["A1"])
        self.change("save", id=new["id"], decision=dict(action="accept", target="A1", row=decision["row"]))
        self.change("finish")
        self.assertEqual(self.review.base()["courses"][0]["alternativa_kurskoder"], ["B2"])
        self.assertIsNone(next_item(self.root))
        export(self.review)
        self.assertIn("Reviewed", (self.root / "data/courses.json").read_text())
