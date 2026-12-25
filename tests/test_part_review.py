import csv
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from scripts.build_site import public_catalog
from scripts.catalog import write_json
from scripts.models import Course, Session
from scripts.review import apply_decisions, build_proposals
from scripts.session_parts import combine_parts
from scripts.sessions_csv import export_csv, import_csv
from scripts.uploads import UploadReview
from scripts.validate import check_catalog


CODE = "HVT422FFU00"
TITLE = "GK underrättelsetjänst Hv"


def example(previous):
    rows = []
    for i, (start, end, week) in enumerate([
            ("2027-04-08" if previous else "2027-04-09", "2027-04-11", "714"),
            ("2027-05-21", "2027-05-23", "720")], 1):
        deadline = "2026-11-27" if i == 2 and not previous else None
        row = Session(session_id=f"{previous}-{i}", import_keys=[f"source-{previous}-{i}"],
                      raw_kurskod=CODE, canonical_kurskoder=[CODE], canonical_kurskod=CODE,
                      kursbenamning=TITLE, region="HvSS" if previous else "HVSS", ar=2027,
                      startdatum=start, slutdatum=end, vecka=week, del_av_kurs=f"Del {i}",
                      malgrupp="Underrättelse" if previous or i == 2 else None,
                      ort=None if previous else "Vällinge", kallor=["old.pdf" if previous else "new.pdf"],
                      sista_ansokningsdag=deadline,
                      ansokningsstatus=("unknown" if i == 1 else "tbd_eso") if previous else "passed",
                      ansokan_raw=(None if i == 1 else "Se ovan") if previous else
                      (deadline or "Ansökningstiden har passerat"),
                      ovrigt=(f"8+4+3 dagar. Del {i} HvSS. 8 dgr distans, 4+3 dgr HvSS" if previous else
                              f"Del {i}. {5-i} dagar HvSS. 8 dagar distans"))
        rows.append(row.model_dump())
    return rows


def catalog():
    course = Course(canonical_kurskod=CODE, kursbenamning=TITLE, kursgrupp="Övrigt",
                    omfattning=dict(dagar=15, raw_text="64h distans, 56h fysisk närvaro (3+4)"))
    return dict(courses=[course.model_dump()], sessions=example(True), reviewed=[])


def proposals(base):
    rows = example(False)
    rows[1]["malgrupp"] = None
    return build_proposals(dict(courses=[], sessions=rows), base, "new.pdf", [CODE + " " + TITLE])


def old_draft(root):
    review = UploadReview(root)
    write_json(review.path, catalog())
    write_json(review.active, dict(name="new.pdf", sha256="test", draft="test", path="test.pdf"))
    entries = [dict(kind="sessions", id=str(i), candidate=row, flags={}, matches=[],
                    decision=dict(action="accept", row=row, marks=[], target="True-2" if i == 2 else ""))
               for i, row in enumerate(example(False), 1)]
    write_json(review.folder / "drafts/test.json", dict(items=entries, origin="test"))
    return review


class PartReviewTest(unittest.TestCase):
    def test_distance_time_counted_once_and_meeting_dates_preserved(self):
        session, = combine_parts(example(True))
        self.assertEqual([p.dagar for p in session.delar], [4, 3, 8])
        self.assertEqual(session.delar[-1].benamning, "Distansstudier")
        self.assertIsNone(session.delar[-1].startdatum)
        self.assertIsNone(session.delar[-1].slutdatum)
        self.assertEqual((session.startdatum, session.slutdatum), ("2027-04-08", "2027-05-23"))
        self.assertEqual(session.ansokningsstatus, "unknown")
        course = Course.model_validate(catalog()["courses"][0])
        self.assertFalse(check_catalog([course], [session])["warnings"])
        session.delar[0].startdatum = "2027-04-09"
        self.assertTrue(any("Del 1" in w for w in check_catalog([course], [session])["warnings"]))

    def test_fresh_comparison_requires_confirmation_and_preserves_identity(self):
        base = catalog()
        item, = proposals(base)
        match = item["part_match"]
        self.assertEqual(match["ids"], ["True-1", "True-2"])
        self.assertEqual(match["latest"]["startdatum"], "2027-04-09")
        self.assertEqual(item["candidate"]["startdatum"], "2027-04-08")
        self.assertEqual(item["candidate"]["sista_ansokningsdag"], "2026-11-27")
        item["decision"] = dict(action="accept", target="True-1", row=item["candidate"])
        with self.assertRaisesRegex(ValueError, "Bekräfta"):
            apply_decisions(base, dict(items=[item]))
        item["decision"]["confirmed"] = True
        result = apply_decisions(base, dict(items=[item]))
        row, = result["sessions"]
        self.assertEqual(row["session_id"], "True-1")
        self.assertEqual(row["kallor"], ["new.pdf", "old.pdf"])
        self.assertEqual(row["malgrupp"], "Underrättelse")
        self.assertEqual(len(row["import_keys"]), 3)
        self.assertEqual(proposals(result)[0]["matches"], ["True-1"])
        self.assertEqual(base, catalog())
        base["sessions"][1]["startdatum"] = "2027-05-22"
        with self.assertRaisesRegex(ValueError, "ändrats"):
            apply_decisions(base, dict(items=[item]))

    def test_partial_or_ambiguous_match_never_folds_history(self):
        base = catalog()
        base["sessions"].append(dict(base["sessions"][1], session_id="parallel"))
        self.assertNotIn("part_match", proposals(base)[0])
        base["sessions"] = base["sessions"][:1]
        self.assertNotIn("part_match", proposals(base)[0])
        rows = example(True)
        rows[1]["sista_ansokningsdag"] = "2027-01-01"
        rows[0]["sista_ansokningsdag"] = "2026-11-27"
        self.assertEqual(len(combine_parts(rows)), 2)

    def test_saved_draft_is_unchanged_until_explicit_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            review = old_draft(root)
            path = review.folder / "drafts/test.json"
            original = path.read_bytes()
            state = review.state()
            offer, = state["partOffers"]
            request = dict(action="save", id=offer["id"], revision=state["revision"], groupParts=True,
                           decision=dict(action="accept", target="True-1", marks=[], row=deepcopy(offer["candidate"])))
            with self.assertRaisesRegex(ValueError, "bekräfta"):
                review.change(request)
            self.assertEqual(path.read_bytes(), original)
            request["decision"]["confirmed"] = True
            review.change(request)
            self.assertEqual(review.base(), catalog())
            review.change(dict(action="finish", revision=review.state()["revision"]))
            row, = review.base()["sessions"]
            self.assertEqual(len(row["import_keys"]), 4)
            session = Session.model_validate(row)
            public = public_catalog([Course.model_validate(catalog()["courses"][0])], [session])
            self.assertEqual([p["dagar"] for p in public["sessions"][0]["delar"]], [4, 3, 8])
            path = root / "parts.csv"
            export_csv(path, [session])
            with path.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(next(csv.DictReader(handle))["del_3_dagar"], "8")
            self.assertEqual(import_csv(path, [session])[0], [session])
