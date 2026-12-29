import json
import unittest
from datetime import date

from scripts.catalog.session_matching import link_courses
from scripts.review.actions import apply_decisions, build_proposals
from scripts.publication.site import public_catalog
from scripts.catalog.common import application_status
from scripts.catalog.models import Course, Session, SessionPart
from scripts.catalog.validation import check_catalog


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

if __name__ == "__main__":
    unittest.main()
