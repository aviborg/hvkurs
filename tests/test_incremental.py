import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.catalog.models import Course, Session
from scripts.importer.extract import extract_document, Records
from scripts.importer.incremental import Plan, units, schedule_rows
from scripts.importer.reconcile import prepare
from scripts.review.actions import apply_decisions
from scripts.retrieval.search import Knowledge, period_matches


CODE = "ABCGK1234567"
TEXT = ("# Chefskurser\n\n## Ledarkurs\n\nKurskod: ABCGK1234567\n\n"
        "### Kursens syfte\n\nEtt mål.\n\n### Övrigt\n\nÄldre text.")
ROW = Course(canonical_kurskod=CODE, kursbenamning="Ledarkurs", kursgrupp="Chefsutbildningar",
             syfte="Granskat mål", ovrigt="Äldre text.").model_dump()


def package():
    return dict(sha256="previous", units=units({1:TEXT}), items=[dict(kind="courses", page=1, candidate=ROW,
                decision=dict(action="accept", row=ROW))])


class Incremental(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = dict(courses=[ROW], sessions=[])
        self.history = [("a.pdf", package())]
        self.enterContext(patch.dict("os.environ", HVKURS_EMBED_MODEL="off"))

    def run_import(self, text):
        plan = Plan(self.root, self.base, self.history)
        with patch("scripts.importer.extract.pdf_markdown", return_value=text), \
             patch("scripts.importer.extract.forms_from_pdf", return_value={1:text}):
            return extract_document(self.root, Path("b.pdf"), "abc", [], plan=plan)

    @patch("scripts.importer.extract.ask", side_effect=AssertionError("unexpected AI"))
    def test_exact_uses_reviewed_fields_without_ai(self, ask):
        result = self.run_import(TEXT.replace("Ett mål", "Ett  mål"))
        self.assertEqual(result["courses"], [ROW])
        item = dict(kind="courses", candidate=ROW, matches=[CODE], flags={})
        Plan(self.root, self.base, self.history).annotate([item], result)
        self.assertEqual(item["decision"]["action"], "keep")
        result["reuse"][CODE]["reconstructed"] = True
        other = dict(kind="courses", candidate=ROW, matches=[CODE], flags={})
        Plan(self.root, self.base, self.history).annotate([other], result)
        self.assertNotIn("decision", other)
        self.assertTrue(other["flags"])

    @patch("scripts.importer.extract.ask")
    def test_short_patch_cannot_overwrite_other_fields(self, ask):
        ask.return_value = Records(courses=[Course.model_validate(dict(ROW,syfte="Fel",ovrigt="Ny text."))],
                                   sessions=[])
        result = self.run_import(TEXT.replace("Äldre text.", "Ny text."))
        self.assertEqual(result["courses"], [dict(ROW,ovrigt="Ny text.")])
        self.assertNotIn("Ett mål", ask.call_args.args[-1])

    def test_unsafe_reuse_falls_back_to_full_input(self):
        plan = Plan(self.root, self.base, self.history)
        for text in (TEXT.replace("Chefskurser","Vapenkurser"), TEXT.replace(CODE,"BBBB"),
                     TEXT.replace("Ledarkurs","Ledarkurs 2"), TEXT+"\n\n"+TEXT,
                     TEXT.replace("Äldre text.","")):
            self.assertEqual(plan.plan(text, {1:text})[0], text)
        for fresh in (True, False):
            if not fresh:
                self.history[0][1]["items"][0]["decision"] = {"action":"reject"}
            plan = Plan(self.root, self.base, self.history, fresh=fresh)
            self.assertEqual(plan.plan(TEXT,{1:TEXT})[0],TEXT)

    @patch("scripts.importer.extract.pdf_markdown", return_value=TEXT)
    @patch("scripts.importer.extract.forms_from_pdf", return_value={1:TEXT})
    @patch("scripts.importer.extract.ask", side_effect=AssertionError("unexpected AI"))
    def test_reuse_through_review_and_finish(self, ask, forms, markdown):
        from scripts.catalog.common import file_hash
        pdf = self.root / "example.pdf"
        pdf.write_bytes(b"fixture")
        package = prepare(self.root, pdf, file_hash(pdf), [" ".join(TEXT.replace("#", "").split())],
                          lambda *a, **k: None, self.base, history=self.history)
        item, = package["items"]
        self.assertTrue(item.get("reused"), item["flags"])
        self.assertEqual(package["usage"]["calls"], 0)
        self.assertEqual(apply_decisions(self.base, package)["courses"], [ROW])
        self.assertEqual(len(list(self.root.rglob("*.md"))), 2)

    def test_schedule_and_audience(self):
        text = ("| Kurs | Kurskod | Start | Slut | Region |\n| --- | --- | --- | --- | --- |\n"
                "| Ledarkurs | ABCGK1234567 | 2027-02-01 | 2027-02-04 | MR S |")
        row = Session(session_id="test",canonical_kurskod=CODE,canonical_kurskoder=[CODE],
                      raw_kurskod=CODE,kursbenamning="Ledarkurs",region="MR S",ar=2027,
                      startdatum="2027-02-01",slutdatum="2027-02-04",ansokningsstatus="unknown").model_dump()
        self.base["sessions"] = [row]
        p = self.history[0][1]
        p["schedule_rows"] = list(schedule_rows(text))
        p["items"].append(dict(kind="sessions",candidate=row,decision=dict(action="accept",row=row)))
        plan = Plan(self.root, self.base, self.history)
        self.assertEqual(plan.plan(text,{})[1]["session_reuse"], ["test"])
        self.assertIn("Ledarkurs",plan.plan(text.replace("MR S","MR V"),{})[0])
        earlier = dict(row,delar=[row],malgrupp="A")
        self.assertEqual(period_matches(dict(row,malgrupp="B"),[earlier]),[])
        self.assertEqual(period_matches(row,[earlier]),["test"])

    def test_knowledge_scope(self):
        k = Knowledge(self.root, self.base, self.history)
        results, = k.search([("courses","Ledarkurs",CODE)])
        self.assertTrue(any(r.get("document") == "a.pdf" for r in results))
        self.assertFalse(any("b.pdf" in str(r) for r in results))
