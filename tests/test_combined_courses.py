import unittest
from copy import deepcopy

from scripts.publication.site import public_catalog
from scripts.catalog.common import course_codes
from scripts.catalog.session_matching import link_courses
from scripts.catalog.models import Course, Session
from scripts.review.actions import apply_decisions, build_proposals, normalize_decision
from scripts.catalog.validation import check_catalog


def syllabus(code, name, **kwargs):
    return Course(canonical_kurskod=code, kursbenamning=name, kursgrupp="Övrigt", **kwargs)


def event(raw):
    return Session(session_id="test", canonical_kurskod="", raw_kurskod=raw,
                   kursbenamning="Ledarskap 1 + 2", region="MR M", ar=2027, ansokningsstatus="unknown")


class CombinedCoursesTest(unittest.TestCase):
    def setUp(self):
        self.parts = [syllabus("A1", "Ledarskap 1"), syllabus("B2", "Ledarskap 2")]
        self.combined = syllabus("A1 | B2", "Ledarskap 1 + 2", raw_kurskoder=["A1", "B2"])

    def test_numbered_session_aliases_follow_markers_not_pdf_order(self):
        courses = [syllabus("MAHGK9090001", "Ledarskap 1"), syllabus("MAHFK2011553", "Ledarskap 2")]
        row = event("ÄMPFK726V111\nÄMPGK726V110")
        original = row.raw_kurskod
        aliases = link_courses(row, courses)
        self.assertEqual(aliases, {"ÄMPGK726V110":"MAHGK9090001", "ÄMPFK726V111":"MAHFK2011553"})
        self.assertEqual(row.canonical_kurskoder, ["MAHFK2011553", "MAHGK9090001"])
        self.assertEqual(row.raw_kurskod, original)
        self.assertFalse(any(c.alternativa_kurskoder for c in courses))
        courses[0].alternativa_kurskoder = ["ÄMPGK726V110"]
        self.assertEqual(link_courses(row, courses), {"ÄMPFK726V111":"MAHFK2011553"})

    def test_ambiguous_combined_aliases_are_not_proposed(self):
        courses = [syllabus("MAHGK9090001", "Ledarskap 1"), syllabus("MAHFK2011553", "Ledarskap 2")]
        for raw in ("ÄMPFK726V111, ÄMPFK726V111", "ÄMPFK726V111\nÄMPFK726V112", "ÄMPGK726V110"):
            self.assertFalse(link_courses(event(raw), courses))
        raw = "ÄMPGK726V110\nÄMPFK726V111"
        self.assertFalse(link_courses(event(raw), courses + [syllabus("BBBGK9090001", "Ledarskap 1")]))
        courses[0].alternativa_kurskoder = ["ÄMPFK726V111"]
        self.assertFalse(link_courses(event(raw), courses))

    def test_edit_cached_proposal_does_not_replace_first_part_or_teach_an_alias(self):
        before = self.combined.model_dump()
        before["canonical_kurskod"] = "A1"
        decision = dict(action="accept", row=dict(before, canonical_kurskod=" a1|b2 "), target="A1")
        base = {"courses": [c.model_dump() for c in self.parts], "sessions": []}
        package = {"items": [dict(kind="courses", candidate=before, decision=decision)]}
        result = apply_decisions(base, package)
        self.assertEqual(result["courses"], [*base["courses"], self.combined.model_dump()])
        self.assertEqual(result["learning"], {})
        self.assertFalse(check_catalog([*self.parts, self.combined], [])["warnings"])

    def test_combination_uses_existing_key_when_reversed_and_requires_comparison(self):
        existing = [self.combined.model_dump()]
        decision = dict(row=dict(existing[0], canonical_kurskod="B2 | A1"), target="A1")
        with self.assertRaises(ValueError):
            normalize_decision("courses", decision, existing)
        decision["target"] = "A1 | B2"
        normalize_decision("courses", decision, existing)
        self.assertEqual(decision["row"]["canonical_kurskod"], "A1 | B2")

    def test_subsequent_cached_import_compares_with_combination_only(self):
        base = {"courses": [c.model_dump() for c in [*self.parts, self.combined]], "sessions": []}
        incoming = dict(self.combined.model_dump(), canonical_kurskod="A1")
        proposals = build_proposals({"courses": [incoming], "sessions": []}, base,
                                    "next.pdf", ["Ledarskap 1 + 2"])
        self.assertEqual(proposals[0]["matches"], ["A1 | B2"])
        self.assertEqual(proposals[0]["candidate"]["canonical_kurskod"], "A1 | B2")

    def test_component_cannot_be_its_own_alias(self):
        existing = [dict(self.parts[0].model_dump(), alternativa_kurskoder=["OLD1"])]
        decision = dict(row=dict(self.combined.model_dump(), canonical_kurskod="A1 | OLD1"))
        with self.assertRaises(ValueError):
            normalize_decision("courses", decision, existing)

    def test_invalid_combinations(self):
        for value in ("A1 |", "| B2", "A1||B2", "A1 | a1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                course_codes(value)
        self.assertEqual(course_codes(" abc 12 | ö4 "), ["ABC 12", "Ö4"])
        duplicate = self.combined.model_copy(update={"canonical_kurskod": "B2 | A1"})
        self.assertTrue(check_catalog([self.combined, duplicate], [])["errors"])

    def test_combined_sessions_link_both_parts_and_the_correct_syllabus(self):
        courses = [*self.parts, self.combined]
        for raw in ("A1\nB2", "B2 | A1", None):
            session = event(raw)
            link_courses(session, courses)
            self.assertEqual(set(session.canonical_kurskoder), {"A1", "B2"})
            self.assertFalse(check_catalog(courses, [session])["errors"])
            preview = public_catalog(courses, [session])
            self.assertEqual(preview["courses"][-1]["delkurser"], ["A1", "B2"])
            self.assertEqual(preview["sessions"][0]["kombinerad_kurskod"], "A1 | B2")
        single = deepcopy(session)
        single.canonical_kurskoder = ["A1"]
        self.assertNotIn("kombinerad_kurskod", public_catalog(courses, [single])["sessions"][0])

    def test_session_editor_keeps_codes_separate_even_without_individual_syllabi(self):
        decision = {"row": event(None).model_dump()}
        decision["row"]["canonical_kurskoder"] = ["a1 | b2"]
        normalize_decision("sessions", decision, [])
        session = Session.model_validate(decision["row"])
        self.assertEqual(session.canonical_kurskoder, ["A1", "B2"])
        self.assertEqual(session.canonical_kurskod, "A1")
        self.assertFalse(check_catalog([self.combined], [session])["errors"])
        self.assertEqual(public_catalog([self.combined], [session])["sessions"][0]["kombinerad_kurskod"], "A1 | B2")
