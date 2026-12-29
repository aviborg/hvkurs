import unittest

from scripts.catalog import validation as validate
from scripts.catalog.models import Course, Session, SessionPart


class SessionValidationTest(unittest.TestCase):
    def setUp(self):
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

    def test_week_checks_use_individual_parts(self):
        self.event.vecka = self.event.delar[0].vecka = "653"
        report = validate.check_catalog(self.courses, [self.event])
        self.assertFalse(any("kursvecka" in w for w in report["warnings"]))
        self.event.delar[1].vecka = "706"
        report = validate.check_catalog(self.courses, [self.event])
        self.assertTrue(any("Del 2" in w and "706" in w for w in report["warnings"]))
