import tempfile
import unittest
from pathlib import Path

from scripts.catalog.baseline import verify_handoff
from scripts.catalog.common import write_json
from scripts.publication.contracts import Course, Reference
from scripts.publication.projection import read_public, site_catalog
from scripts.publication.relationships import join_courses, split_courses


def course(key, parts=()):
    return Course(id=key, kursbenamning="Course " + key, komponenter=list(parts),
                  varianter=[dict(id="v" + key, kurskod="ABC12345678" + key)],
                  kursplan=dict(forkunskaper=dict(ovriga_krav=["Avtal"])))


def requirement(target, *sources):
    return dict(course_id=target, forkunskaper=[
        dict(typ="OR" if len(sources) > 1 else "AND",
             alternativ=[dict(variant_id="v" + key) for key in sources])])


class RelationshipsTest(unittest.TestCase):
    def setUp(self):
        self.records, _ = split_courses([course(key) for key in "1234"] + [course("5", "12")])

    def test_reverse_links_respect_groups_conditions_and_combined_course_code(self):
        rows = [requirement("2", "1"), requirement("3", "2", "4")]
        rows[1]["forkunskaper"][0]["alternativ"][0]["villkor"] = "Specialist"
        courses = join_courses(self.records, rows)
        verify_handoff((courses, []))
        view = site_catalog(courses, [])["courses"]
        self.assertEqual(view[4]["canonical_kurskod"], "ABC123456785")
        self.assertEqual(view[4]["delkurser"], ["ABC123456781", "ABC123456782"])
        self.assertEqual(view[4]["ger_behorighet_till"], view[1]["ger_behorighet_till"])
        onward, = view[4]["ger_behorighet_till"]
        self.assertEqual((onward["kursbenamning"], onward["villkor"]), ("Course 3", "Specialist"))
        self.assertEqual(view[2]["forkunskaper"]["kurser"][0]["typ"], "OR")
        self.assertEqual(view[2]["forkunskaper"]["ovriga_krav"], ["Avtal"])
        courses[0].kursplan.ger_behorighet_till.append(Reference(variant_id="v4"))
        self.assertEqual(split_courses(courses), (self.records, rows))

    def test_invalid_graph(self):
        row = requirement("2", "1")
        for rows in ([row, row], [row, requirement("1", "2")], [requirement("2", "2")],
                     [requirement("2", "1", "1")], [requirement("6", "1")],
                     [requirement("2", "7")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                join_courses(self.records, rows)

    def test_missing_graph_and_unlinked_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_json(folder / "courses.json", self.records)
            write_json(folder / "sessions.json", [])
            with self.assertRaisesRegex(ValueError, "relationships.json"):
                read_public(folder)
            write_json(folder / "relationships.json", [requirement("2", "1")])
            courses, _ = read_public(folder)
            group, = courses[1].kursplan.forkunskaper.kurser
            group.alternativ.append(Reference(kursbenamning="External"))
            group.typ = "OR"
            with self.assertRaisesRegex(ValueError, "mixed"):
                split_courses(courses)
            group.typ = "AND"
            self.assertEqual(split_courses(courses)[1], [requirement("2", "1")])

