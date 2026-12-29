import json
import unittest
from unittest.mock import Mock

from scripts.publication.site import public_catalog
from scripts.catalog.session_matching import link_courses
from scripts.catalog.models import Course, Session, SessionPart
from scripts.catalog.session_parts import PartGroups, combine_parts


def part(n, month, title="Fältkurs", **changes):
    values = dict(session_id="", canonical_kurskod="", kursbenamning=title,
                  del_av_kurs=f"Moment {n} av 2", ar=2027, region="MR S",
                  startdatum=f"2027-{month:02}-03", slutdatum=f"2027-{month:02}-05",
                  ansokningsstatus="unknown")
    return Session(**{**values, **changes})


class TestSessionParts(unittest.TestCase):
    def test_wrapped_code_links_both_parts_without_an_explicit_total(self):
        code = "MAHAK2111559"
        course = Course(canonical_kurskod=code, kursbenamning="IK SUSA", kursgrupp="Övrigt")
        first = part(1, 8, "IK susa (del 1)", ar=2025, vecka="535", del_av_kurs="Del 1",
                     raw_kurskod=code, canonical_kurskod=code, canonical_kurskoder=[code],
                     startdatum="2025-08-27", slutdatum="2025-08-31", sista_ansokningsdag="2025-06-27")
        for separator in ("\n", "\r\n", r"\n", r"\r\n", " "):
            with self.subTest(separator=separator):
                wrapped = "MAHAK" + separator + "2111559"
                second = part(2, 12, "IK SUSA del 2 Praktisk del", ar=2025, vecka="549",
                              del_av_kurs="Del 2", raw_kurskod=wrapped, canonical_kurskod=wrapped,
                              canonical_kurskoder=[wrapped], startdatum="2025-12-01", slutdatum="2025-12-07")
                suggest = Mock()
                session, = combine_parts([second, first], suggest)
                suggest.assert_not_called()
                self.assertEqual(session.kursbenamning, "IK SUSA")
                self.assertEqual(session.sista_ansokningsdag, "2025-06-27")
                self.assertEqual([(p.startdatum, p.slutdatum) for p in session.delar],
                                 [("2025-08-27", "2025-08-31"), ("2025-12-01", "2025-12-07")])
                self.assertIn("Praktisk del", session.delar[1].benamning)
                for row in (session, second):
                    link_courses(row, [course])
                    self.assertEqual(row.canonical_kurskoder, [code])
                    self.assertEqual(row.olosta_kurskoder, [])
                self.assertEqual(second.raw_kurskod, wrapped)

    def test_two_complete_codes_are_not_one_wrapped_code(self):
        codes = ["MAHAK2111559", "MAHFÖ2111564"]
        for separator in ("\n", r"\n"):
            row = part(1, 1, raw_kurskod=separator.join(codes))
            link_courses(row, [])
            self.assertEqual(row.olosta_kurskoder, codes)

    def test_matching_code_does_not_override_separate_registration_or_repeated_parts(self):
        rows = [part(n, n, raw_kurskod="MAHAK2111559") for n in (1, 2)]
        self.assertEqual(len(combine_parts(rows + rows)), 4)
        rows[1].ovrigt = "Separat anmälan."
        self.assertEqual(len(combine_parts(rows)), 2)

    def test_eso_week_formats_and_rollover(self):
        for week, start, end in [
                ("545", "2025-11-03", "2025-11-09"),
                ("v. 45", "2025-11-03", "2025-11-09"),
                ("2025-W45", "2025-11-03", "2025-11-09"),
                ("550–551", "2025-12-08", "2025-12-21"),
                ("552-601", "2025-12-22", "2026-01-04"),
                ("501", "2024-12-30", "2025-01-05")]:
            with self.subTest(week=week):
                source = part(1, 1, del_av_kurs=None, ar=2025, vecka=week, datum_raw="ESO",
                              startdatum=None, slutdatum=None)
                result, = combine_parts([source])
                self.assertEqual((result.startdatum, result.slutdatum), (start, end))
                self.assertEqual((result.datum_raw, result.vecka), ("ESO", week))
                self.assertIsNone(source.startdatum)

    def test_eso_does_not_replace_dates_or_use_application_week(self):
        source = part(1, 1, vecka="711", datum_raw="ESO")
        for changes in [{}, {"startdatum": None}, {"slutdatum": None},
                        {"datum_raw": None, "ansokan_raw": "ESO", "ansokningsstatus": "tbd_eso",
                         "startdatum": None, "slutdatum": None}]:
            row = source.model_copy(update=changes)
            self.assertEqual(combine_parts([row]), [row])
        for week in (None, "753", "754", "700", "611", "11/12"):
            row = source.model_copy(update={"startdatum": None, "slutdatum": None, "vecka": week})
            self.assertEqual(combine_parts([row]), [row])

    def test_eso_parts_resolve_before_grouping_and_aggregation(self):
        rows = [part(i, 1, vecka=week, datum_raw="eso", startdatum=None, slutdatum=None)
                for i, week in enumerate(("711", "713"), 1)]
        grouped, = combine_parts(rows, lambda _: PartGroups(groups=[[0, 1]]))
        existing = rows[0].model_copy(update={"vecka": None, "datum_raw": None, "delar": [
            SessionPart(vecka=row.vecka, datum_raw=row.datum_raw) for row in rows]})
        extracted, = combine_parts([existing])
        for result in (grouped, extracted):
            self.assertEqual((result.startdatum, result.slutdatum), ("2027-03-15", "2027-04-04"))
            self.assertEqual(result.delar[0].slutdatum, "2027-03-21")
            self.assertEqual(result.delar[1].startdatum, "2027-03-29")

    def test_split_weekends_keep_gaps_and_overall_dates(self):
        trailer = "Fordonsutb tung släpkärra"
        schedules = [
            (trailer, [("10-31", "11-02", None), ("11-07", "11-09", "545")]),
            (trailer, [("08-29", "08-31", "535"), ("09-05", "09-07", "536")]),
            ("Fordonsutbildning nyutb PB8", [
                ("11-21", "11-23", "547"), ("11-28", "11-30", "548"), ("12-12", "12-14", "550")]),
        ]
        rows = [part(n, 1, title, ar=2025, del_av_kurs=f"del {n}({len(dates)})",
                     startdatum="2025-" + start, slutdatum="2025-" + end, vecka=week)
                for title, dates in schedules for n, (start, end, week) in enumerate(dates, 1)]
        sessions = combine_parts(rows, lambda _: PartGroups(groups=[[0, 1], [2, 3], [4, 5, 6]]))
        self.assertEqual(len(sessions), 3)
        for session, (title, dates) in zip(sessions, schedules):
            self.assertEqual(session.kursbenamning, title)
            self.assertEqual(session.startdatum, "2025-" + dates[0][0])
            self.assertEqual(session.slutdatum, "2025-" + dates[-1][1])
            self.assertEqual([(p.startdatum[5:], p.slutdatum[5:], p.vecka) for p in session.delar], dates)

    def test_existing_parts_project_dates_without_mutating_source(self):
        source = part(1, 1, startdatum=None, slutdatum=None, delar=[
            SessionPart(startdatum="2027-02-01", slutdatum="2027-02-04"),
            SessionPart(startdatum="2027-01-21", slutdatum="2027-01-23"),
        ])
        imported, = combine_parts([source])
        preview, = public_catalog([], [source])["sessions"]
        for row in (imported.model_dump(), preview):
            self.assertEqual((row["startdatum"], row["slutdatum"]), ("2027-01-21", "2027-02-04"))
        self.assertIsNone(source.startdatum)
        self.assertIsNone(source.slutdatum)

    def test_missing_final_date_is_not_the_first_parts_end(self):
        result, = combine_parts([part(1, 1), part(2, 2, slutdatum=None)],
                                lambda _: PartGroups(groups=[[0, 1]]))
        self.assertEqual(result.startdatum, "2027-01-03")
        self.assertIsNone(result.slutdatum)

    def test_two_rounds_not_adjacent(self):
        rows = [part(1, 1), part(1, 5), part(2, 2), part(2, 6)]
        suggest = Mock(return_value=PartGroups(groups=[[0, 2], [1, 3]]))
        results = combine_parts(rows, suggest)
        self.assertEqual([[p.startdatum for p in r.delar] for r in results],
                         [["2027-01-03", "2027-02-03"], ["2027-05-03", "2027-06-03"]])
        self.assertEqual(len(json.loads(suggest.call_args.args[0])), 4)
        self.assertFalse(any(row.delar for row in rows))

    def test_named_parts(self):
        rows = [part(1, 1, del_av_kurs="Teori"), part(2, 2, del_av_kurs="Praktik")]
        result, = combine_parts(rows, lambda _: PartGroups(groups=[[0, 1]]))
        self.assertEqual([p.benamning for p in result.delar], ["Teori", "Praktik"])

    def test_reject_invalid_ai_groups(self):
        for groups in ([[0, 1], [1, 2]], [[0, 9]], [[1, 0]], [[0, 0]], [[0, 1, 2]]):
            with self.subTest(groups=groups):
                rows = [part(1, 1), part(2, 2), part(2, 3)]
                result = combine_parts(rows, lambda _: PartGroups(groups=groups))
                self.assertEqual(len(result), 3)
                self.assertTrue(all(r.needs_human_review for r in result))

    def test_conflicting_rows(self):
        first = part(1, 1, sista_ansokningsdag="2026-12-01", raw_kurskod="ABC")
        for other in (part(2, 2, sista_ansokningsdag="2027-01-01"), part(2, 2, raw_kurskod="XYZ"),
                      part(2, 2, ovrigt="Separat anmälan"), part(2, 2, title="Sjukvård"),
                      part(2, 1), part(2, 2, del_av_kurs="Moment 2 av 3")):
            with self.subTest(other=other):
                results = combine_parts([first, other], lambda _: PartGroups(groups=[[0, 1]]))
                self.assertEqual(len(results), 2)
                self.assertTrue(all(r.needs_human_review for r in results))

    def test_no_cross_document_grouping_or_ordinary_level_requests(self):
        suggest = Mock()
        rows = [part(1, 1, kallor=["A"]), part(2, 2, kallor=["B"]),
                part(1, 3, title="Ledarskap 1", del_av_kurs=None),
                part(2, 4, title="Ledarskap 2", del_av_kurs=None)]
        self.assertEqual(len(combine_parts(rows, suggest)), 4)
        suggest.assert_not_called()

    def test_ai_unavailable(self):
        result = combine_parts([part(1, 1), part(2, 2)], Mock(side_effect=RuntimeError()))
        self.assertEqual(len(result), 2)
        self.assertTrue(all("delar:" in r.review_note for r in result))
