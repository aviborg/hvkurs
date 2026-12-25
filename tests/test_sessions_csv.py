import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import sessions_csv, validate
from scripts.catalog import write_json
from scripts.models import Course, Session, SessionPart


class SessionsCSVTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "sessions.csv"
        self.courses = [Course(canonical_kurskod="ABC", alternativa_kurskoder=["OLD"],
                               kursbenamning="Testkurs", kursgrupp="Övrigt")]
        self.event = Session(
            session_id="s1", kursbenamning="Testkurs", canonical_kurskod="", region="MR M",
            raw_kurskod="OLD\nNEW", olosta_kurskoder=["NEW"], ansokningsstatus="unknown",
            ar=2027, startdatum="2027-01-02", slutdatum="2027-01-03",
            delar=[SessionPart(benamning="Teori", startdatum="2027-01-02", slutdatum="2027-01-03"),
                   SessionPart(benamning="Övning", startdatum="2027-02-01", slutdatum="2027-02-07",
                               vecka="705", datum_raw="ESO")],
        )
        self.snapshot = dict(courses=[self.courses[0].model_dump()], sessions=[self.event.model_dump()],
                             reviewed=["first"])
        self.catalog = self.root / "catalog.json"
        write_json(self.catalog, self.snapshot)

    def edit(self, **edits):
        with self.path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0].update(edits)
        with self.path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return rows[0]

    def run_cli(self, module, *args):
        with patch.object(module, "REVIEWED", self.catalog), patch("sys.argv", ["test", *map(str, args)]):
            with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(module.main())
        return json.loads(output.getvalue()) if output.getvalue() else None

    def test_completed_review_is_read_only(self):
        original = self.catalog.read_bytes()
        self.run_cli(sessions_csv, "export", self.path, "--reviewed")
        row = self.edit()
        self.assertEqual(row["slutdatum"], "2027-02-07")
        self.assertEqual(row["olosta_kurskoder"], "NEW")
        self.assertEqual(row["del_2_datum_raw"], "ESO")
        self.assertEqual(row["raw_kurskod"], "OLD\nNEW")
        self.assertEqual(sessions_csv.import_csv(self.path, [self.event]), ([self.event], {"updated": []}))
        report = self.run_cli(validate, "--reviewed")
        self.assertTrue(any("slutdatum differs" in w for w in report["warnings"]))
        with self.assertRaises(SystemExit):
            self.run_cli(sessions_csv, "import", self.path, "--reviewed", "--apply")
        with self.assertRaises(SystemExit):
            self.run_cli(validate, "--reviewed", "--report", self.catalog)
        self.assertEqual(self.catalog.read_bytes(), original)

    def test_week_checks_use_individual_parts(self):
        self.event.vecka = self.event.delar[0].vecka = "653"
        report = validate.check_catalog(self.courses, [self.event])
        self.assertFalse(any("kursvecka" in w for w in report["warnings"]))
        self.event.delar[1].vecka = "706"
        report = validate.check_catalog(self.courses, [self.event])
        self.assertTrue(any("Del 2" in w and "706" in w for w in report["warnings"]))

    def test_part_dates_aliases_and_pending_codes_preview_and_apply(self):
        for key in ("courses", "sessions"):
            write_json(self.root / f"{key}.json", self.snapshot[key])
        args = (self.path, "--data-dir", self.root)
        self.run_cli(sessions_csv, "export", *args)
        self.edit(kurskoder="old | OTHER", del_1_startdatum="2026-12-30",
                  del_2_slutdatum="2027-02-06", del_2_benamning="Praktik")
        report = self.run_cli(sessions_csv, "import", *args)
        data = self.root / "sessions.json"
        self.assertEqual(json.loads(data.read_bytes()), self.snapshot["sessions"])
        self.assertEqual(report["updated"][0]["fields"]["ar"]["to"], "2026")
        self.run_cli(sessions_csv, "import", *args, "--apply")
        row, = json.loads(data.read_bytes())
        self.assertEqual(row["canonical_kurskoder"], ["ABC"])
        self.assertEqual(row["canonical_kurskod"], "ABC")
        self.assertEqual(row["olosta_kurskoder"], ["OTHER", "NEW"])
        self.assertEqual(row["ar"], 2026)
        self.assertEqual(row["startdatum"], "2026-12-30")
        self.assertEqual(row["slutdatum"], "2027-02-06")
        self.assertEqual(row["delar"][1]["benamning"], "Praktik")
        self.assertEqual(row["delar"][1]["datum_raw"], "ESO")

    def test_protect_source_and_derived_dates(self):
        for field in ("raw_kurskod", "datum_raw", "ansokan_raw", "del_2_datum_raw", "slutdatum"):
            with self.subTest(field=field):
                self.path.unlink(missing_ok=True)
                sessions_csv.export_csv(self.path, [self.event])
                self.edit(**{field: "2027-02-09"})
                with self.assertRaisesRegex(ValueError, field):
                    sessions_csv.import_csv(self.path, [self.event])

    def test_mixed_rows_and_changed_parts(self):
        single = self.event.model_copy(update={"session_id": "s2", "delar": []})
        sessions_csv.export_csv(self.path, [single, self.event])
        self.edit(startdatum="2026-12-31")
        result, _ = sessions_csv.import_csv(self.path, [single, self.event])
        self.assertEqual(result[0].ar, 2026)
        self.assertEqual(result[0].delar, [])
        self.assertEqual(result[1], self.event)
        self.edit(del_1_vecka="704")
        with self.assertRaisesRegex(ValueError, "Add course parts"):
            sessions_csv.import_csv(self.path, [single, self.event])
        sessions_csv.export_csv(self.root / "other.csv", [self.event])
        self.path = self.root / "other.csv"
        self.edit(ort="Lund")
        self.event.delar[0].vecka = "704"
        with self.assertRaisesRegex(ValueError, "stale"):
            sessions_csv.import_csv(self.path, [self.event])
