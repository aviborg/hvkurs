import unittest
from copy import deepcopy
from unittest.mock import patch

from scripts.publication.site import public_catalog
from scripts.catalog.models import Course
from scripts.catalog.references import Directory, PROGRESSION, REQUIRED, learn_edits
from scripts.review.actions import build_proposals, eligible, reconcile_catalog
from scripts.importer.extract import Suggestion, advise


def course(code, name):
    return Course(canonical_kurskod=code, kursbenamning=name, kursgrupp="Övrigt").model_dump()


def required(row, *refs):
    row[REQUIRED]["kurser"] = [{"typ": "OR", "alternativ": list(refs)}]


class ReferenceTest(unittest.TestCase):
    def test_conflicting_code_and_name_stay_visible(self):
        source = course("A", "Test")
        conflicting = {"kurskod": "B", "kursbenamning": "Annan kurs"}
        required(source, deepcopy(conflicting))
        directory = Directory([Course.model_validate(course("B", "Grundkurs")),
                               Course.model_validate(course("C", "Annan kurs"))], {})
        self.assertIn(REQUIRED, directory.resolve(source))
        self.assertEqual(source[REQUIRED]["kurser"][0]["alternativ"], [conflicting])

    def test_same_document_duplicates_cannot_be_bulk_approved(self):
        first = course("A1", "Testkurs")
        second = course("A2", "Testkurs")
        session = dict(session_id="", canonical_kurskod="A1", raw_kurskod="A1",
                       kursbenamning="Testkurs", ar=2026, region="MR M",
                       ansokningsstatus="unknown", startdatum="2026-03-01")
        proposals = build_proposals(
            {"courses": [first, second], "sessions": [session, dict(session, ort="Ort")]},
            {"courses": [], "sessions": []}, "a.pdf", ["Testkurs"])
        self.assertEqual(len(proposals), 4)
        self.assertFalse(any(eligible(p) for p in proposals))
        self.assertTrue(all("canonical_kurskod" in p["flags"] for p in proposals[:2]))
        self.assertTrue(all("startdatum" in p["flags"] for p in proposals[2:]))

    def test_only_field_in_question_is_flagged(self):
        first = course("A1", "Ledarskapskurs 1")
        second = course("A2", "Ledarskapskurs 2")
        required(second, {"kursbenamning": "Annan kurs"})
        second["review_note"] = "Kurskoder för de angivna förkunskapskurserna saknas i utdraget."
        proposals = build_proposals({"courses": [first, second], "sessions": []},
                                    {"courses": [first], "sessions": []}, "a.pdf",
                                    ["Ledarskapskurs 1", "Ledarskapskurs 2"])
        self.assertEqual(proposals[0]["flags"], {})
        self.assertEqual(proposals[1]["matches"], [])
        self.assertEqual(set(proposals[1]["flags"]), {REQUIRED})

    def test_reviewed_reference_resolves_but_conflicting_choices_stay_open(self):
        source = course("A", "Kurs A")
        required(source, {"kursbenamning": "ABC"})
        chosen = deepcopy(source)
        required(chosen, {"kurskod": "B"})
        item = {"kind": "courses", "candidate": source, "decision": {"action": "accept", "row": chosen}}
        memory = learn_edits([item], {})
        courses = [Course.model_validate(course(k, "Kurs " + k)) for k in ("B", "C")]
        linked = deepcopy(source)
        directory = Directory(courses, memory)
        self.assertFalse(directory.resolve(linked))
        self.assertEqual(linked[REQUIRED]["kurser"][0]["alternativ"], [{"kurskod":"B"}])
        self.assertIn("name:abc", directory.relevant(linked))
        required(chosen, {"kurskod": "C"})
        memory = learn_edits([item], memory)
        self.assertIn(REQUIRED, Directory(courses, memory).resolve(source))

    def test_unresolved_names_link_after_later_import_and_preview_follows_renames(self):
        source = course("A1", "Test")
        required(source, {"canonical_kurskod": "", "kursbenamning": "Grundkurs"}, {"kursbenamning": "Extern"})
        source[PROGRESSION] = [{"kursbenamning": "Grundkurs", "villkor": "Efter tre år"}]
        rows = {"courses": [source], "sessions": []}
        reconcile_catalog(rows, {})
        rows["courses"].append(course("B2", "Grundkurs"))
        reconcile_catalog(rows, {})
        self.assertEqual(source[PROGRESSION], [{"kurskod": "B2", "villkor": "Efter tre år"}])
        self.assertEqual(source[REQUIRED]["kurser"][0]["alternativ"], [{"kurskod": "B2"}, {"kursbenamning": "Extern"}])
        rows["courses"][1]["kursbenamning"] = "Nytt namn"
        data = public_catalog([Course.model_validate(c) for c in rows["courses"]], [])
        group = data["courses"][0]["forkunskaper"]["kurser"][0]
        self.assertEqual(group["typ"], "OR")
        self.assertEqual([r["kursbenamning"] for r in group["alternativ"]], ["Nytt namn", "Extern"])

    @patch("scripts.importer.extract.ask")
    def test_ai_receives_only_relevant_corrections(self, ask):
        from pathlib import Path
        row = course("A1", "Test")
        required(row, {"kursbenamning": "ABC"})
        memory = {"name:abc":["B1"], "name:def":["C1"]}
        ask.return_value = Suggestion(match=None, reason="Review", uncertain_fields=[REQUIRED])
        advise(Path("."), {"candidate": row}, {}, Directory([], memory).relevant(row))
        self.assertIn("name:abc", ask.call_args.args[-1])
        self.assertNotIn("name:def", ask.call_args.args[-1])
