import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts import import_courses, import_sessions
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
        self.sessions = self.root / "sessions.json"
        self.pdf = self.root / "test.pdf"
        self.courses.write_text(json_text([course().model_dump()]), encoding="utf-8")
        self.sessions.write_text("[]\n", encoding="utf-8")
        self.pdf.touch()

    def cli(self, module, *args):
        with patch("sys.argv", ["test", "--data-dir", str(self.root), *map(str, args)]):
            with contextlib.redirect_stdout(io.StringIO()):
                module.main()

    def test_syllabus_import_is_additive_and_existing_changes_need_review(self):
        start = self.sessions.read_bytes()
        new = course("DEF456", "Ny kurs")
        with patch.object(import_courses, "extract", return_value=[new]):
            self.cli(import_courses, self.pdf)
            self.assertEqual(len(json.loads(self.courses.read_bytes())), 1)
            self.cli(import_courses, self.pdf, "--apply")
        self.pdf.unlink()
        self.pdf = self.root / "next.pdf"
        self.pdf.touch()
        baseline = self.courses.read_bytes()
        with patch.object(import_courses, "extract", return_value=[course("DEF456", "Changed")]):
            self.cli(import_courses, self.pdf, "--apply")
        self.assertEqual(self.courses.read_bytes(), baseline)
        self.assertEqual(self.sessions.read_bytes(), start)

    def test_session_import_does_not_change_courses_or_manual_edits(self):
        course_source = self.courses.read_bytes()
        with patch.object(import_sessions, "extract", return_value=[session()]):
            self.cli(import_sessions, self.pdf, "--apply")
            original = self.sessions.read_bytes()
            self.cli(import_sessions, self.pdf, "--apply")
            self.assertEqual(self.sessions.read_bytes(), original)
            rows = json.loads(original)
            sid = rows[0]["session_id"]
            rows[0].update(ort="Vällinge", startdatum="2027-01-01")
            self.sessions.write_text(json_text(rows), encoding="utf-8")
            edited = self.sessions.read_bytes()
            self.cli(import_sessions, self.pdf, "--apply")
        self.assertEqual(self.sessions.read_bytes(), edited)
        self.assertEqual(self.courses.read_bytes(), course_source)
        self.pdf.unlink()
        self.pdf = self.root / "next.pdf"
        self.pdf.touch()
        with patch.object(import_sessions, "extract", return_value=[session(ar=2028, startdatum="2028-02-01", slutdatum="2028-02-02")]):
            self.cli(import_sessions, self.pdf, "--apply")
        self.assertEqual([r["session_id"] for r in json.loads(self.sessions.read_bytes())][:1], [sid])

    def test_schedule_only_course_created_on_apply_and_linked(self):
        event = session(raw_kurskod="UND424ISF45", kursbenamning="Skyddsvakt grundutbildning")
        with patch.object(import_sessions, "extract", return_value=[event]):
            self.cli(import_sessions, self.pdf)
            self.assertEqual(len(json.loads(self.courses.read_bytes())), 1)
            self.cli(import_sessions, self.pdf, "--apply")
            self.cli(import_sessions, self.pdf, "--apply")
        courses = json.loads(self.courses.read_bytes())
        self.assertEqual(len(courses), 2)
        self.assertFalse(courses[1]["har_kursplan"])
        saved, = json.loads(self.sessions.read_bytes())
        self.assertEqual(saved["canonical_kurskoder"], ["UND424ISF45"])
        self.assertNotIn("olosta_kurskoder", saved)

    def test_explicit_course_replacement_retains_identity_and_provenance(self):
        old = course(alternativa_kurskoder=["ABC 123"], kallor=["old.pdf"], faststallande_datum="2020-01-01")
        new = course("ABC 123", innehall="Reviderat innehåll", kallor=["new.pdf"], faststallande_datum="2025-01-01")
        preview, _ = import_courses.propose_courses([old], [new])
        self.assertEqual(preview, [old])
        result, _ = import_courses.propose_courses([old], [new], ["ABC123"])
        self.assertEqual(result[0].canonical_kurskod, "ABC123")
        self.assertEqual(result[0].alternativa_kurskoder, ["ABC 123"])
        self.assertEqual(result[0].kallor, ["new.pdf", "old.pdf"])
        self.assertEqual(result[0].innehall, "Reviderat innehåll")

    def test_course_matching_preserves_combined_and_unresolved_rows(self):
        courses = [course(), course("ÄBC 456", "Annan kurs", alternativa_kurskoder=["ÄBC456"])]
        combined = session(raw_kurskod="ABC123\nÄBC456", kursbenamning="Kombinerad")
        conflict = session(raw_kurskod="ABC123", kursbenamning="Annan kurs")
        rows, _ = import_sessions.propose_sessions([], [combined, conflict], courses)
        self.assertEqual(rows[0].canonical_kurskoder, ["ABC123", "ÄBC 456"])
        self.assertEqual(rows[1].canonical_kurskoder, [])
        self.assertTrue(rows[1].needs_human_review)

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

    def test_prune_checks_last_part_and_preserves_undated_sessions(self):
        old = session(session_id="old")
        unknown = session(session_id="unknown", delar=[SessionPart(vecka="706")])
        future_part = session(session_id="future", delar=[SessionPart(slutdatum="2027-02-02")])
        keep, report = import_sessions.prune([old, unknown, future_part], date(2027, 2, 1))
        self.assertEqual(keep, [unknown, future_part])
        self.assertEqual(report["remove"], ["old"])
        self.assertEqual(report["undated"], ["unknown"])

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

    def test_failed_import_or_stale_snapshot_leaves_file_intact(self):
        original = self.courses.read_bytes()
        with patch.object(import_courses, "extract", side_effect=ValueError("API error")):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.cli(import_courses, self.pdf, "--apply")
        self.assertEqual(self.courses.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "changed"):
            save_records(self.courses, [course("DEF456")], b"[]")
        self.assertEqual(self.courses.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()

