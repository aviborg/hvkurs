import unittest
from copy import deepcopy
from unittest.mock import patch
from pathlib import Path

from scripts.import_courses import propose_courses
from scripts.import_sessions import related
from scripts.models import Course, Session
from scripts.references import Directory, REQUIRED
from scripts.review import apply_decisions, build_proposals, eligible
from scripts.review_extract import evidence, Suggestion, advise, recover_syllabuses, Records
from scripts.review_sessions import refresh_sessions
from scripts.review_notes import refresh_course_notes


def course(code="A1", name="Testkurs", **changes):
    return Course(canonical_kurskod=code, kursbenamning=name, kursgrupp="Övrigt", **changes)


def session(name="Testkurs", raw="A1", **changes):
    return Session(session_id="", canonical_kurskod="", kursbenamning=name, raw_kurskod=raw,
                   ar=2025, startdatum="2025-03-09", region="MR M", ansokningsstatus="unknown", **changes)


def proposals(courses, sessions, old=()):
    return build_proposals(
        {"courses": [c.model_dump() for c in courses], "sessions": [s.model_dump() for s in sessions]},
        {"courses": [c.model_dump() for c in old], "sessions": []}, "test.pdf",
        ["Testkurs Omfattning Fem dagar", "Kursnamn Kurskod Kursstart Vecka Testkurs A1 B2 250309"])


class CoverageTests(unittest.TestCase):
    def test_existing_draft_removes_only_resolved_warning(self):
        first = course("MAHGK119KB01", "Bataljonchefskurs 1")
        second = course("MAHFK2011218", "Bataljonchefskurs 2",
                        forkunskapskrav_strukturerad={"kurser": [{"typ": "AND", "alternativ": [
                            {"kurskod": first.canonical_kurskod}]}]},
                        review_note="Kod för Bataljonchefskurs 1 saknas i utdraget; kontrollera kursgrupp.")
        items = proposals([first, second], [])
        refresh_course_notes(items[1:])
        self.assertIn("saknas", items[1]["candidate"]["review_note"])
        refresh_course_notes(items)
        self.assertEqual(items[1]["candidate"]["review_note"], "kontrollera kursgrupp.")
        self.assertIn("kursgrupp", items[1]["flags"])
        self.assertNotIn(REQUIRED, items[1]["flags"])

    def test_spaced_code_keeps_source_and_links_session(self):
        raw = "MAHGK 4101701"
        for value in (raw, "", "MAHGK\u00a04101701"):
            syllabus, schedule = proposals([course(value, raw_kurskoder=[raw])], [session(raw=raw)])
            self.assertEqual(syllabus["candidate"]["canonical_kurskod"], "MAHGK4101701")
            self.assertEqual(syllabus["candidate"]["raw_kurskoder"], [raw])
            self.assertEqual(schedule["candidate"]["canonical_kurskoder"], ["MAHGK4101701"])
            self.assertEqual(schedule["candidate"]["raw_kurskod"], raw)
        self.assertEqual(proposals([course("KURS NAMN 1")], [])[0]["candidate"]["canonical_kurskod"], "KURS NAMN 1")

    @patch("scripts.review_extract.ask")
    def test_missing_level_retries_only_its_pages(self, ask):
        pages = ["Kurskod: Kursbenämning: MAHGK119KB01 Bataljonchefskurs 1 Kursgrupp: Chef",
                 "Fortsättning med kurslitteratur",
                 "Kurskod: Kursbenämning: MAHFK2011218 Bataljonchefskurs 2 Kursgrupp: Chef"]
        second = course("MAHFK2011218", "Bataljonchefskurs 2")
        document = {"courses": [second.model_dump()]}
        first = course("MAHGK119KB01", "Bataljonchefskurs 1", syfte="Mål")
        ask.return_value = Records(courses=[first, second], sessions=[])
        for _ in range(2):
            recover_syllabuses(document, pages, Path("."), "test.pdf", retry=True)
        ask.assert_called_once()
        self.assertIn(pages[1], ask.call_args.args[-1])
        self.assertNotIn(pages[2], ask.call_args.args[-1])
        self.assertEqual(len(document["courses"]), 2)
        self.assertEqual(document["courses"][1]["syfte"], "Mål")
        self.assertTrue(document["courses"][1]["needs_human_review"])

    @patch("scripts.review_extract.ask")
    def test_cache_gap_is_visible_without_an_api_call(self, ask):
        pages = ["Kurskod: Kursbenämning: MAHGK 4101701 Skarpskytt PSG90 Hv Kursgrupp: Funktion "
                 "Kursinnehåll och undervisningsformer: Övningar Urval Skyttar",
                 "Kursens syfte och lärandemål: Färdighet"]
        document = {"courses": []}
        recover_syllabuses(document, pages, Path("."), "test.pdf", retry=False)
        ask.assert_not_called()
        candidate, = document["courses"]
        self.assertEqual(candidate["canonical_kurskod"], "MAHGK4101701")
        self.assertEqual(candidate["raw_kurskoder"], ["MAHGK 4101701"])
        self.assertEqual(candidate["innehall"], "Övningar")
        self.assertEqual(candidate["syfte"], "Färdighet")
        self.assertTrue(candidate["needs_human_review"])


class MergeTests(unittest.TestCase):
    def test_missing_fields_have_sources_and_can_be_explicitly_removed(self):
        old = course(kallor=["old.pdf"], kurslitteratur=["Titel"], faststallande_datum="2021-01-02",
                     syfte="Äldre", examination="Prov", omfattning={"dagar": 2})
        incoming = course(syfte="Ny", kallor=["new.pdf"], examination="Nytt prov")
        base = {"courses": [old.model_dump()], "sessions": []}
        item = proposals([incoming], [], [old])[0]
        decision = {"action": "accept", "target": "A1", "row": dict(item["candidate"], examination=None)}
        item["decision"] = decision
        rows = apply_decisions(base, {"items": [item]})
        merged = rows["courses"][0]
        self.assertEqual(merged["kurslitteratur"], ["Titel"])
        self.assertEqual(merged["faststallande_datum"], "2021-01-02")
        self.assertEqual(merged["omfattning"]["dagar"], 2)
        self.assertIsNone(merged["examination"])
        self.assertEqual(merged["syfte"], "Ny")
        self.assertEqual(rows["retained"]["A1"]["kurslitteratur"], ["old.pdf"])
        decision["cleared"] = ["kurslitteratur"]
        again = apply_decisions(rows, {"items": [item]})
        self.assertEqual(again["courses"][0]["kurslitteratur"], [])
        self.assertEqual(again["retained"]["A1"]["faststallande_datum"], ["old.pdf"])
        self.assertNotIn("kurslitteratur", again["retained"]["A1"])
        self.assertEqual(base["courses"][0], old.model_dump())
        direct, _ = propose_courses([old], [incoming], ["A1"])
        self.assertEqual(direct[0].kurslitteratur, ["Titel"])

    def test_empty_structured_requirements_retained_but_new_rules_replace_as_a_unit(self):
        old = course(forkunskapskrav_strukturerad={"ovriga_krav": ["Äldre krav"]})
        for incoming, expected in [(course(), ["Äldre krav"]),
                                   (course(forkunskapskrav_strukturerad={"ovriga_krav": ["Nytt"]}), ["Nytt"])]:
            item = proposals([incoming], [], [old])[0]
            item["decision"] = dict(action="accept", target="A1", row=item["candidate"])
            merged = apply_decisions({"courses": [old.model_dump()], "sessions": []}, {"items": [item]})
            self.assertEqual(merged["courses"][0][REQUIRED]["ovriga_krav"], expected)


class ReviewQualityTests(unittest.TestCase):
    def test_page_matching_distinguishes_description_from_table_and_contents(self):
        pages = ["Innehåll Testkurs ........ 2 Annan ........ 3",
                 "Testkurs Omfattning fem dagar Målgrupp alla Syfte övning",
                 "Kursnamn Kurskod Kursstart Vecka Testkurs A1 B2 250309"]
        self.assertEqual(evidence(pages, course().model_dump())["page"], 2)
        self.assertEqual(evidence(pages, session(raw="A1\nB2").model_dump())["page"], 3)
        self.assertEqual(evidence(pages, course("Q99", "Okänd").model_dump()), {})

    def test_cached_advice_is_cleaned_and_date_warnings_preserved(self):
        note = ("Deze sessie volgens de master_directory. De sessie omvat ook een cursus. "
                "Slutdatum saknas i källan.")
        old = session(review_note=note, needs_human_review=True)
        item = proposals([], [old], [course()])[0]
        self.assertEqual(item["candidate"]["review_note"], "Slutdatum saknas i källan.")
        self.assertEqual(set(item["flags"]), {"slutdatum"})
        self.assertEqual(old.review_note, note)
        stale = session(review_note="Kod inte upptagen i master_directory.", needs_human_review=True)
        self.assertTrue(eligible(proposals([], [stale], [course()])[0]))
        unknown = proposals([], [stale])[0]
        self.assertIn("canonical_kurskoder", unknown["flags"])
        self.assertNotIn("master", unknown["candidate"]["review_note"])

    @patch("scripts.review_extract.ask")
    def test_foreign_advice_falls_back_to_swedish(self, ask):
        ask.return_value = Suggestion(match=None, reason="Deze cursus is onbekend.", uncertain_fields=[])
        result = advise(Path("."), {"candidate": course().model_dump()}, {}, {})
        self.assertIn("svenska", result["reason"])

    def test_propagation_is_reversible_and_respects_saved_edits(self):
        items = proposals([course()], [session(), session(ort="Hemma")])
        original = deepcopy(items[2]["candidate"])
        items[2]["decision"] = dict(action="later", row=dict(original, canonical_kurskoder=["MANUAL"]))
        base = {"courses": [], "sessions": []}
        items[0]["decision"] = dict(action="accept", row=course("B2").model_dump())
        refresh_sessions(items, base)
        self.assertEqual(items[1]["candidate"]["canonical_kurskoder"], ["B2"])
        self.assertEqual(items[2]["candidate"], original)
        self.assertEqual(items[2]["decision"]["row"]["canonical_kurskoder"], ["MANUAL"])
        items[0]["decision"] = dict(action="reject")
        refresh_sessions(items, base)
        self.assertEqual(items[1]["candidate"]["canonical_kurskoder"], [])
        self.assertIn("canonical_kurskoder", items[1]["flags"])

    def test_combined_approval_fills_missing_codes_and_removes_duplicate_warning(self):
        combined = course("A1", "Testkurs 1 + 2", raw_kurskoder=["A1", "B2"])
        items = proposals([combined], [session("Testkurs 1 + 2", "A1\nB2"), session()], [course()])
        items[0]["decision"] = dict(action="accept", row=dict(items[0]["candidate"], canonical_kurskod="A1 | B2"))
        refresh_sessions(items, {"courses": [course().model_dump()], "sessions": []})
        self.assertEqual(items[1]["candidate"]["canonical_kurskoder"], ["A1", "B2"])
        self.assertEqual(items[1]["flags"], {})
        self.assertEqual(items[2]["flags"], {})
        self.assertTrue(related(session(canonical_kurskoder=["A1"]), session(canonical_kurskoder=["A1"])))

    def test_numbered_prerequisites_use_reviewed_names_and_preserve_alternatives(self):
        directory = Directory([course("A1", "Testkurs 1"), course("B2", "Testkurs 2"),
                               course("C3 | D4", "TK 1 + 2")], {"name:tk1": ["A1"]})
        for text, mode, expected in [("TK 1", "AND", ["A1"]), ("Testkurs 1–2", "AND", ["A1", "B2"]),
                                     ("TK 1 + 2", "AND", ["A1", "B2"]), ("TK 1 eller 2", "OR", ["C3"]),
                                     ("TK 1–3", "AND", ["C3"]), ("TK 1 (C3)", "AND", ["C3"])]:
            with self.subTest(text=text):
                row = course().model_dump()
                row[REQUIRED].update(raw_text=text, kurser=[{"typ": mode, "alternativ": [{"kurskod": "C3"}]}])
                directory.numbered_prerequisite(row)
                self.assertEqual(row[REQUIRED]["kurser"][0]["alternativ"], [{"kurskod": c} for c in expected])
