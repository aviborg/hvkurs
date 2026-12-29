import unittest
from copy import deepcopy

from scripts.catalog.audiences import audience_codes
from scripts.publication.site import public_catalog
from scripts.catalog.models import Course, Session
from scripts.review.actions import apply_decisions, build_proposals
from scripts.review.sessions import refresh_pending_combinations
from scripts.catalog.validation import check_catalog


NAME = "GK2 DNBI Krigssjukvård"
MEDIC = "GK2-FÖM 424L0036"
LICENSED = "GK2-FÖM 524L0037"
PRINTED = f"{MEDIC} (sjv)\n{LICENSED} (leg.ssk/läkare)"
ROLES = {MEDIC: "Sjukvårdare", LICENSED: "Legitimerad sjuksköterska/läkare"}
EMPTY = {"courses": [], "sessions": []}


def proposals(base=EMPTY):
    source = Session(session_id="", canonical_kurskod=MEDIC, canonical_kurskoder=[MEDIC, LICENSED],
                     raw_kurskod=PRINTED, kursbenamning=NAME, region="RHS", ort="Boden", ar=2027,
                     ansokningsstatus="open", sista_ansokningsdag="2026-12-11",
                     ovrigt="I samverkan med SAAB", needs_human_review=True,
                     review_note="canonical_kurskod: Två kurskoder anges gemensamt.")
    rows = [dict(source.model_dump(), startdatum=f"2027-{month}-23", slutdatum=f"2027-{month}-31")
            for month in ("01", "03")]
    return build_proposals(dict(courses=[], sessions=rows), base, "test.pdf", [NAME])


class AudienceTest(unittest.TestCase):
    def test_only_split_unambiguous_roles(self):
        self.assertEqual(audience_codes(PRINTED.replace("\n", r"\n").replace("leg.ssk", "leg. ssk")), ROLES)
        self.assertEqual(audience_codes("ABC123 (gruppchef) | DEF456 (förare)"),
                         {"ABC123": "Gruppchef", "DEF456": "Förare"})
        for raw in ("A1 (del 1) B2 (del 2)", "A1 (sjv) B2 (sjv)", "A1 (sjv) B2", PRINTED + " C3",
                    "A1 (sjv) A1 (läkare)", "A1 | B2"):
            self.assertFalse(audience_codes(raw))

    def test_separate_proposals_courses_and_public_links(self):
        items = proposals()
        self.assertEqual(len(items), 4)
        self.assertEqual(len({i["candidate"]["session_id"] for i in items}), 4)
        for entry in items:
            row = entry["candidate"]
            code = entry["audience"]["code"]
            self.assertEqual(row["malgrupp"], ROLES[code])
            self.assertEqual(row["raw_kurskod"], PRINTED)
            self.assertEqual(row["olosta_kurskoder"], [code])
            self.assertEqual(row["ovrigt"], "I samverkan med SAAB")
            self.assertEqual(row["sista_ansokningsdag"], "2026-12-11")
            self.assertIsNone(row["review_note"])
            self.assertNotIn("canonical_kurskoder", entry["flags"])
            self.assertNotIn("startdatum", entry["flags"])
            entry["decision"] = dict(action="accept", row=row)
        result = apply_decisions(EMPTY, dict(items=items))
        courses = [Course.model_validate(c) for c in result["courses"]]
        sessions = [Session.model_validate(s) for s in result["sessions"]]
        self.assertEqual(check_catalog(courses, sessions)["errors"], [])
        self.assertEqual([c.canonical_kurskod for c in courses], list(ROLES))
        self.assertFalse(any(c.alternativa_kurskoder for c in courses))
        self.assertEqual([s.canonical_kurskoder for s in sessions], [[MEDIC], [LICENSED]] * 2)
        public = public_catalog(courses, sessions)
        for row in public["sessions"] + public["courses"]:
            code = row.get("canonical_kurskod") or row["canonical_kurskoder"][0]
            self.assertEqual(row["malgrupp"], ROLES[code])
            self.assertEqual(row["malgruppsalternativ"], {k:v for k,v in ROLES.items() if k != code})
            self.assertNotIn("raw_kurskod", row)
        for entry in proposals(result):
            self.assertEqual(entry["matches"], [entry["candidate"]["session_id"]])
        courses[1].aktiv = False
        self.assertNotIn("malgruppsalternativ", public_catalog(courses, sessions)["courses"][0])

    def test_same_title_does_not_turn_other_audience_into_alias(self):
        existing = Course(canonical_kurskod=MEDIC, kursbenamning=NAME, kursgrupp="Sjukvårdsutbildningar")
        base = dict(courses=[existing.model_dump()], sessions=[])
        first, second = proposals(base)[:2]
        self.assertEqual(first["candidate"]["canonical_kurskoder"], [MEDIC])
        self.assertEqual(second["candidate"]["olosta_kurskoder"], [LICENSED])
        first["decision"] = dict(action="reject")
        second["decision"] = dict(action="accept", row=second["candidate"])
        result = apply_decisions(base, dict(items=[first, second]))
        self.assertEqual(result["courses"][0], existing.model_dump())
        self.assertEqual(result["sessions"][0]["canonical_kurskoder"], [LICENSED])

    def test_old_undecided_draft_is_projected_once_and_decisions_are_untouched(self):
        old = proposals()[0]
        old.pop("audience")
        old["candidate"].update(malgrupp=None, olosta_kurskoder=["A", "B"])
        old["advice"] = {"course_codes": ["A", "B"]}
        saved = deepcopy(old)
        saved["decision"] = dict(action="later", row=deepcopy(old["candidate"]))
        original = deepcopy(saved)
        items = [old, saved]
        refresh_pending_combinations(items, EMPTY)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[2], original)
        self.assertNotIn("advice", items[0])
        snapshot = deepcopy(items)
        refresh_pending_combinations(items, EMPTY)
        self.assertEqual(items, snapshot)
