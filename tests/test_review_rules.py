import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts.review.comparisons import Comparisons, conflicting_facts
from scripts.catalog.models import Course
from scripts.catalog.references import Directory, PROGRESSION, REQUIRED, learn_edits
from scripts.review.actions import build_proposals
from scripts.importer.extract import Suggestion
from scripts.catalog.rules import chapter_pages, past_date


def course(name="Testkurs", code="A1", **fields):
    return Course(kursbenamning=name, canonical_kurskod=code, kursgrupp="Övrigt", **fields)


def proposal(new, old=None, learning=None):
    base = dict(courses=[old.model_dump()] if old else [], sessions=[], learning=learning or {})
    document = dict(courses=[new.model_dump()], sessions=[])
    item, = build_proposals(document, base, "test.pdf", ["Testkurs Kurskod: A1"])
    return item, Comparisons(base, [item])


class ReviewRules(unittest.TestCase):
    def test_chapter_overrides_table_and_ends_at_next_heading(self):
        pages = ["Innehåll Ledarskapsutbildningar........12",
                 "2 Chefsutbildningar Testkurs Kurskod: A1 Kursgrupp: Ledarskap",
                 "3 Andra kursen Kurskod: A2", "4 Vapenkurser Ny kurs Kurskod: A3",
                 "5 Andra utbildningar", "6 Okändakurser Exempel Kurskod: A4"]
        self.assertEqual(chapter_pages(pages), {2:"Chefsutbildningar", 3:"Chefsutbildningar", 4:"Vapenutbildningar"})
        document = dict(courses=[course(review_note="kursgrupp: Tveksam.").model_dump()], sessions=[])
        item, = build_proposals(document, dict(courses=[], sessions=[]), "test.pdf", pages)
        self.assertEqual(item["candidate"]["kursgrupp"], "Chefsutbildningar")
        self.assertNotIn("kursgrupp", item["flags"])

    def test_approval_dates(self):
        key = "faststallande_datum"
        old = course(faststallande_datum="2020-03-02")
        new = course(faststallande_datum="2024-02-29 C Utb MHS H (FM2015-8163:16)",
                     review_note="faststallande_datum: Kontrollera.\nsyfte: Oklart.")
        item, comparisons = proposal(new, old)
        self.assertEqual(item["candidate"][key], "2024-02-29")
        self.assertEqual(set(item["flags"]), {"syfte"})
        self.assertFalse(comparisons.needed(item))
        for value in ["2023-02-29", "2999-01-01", date.today().isoformat(), "21-03-02"]:
            self.assertFalse(past_date(value))
            self.assertIn(key, proposal(course(faststallande_datum=value), old)[0]["flags"])
        short, _ = proposal(course(faststallande_datum="20-03-02 C Utb HvSS"), old)
        self.assertEqual(short["candidate"][key], "2020-03-02")
        self.assertNotIn(key, short["flags"])

    @patch("scripts.importer.extract.ask")
    def test_harmless_changes_are_not_conflicts_even_if_model_flags_them(self, ask):
        old = course(genomforande_skola="HvSS eller utbildningsgrupp.", faststallande_datum="2018-01-01")
        new = course(genomforande_skola="HvSS eller MR-grupp", faststallande_datum="2023-01-01")
        entry, comparisons = proposal(new, old)
        self.assertFalse(comparisons.needed(entry))
        fields = ["genomforande_skola", "faststallande_datum", "syfte"]
        ask.return_value = Suggestion(match="A1", reason="Kontrollera", uncertain_fields=fields, conflicting_fields=fields)
        entry["candidate"]["syfte"] = "Ny information"
        comparisons.compare(Path("."), entry, "A1", automatic=True)
        for key in ["conflicting_fields", "uncertain_fields"]:
            self.assertEqual(entry["advice"][key], ["syfte"])
        self.assertEqual(entry["candidate"]["genomforande_skola"], new.genomforande_skola)
        new.genomforande_skola = "Enbart MR-grupp"
        self.assertIn("genomforande_skola", conflicting_facts(new.model_dump(), old.model_dump()))

    def test_abbreviated_reference_is_scoped_to_reviewed_links(self):
        target = course("Kompanistridskurs", "B1")
        directory = Directory([target], {})
        old = course().model_dump()
        old[PROGRESSION] = [dict(kurskod="B1", villkor="Tidigare")]
        old[REQUIRED]["kurser"] = [dict(typ="AND", alternativ=[dict(kurskod="B1")])]
        new = deepcopy(old)
        new[PROGRESSION] = [dict(kursbenamning="Kompstri kursen", villkor="Nytt")]
        new[REQUIRED]["kurser"] = [dict(typ="OR", alternativ=[dict(kursbenamning="Kompstri kursen")])]
        self.assertIn(REQUIRED, directory.resolve(deepcopy(new)))
        ambiguous = Directory([target, course("Kompanistridsledningskurs", "C1")], {})
        self.assertIn(REQUIRED, ambiguous.resolve(deepcopy(new), old))
        self.assertFalse(directory.resolve(new, old))
        self.assertEqual(new[PROGRESSION], [dict(kurskod="B1", villkor="Nytt")])
        self.assertEqual(new[REQUIRED]["kurser"], [dict(typ="OR", alternativ=[dict(kurskod="B1")])])

    def test_identical_source_reuses_review_but_changes_survive(self):
        old = course().model_dump()
        old[REQUIRED].update(raw_text="GU eller GMU.\nUtbildningsgrupp.", ovriga_krav=["GU eller GMU"])
        new = deepcopy(old)
        new[REQUIRED].update(raw_text="GU eller GMU. MR-grupp.", ovriga_krav=[],
                             kurser=[dict(typ="AND", alternativ=[dict(kursbenamning="GU")])])
        directory = Directory([], {})
        changed = deepcopy(new)
        changed[REQUIRED]["raw_text"] = "GU och GMU."
        self.assertIn(REQUIRED, directory.resolve(changed, old))
        self.assertFalse(directory.resolve(new, old))
        self.assertEqual(new[REQUIRED], old[REQUIRED])

    def test_same_title_correction_only_for_the_reviewed_code(self):
        before, after = course("Testkursen"), course("Testkurs")
        memory = learn_edits([dict(kind="courses", candidate=before.model_dump(),
                                   decision=dict(action="accept", row=after.model_dump()))], {})
        self.assertEqual(proposal(before, after, memory)[0]["candidate"]["kursbenamning"], "Testkurs")
        other = course("Testkursen", "B2")
        self.assertEqual(proposal(other, after, memory)[0]["candidate"]["kursbenamning"], "Testkursen")
