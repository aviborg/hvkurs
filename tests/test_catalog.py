import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.session_matching import link_courses
from scripts.review import apply_decisions, build_proposals
from scripts.build_site import public_catalog
from scripts.catalog import application_status, json_text, save_records
from scripts.models import Course, Session, SessionPart
from scripts.sessions_csv import export_csv, import_csv
from scripts.validate import check_catalog


def course(code="ABC123", name="Testkurs", **changes):
    return Course(canonical_kurskod=code, kursbenamning=name, kursgrupp="Övrigt", **changes)


def session(**changes):
    fields = dict(
        session_id="", raw_kurskod="ABC123", canonical_kurskod="", kursbenamning="Testkurs",
        ar=2027, region="MR S", ansokningsstatus="unknown", startdatum="2027-01-03",
        slutdatum="2027-01-04", ort="Malmö", kallor=["test.pdf"],
    )
    fields.update(changes)
    return Session(**fields)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.courses = self.root / "courses.json"
        self.courses.write_text(json_text([course().model_dump()]), encoding="utf-8")

    def test_explicit_course_replacement_retains_identity_and_provenance(self):
        old = course(alternativa_kurskoder=["ABC 123"], kallor=["old.pdf"], faststallande_datum="2020-01-01")
        new = course("ABC 123", innehall="Reviderat innehåll", faststallande_datum="2025-01-01")
        base = dict(courses=[old.model_dump()], sessions=[])
        item, = build_proposals(dict(courses=[new.model_dump()], sessions=[]), base, "new.pdf", ["Testkurs"])
        self.assertEqual(base["courses"], [old.model_dump()])
        item["decision"] = dict(action="accept", row=item["candidate"], target="ABC123")
        result, = apply_decisions(base, {"items": [item]})["courses"]
        self.assertEqual(result["canonical_kurskod"], "ABC123")
        self.assertEqual(result["alternativa_kurskoder"], ["ABC 123"])
        self.assertEqual(result["kallor"], ["new.pdf", "old.pdf"])
        self.assertEqual(result["innehall"], "Reviderat innehåll")

    def test_course_matching_preserves_combined_and_unresolved_rows(self):
        courses = [course(), course("ÄBC 456", "Annan kurs", alternativa_kurskoder=["ÄBC456"])]
        combined = session(raw_kurskod="ABC123\nÄBC456", kursbenamning="Kombinerad")
        conflict = session(raw_kurskod="ABC123", kursbenamning="Annan kurs")
        link_courses(combined, courses)
        link_courses(conflict, courses)
        self.assertEqual(combined.canonical_kurskoder, ["ABC123", "ÄBC 456"])
        self.assertEqual(conflict.canonical_kurskoder, [])
        self.assertTrue(conflict.needs_human_review)

    def test_csv_round_trip_and_stale_edit(self):
        original = session(session_id="test", delar=[SessionPart(vecka="711")], ovrigt="Åäö,\ntext")
        path = self.root / "sessions.csv"
        export_csv(path, [original])
        self.assertEqual(import_csv(path, [original])[0], [original])
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            row = next(reader)
            fields = reader.fieldnames
        row["ort"] = "Lund"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fields)
            writer.writeheader()
            writer.writerow(row)
        updated = import_csv(path, [original])[0][0]
        self.assertEqual(updated.ort, "Lund")
        self.assertEqual(updated.delar, original.delar)
        self.assertEqual(updated.kallor, original.kallor)
        self.assertEqual(updated.ovrigt, original.ovrigt)
        with self.assertRaisesRegex(ValueError, "stale"):
            import_csv(path, [original.model_copy(update={"ort": "Umeå"})])

    def test_validation_and_deadlines(self):
        bad = session(session_id="test", canonical_kurskod="DEF456", canonical_kurskoder=["DEF456"])
        self.assertTrue(check_catalog([course()], [bad])["errors"])
        row = session(sista_ansokningsdag="2026-01-01", ansokningsstatus="open")
        self.assertEqual(application_status(row, date(2027, 1, 1)), "passed")

    def test_public_catalog_excludes_private_fields_and_retired_courses(self):
        active = course(kallor=["local.pdf"], review_note="Internal note")
        retired = course("DEF456", aktiv=False)
        public = session(session_id="public", canonical_kurskoder=["ABC123", "DEF456"],
                         kontakt_epost="internal@example.invalid", delar=[SessionPart(datum_raw="raw")])
        hidden = session(session_id="retired", canonical_kurskoder=["DEF456"])
        projection = public_catalog([active, retired], [public, hidden])
        self.assertEqual([row["canonical_kurskod"] for row in projection["courses"]], ["ABC123"])
        self.assertEqual([row["session_id"] for row in projection["sessions"]], ["public"])
        self.assertEqual(projection["sessions"][0]["canonical_kurskoder"], ["ABC123"])
        self.assertNotIn("datum_raw", projection["sessions"][0]["delar"][0])
        for value in ("local.pdf", "Internal note", "internal@example.invalid"):
            self.assertNotIn(value, json.dumps(projection))

    def test_stale_snapshot_leaves_file_intact(self):
        original = self.courses.read_bytes()
        with self.assertRaisesRegex(ValueError, "changed"):
            save_records(self.courses, [course("DEF456")], b"[]")
        self.assertEqual(self.courses.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
