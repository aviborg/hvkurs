import unittest
from copy import deepcopy
from unittest.mock import Mock

from scripts.catalog.checks import session_checks, suggested_years
from scripts.catalog.session_matching import link_courses
from scripts.catalog.models import Course, Session
from scripts.catalog.references import learn_edits, REQUIRED
from scripts.review.actions import apply_decisions, build_proposals
from scripts.importer.extract import ScheduleMatch
from scripts.catalog.session_links import course_title, matching_titles


def course(name, code="", **fields):
    return Course(kursbenamning=name, canonical_kurskod=code, kursgrupp="Övrigt", **fields)


def event(name, code=None, **fields):
    return Session(session_id="", canonical_kurskod="", kursbenamning=name, raw_kurskod=code,
                   ar=2026, region="MR M", ansokningsstatus="unknown", **fields)


def proposals(courses, sessions=(), prior=(), suggest=None):
    doc = dict(courses=[c.model_dump() for c in courses], sessions=[s.model_dump() for s in sessions])
    base = dict(courses=[c.model_dump() for c in prior], sessions=[])
    return build_proposals(doc, base, "test.pdf", [" ".join(c.kursbenamning for c in courses)],
                           match_schedule=suggest)


class DocumentReviewTest(unittest.TestCase):
    def test_schedule_reconciled_before_catalog(self):
        names = [
            ("Grundläggande soldatutbildning, GU-F", "GU-F", "UTPGK450GUF"),
            ("Kombattantutbildning (KombU)", "KombU", "UTPGK450KU02"),
            ("PB8 (personbil 8)", "GK PB8", "MAHGK5111102"),
            ("Gk tung släpkärra", "GK Tungt släp", "LOGGK8481089"),
            ("Tung lastbil automat (anpassad utbildning)", "Tung lastbil", "LOGGK8481080"),
        ]
        courses = [course(name) for name, _, _ in names]
        sessions = [event(short, code) for _, short, code in names]
        items = proposals(courses, sessions, [course("Fordon Förare PB8", "MAHGK5111102")])
        self.assertEqual([i["candidate"]["canonical_kurskod"] for i in items[:5]], [n[2] for n in names])
        self.assertTrue(all(i["schedule_evidence"] for i in items[:5]))
        self.assertEqual(items[2]["matches"], ["MAHGK5111102"])
        self.assertIn("canonical_kurskod", items[3]["flags"])
        self.assertFalse(any(c.canonical_kurskod for c in courses))

    def test_name_key_and_combined_levels(self):
        items = proposals([course("IK KSP", "IKKSP", raw_kurskoder=["IK KSP"]), course("Ledarutbildning 1 + 2")],
                          [event("IK KSP", "MAHFÖ2111555"), event("Ledarutbildning 1 + 2", "MAHGK2011230\nMAHFK2011181")],
                          [course("Ledarutbildning 1", "MAHGK2011230"), course("Ledarutbildning 2", "MAHFK2011181")])
        self.assertEqual(items[0]["candidate"]["canonical_kurskod"], "MAHFÖ2111555")
        self.assertEqual(items[1]["candidate"]["canonical_kurskod"], "MAHGK2011230 | MAHFK2011181")
        self.assertEqual(items[3]["candidate"]["canonical_kurskoder"], ["MAHGK2011230", "MAHFK2011181"])

    def test_conflicting_schedule_codes_never_overwrite(self):
        rows = [event("Fältkurs", code) for code in ("MAHGK9090001", "MAHGK9090002")]
        item = proposals([course("Fältkurs", "MAHGK9090003")], rows)[0]
        self.assertEqual(item["candidate"]["canonical_kurskod"], "MAHGK9090003")
        self.assertIn("Flera koder", item["flags"]["canonical_kurskod"])

    def test_ai_batch_is_bounded_to_supplied_ids_and_levels(self):
        suggest = Mock(return_value=[ScheduleMatch(index=0, code="MAHGK9090001"),
                                     ScheduleMatch(index=1, code="MAHGK9090002"),
                                     ScheduleMatch(index=2, code="MAHGK9090999")])
        items = proposals([course("Ledarskap"), course("Fältkurs 1"), course("Annan")],
                          [event("Led", "MAHGK9090001"), event("FK 2", "MAHGK9090002")], suggest=suggest)
        suggest.assert_called_once()
        self.assertEqual(items[0]["candidate"]["canonical_kurskod"], "MAHGK9090001")
        self.assertIn("AI-förslag", items[0]["flags"]["canonical_kurskod"])
        self.assertEqual(items[1]["candidate"]["canonical_kurskod"], "FÄLTKURS 1")
        self.assertEqual(items[2]["candidate"]["canonical_kurskod"], "ANNAN")

    def test_several_prerequisites_in_a_different_order(self):
        before = course("Exempel", "C").model_dump()
        def group(key, val):
            return dict(typ="AND", alternativ=[{key:val}])
        before[REQUIRED]["kurser"] = [group("kursbenamning", n) for n in ("IK1", "GKÖLAK")]
        after = deepcopy(before)
        after[REQUIRED]["kurser"] = [group("kurskod", n) for n in ("B", "A")]
        item = dict(kind="courses", candidate=before, decision=dict(action="accept", row=after))
        self.assertEqual(learn_edits([item], {}), {})
        memory = learn_edits([item], {}, [course("Instruktörskurs 1", "A").model_dump()])
        self.assertEqual(memory, {"name:ik1":["A"], "name:gkölak":["B"]})

    def test_session_memory_uses_unique_approved_links_only(self):
        row = event("Kurskort")
        approved = dict(row.model_dump(), canonical_kurskoder=["A"])
        item = dict(kind="sessions", candidate=row.model_dump(), decision=dict(action="accept", row=approved))
        memory = learn_edits([item], {})
        courses = [course("Lång benämning", "A"), course("Annan utbildning", "B")]
        link_courses(row, courses, memory)
        self.assertEqual(row.canonical_kurskoder, ["A"])
        approved["canonical_kurskoder"] = ["B"]
        link_courses(row, courses, learn_edits([item], memory))
        self.assertFalse(row.canonical_kurskoder)

    def test_quality_and_separate_review_notes(self):
        c = course("Exempel", har_kursplan=False, omfattning=dict(dagar=4),
                   innehall="Eleven tränar. Texten innehåller även en upprepad beskrivning av övningen.")
        row = proposals([c])[0]["candidate"]
        self.assertTrue(row["har_kursplan"])
        self.assertEqual(row["innehall"], "Eleven tränar.")
        self.assertIn("upprepad", row["review_note"])
        self.assertEqual(course_title("GU-F"), "GU-F")
        self.assertEqual(course_title("Gk tung släpkärra"), "GK tung släpkärra")
        self.assertEqual(matching_titles("TCCC CLS", [course("TCCC-CLS (Combat Life Saver)", "A")]), {"A"})
        self.assertFalse(matching_titles("Kurs 12", [course("Kurs 1 + 2", "A")]))

    def test_dates_and_breaks_are_flagged_without_guessing(self):
        session = event("Test", startdatum="2025-10-22", slutdatum="2025-10-25",
                        vecka="643", sista_ansokningsdag="2026-07-05", canonical_kurskoder=["A"])
        flags = {}
        session_checks(session, {"A":course("Test", "A", omfattning=dict(dagar=12, raw_text="6+6 dagar"))}, flags)
        self.assertTrue({"ar", "startdatum", "slutdatum", "sista_ansokningsdag", "delar"} <= flags.keys())
        self.assertEqual(session.delar, [])
        self.assertEqual(session.startdatum, "2025-10-22")
        self.assertEqual(suggested_years(session), dict(startdatum="2026-10-22", slutdatum="2026-10-25"))
        session.sista_ansokningsdag = None
        self.assertEqual(suggested_years(session), {})
        session.startdatum, session.slutdatum, session.vecka = "2026-10-24", "2020-11-01", "643-644"
        self.assertEqual(suggested_years(session)["slutdatum"], "2026-11-01")
        session.vecka = "643-645"
        self.assertEqual(suggested_years(session), {})

    def test_duplicates_by_name_or_code_in_one_document(self):
        for other in (course("Test", "B"), course("Annan", "A")):
            items = proposals([course("Test", "A"), other])
            self.assertEqual([item["category"] for item in items], ["duplicate", "duplicate"])

    def test_classification_and_keep(self):
        old = course("Test", "A", omfattning=dict(dagar=5))
        cases = [(course("Ny kurs", "Z"), "new"), (old, "unchanged"),
                 (old.model_copy(update={"syfte":"Mer"}), "update"),
                 (course("Test", "A", omfattning=dict(dagar=9)), "conflict"),
                 (course("Test", "X"), "duplicate")]
        for incoming, expected in cases:
            item, = proposals([incoming], prior=[old])
            self.assertEqual(item["category"], expected)
        item["decision"] = dict(action="keep", target="A")
        result = apply_decisions(dict(courses=[old.model_dump()], sessions=[]), dict(items=[item]))
        self.assertEqual(result["courses"], [old.model_dump()])
        self.assertEqual(result["learning"]["keep:test"], ["A"])
