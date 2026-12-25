import unittest

from scripts.pdf_reader import chunks, line_chunks
from scripts.repair_chunks import repair_legacy
from scripts.models import Course


def row(code, title, **fields):
    return Course(canonical_kurskod=code, kursbenamning=title, kursgrupp="Övrigt", **fields).model_dump()


class SyllabusChunks(unittest.TestCase):
    def test_title_and_next_page_stay_together_without_overlap(self):
        intro = "Text\n" * 22
        first = "7\n\nGrundkurs\n\nKurskod: ABCGK1234567\n\nKursens syfte och lärandemål:\n\n8\n\nText om syftet.\n\n"
        second = "9\n\nNästa kurs\n\nKurskod:\n\nKursbenämning:\n\nABCFK1234567\n\nNästa kurs\n\nKursgrupp: Test"
        self.assertEqual(list(chunks(intro + first + second, 115)), [intro, first, second])

    def test_unstructured_and_oversize_input_preserved(self):
        for text in ["abc\n" * 20, "Kurskod: ABCGK1234567\n" + "x" * 150]:
            parts = list(chunks(text, 40))
            self.assertEqual("".join(parts), text)
            self.assertTrue(all(0 < len(part) <= 40 for part in parts))

    def test_restore_body_after_purpose_heading(self):
        start = "7\n\nTest\n\nKurskod: ABCGK1234567\n\nKursens syfte och lärandemål:\n\n"
        text = "x" * (17999-len(start)) + "\n" + start + "Hela syftet.\n\nKursens innehåll och undervisningsformer:\n\nText."
        self.assertEqual(len(next(line_chunks(text, 18000))), 18000)
        data = {"courses": [row("ABCGK1234567", "Test", review_note="syfte: utdraget slutar här.")]}
        repair_legacy(data, text)
        course, = data["courses"]
        self.assertEqual(course["syfte"], "Hela syftet.")
        self.assertEqual(course["innehall"], "Text.")
        self.assertNotIn("slutar", course["review_note"])
        self.assertTrue(course["needs_human_review"])

    def test_merge_requires_evidence_and_unidentified_continuation(self):
        header = "7\n\nTest\n\nKurskod:\n\nKursbenämning:\n\nABCGK1234567\n\nTest\n\nKursgrupp: Test\n\n"
        selection = "Personer som är avsedda att delta."
        text = "x" * (17999-len(header)) + "\n" + header + "Urval\n\n" + selection
        for code, evidence, count in [("", selection, 1), ("", "Annan målgrupp", 2),
                                      ("ABCFK1234567", selection, 2)]:
            extra = row(code, "", urval_raw=evidence, syfte="Målet", review_note="Utdraget börjar mitt i kursplanen.")
            data = {"courses": [row("ABCGK1234567", "Test"), extra]}
            repair_legacy(data, text)
            self.assertEqual(len(data["courses"]), count)
            if count == 1:
                self.assertEqual(data["courses"][0]["syfte"], "Målet")
                self.assertEqual(data["courses"][0]["kursbenamning"], "Test")
