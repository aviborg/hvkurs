import tempfile
import unittest
import pypdfium2 as pdfium
from pathlib import Path
from unittest.mock import patch

from scripts.catalog.common import write_json
from scripts.catalog.models import Course
from scripts.review.workspace import SQLiteReview
from scripts.publication.exchange import stage


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("scripts.importer.extract.ask", side_effect=RuntimeError("Offline test")))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "input").mkdir()
        (self.root / "data").mkdir()
        for name in ("courses", "sessions"):
            write_json(self.root / "data" / f"{name}.json", [])
        self.review = SQLiteReview(self.root)
        self.enterContext(patch("scripts.importer.reconcile.ask", side_effect=RuntimeError("Offline test")))
        self.extract = self.enterContext(patch("scripts.importer.reconcile.extract_document"))
        self.pages = patch("scripts.review.actions.page_text", return_value=["Kurskod A1 Testkurs"])
        self.pages.start()
        self.addCleanup(self.pages.stop)

    def document(self, name, code):
        pdf = self.root / "input" / name
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(250+len(name),300)
            doc.save(pdf)
        row = Course(canonical_kurskod=code, kursbenamning="Testkurs", kursgrupp="Övrigt")
        self.extract.return_value = dict(courses=[row.model_dump()],sessions=[],origin="fixture")
        self.review.select(self.review.state()["revision"],name=name,content=pdf.read_bytes())
        return pdf

    def change(self, action, **kwargs):
        self.review.change(dict(action=action, revision=self.review.state()["revision"], **kwargs))

    def test_empty_start_ignores_archives_public_files_and_input(self):
        root = self.root / "isolated"
        for name in (".review_old/catalog.json", ".cache_old/import-queue.json",
                     "reports_old/manifest.json", "data/courses.json","data/sessions.json"):
            write_json(root/name, {"invalid": "unused"})
        (root/"input").mkdir()
        (root/"input/new.pdf").write_bytes(b"not an upload")
        state = SQLiteReview(root,empty=True).state()
        self.assertEqual(state["queue"], [])
        self.assertIsNone(state["current"])
        self.assertEqual(state["catalog"]["courses"], [])
        self.assertFalse((root/".review/catalog.json").exists())
        self.assertEqual(SQLiteReview(root).state()["catalog"],state["catalog"])
        with self.assertRaisesRegex(ValueError,"left intact"):
            SQLiteReview(root,empty=True)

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
        self.document("first.pdf", "A1")
        document = self.extract.return_value
        document["courses"][0].update(review_note="kursgrupp: Osäker grupp", needs_human_review=True)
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
        with self.assertRaises(ValueError):
            self.document("next.pdf", "B2")
        item = first_state["package"]["items"][0]
        decision = dict(action="later", row={**item["candidate"], "syfte": "Reviewed"}, marks=["syfte"])
        self.change("save", id=item["id"], decision=decision)
        self.review = SQLiteReview(self.root)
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
        self.document("next.pdf","B2")
        self.change("prepare")
        state = self.review.state()
        self.assertEqual(state["catalog"]["courses"][0]["syfte"], "Reviewed")
        new = state["package"]["items"][0]
        self.assertEqual(new["matches"], ["A1"])
        self.change("save", id=new["id"], decision=dict(action="accept", target="A1", row=decision["row"]))
        self.change("finish")
        self.assertEqual(self.review.base()["courses"][0]["alternativa_kurskoder"], ["B2"])
        self.assertIsNone(self.review.state()["current"])
        folder = Path(stage(self.root)["directory"])
        self.assertIn("Reviewed", (folder / "courses.json").read_text())
