import unittest

from scripts.importer.pdf_reader import chunks, line_chunks
from scripts.importer.syllabus_pages import format_page


class SyllabusChunks(unittest.TestCase):
    def test_form_heading_levels_and_two_courses_on_one_page(self):
        lines = [
            "Chefsutbildningar", "Ledarkurs 1", "Kurskod: ABCGK1234567",
            "Fastställd: 2020-01-01", "Kurslängd: 2 dagar", "Innehåll:",
            "Kursens innehåll och undervisningsformer.", "Första texten.",
            "Ledarkurs 2", "Kurskod: ABCFK1234567", "Fastställd: 2020-01-01",
            "Kurslängd: 3 dagar", "Urval: Andra texten.",
        ]
        text = format_page(None, lines, continuation=False)
        self.assertTrue(text.startswith("# Chefsutbildningar\n\n## Ledarkurs 1\n"))
        self.assertIn("### Innehåll\n\n### Kursens innehåll och undervisningsformer\n", text)
        self.assertIn("## Ledarkurs 2\n", text)
        self.assertTrue(text.endswith("### Urval\n\nAndra texten."))
        self.assertNotIn("### Ledarkurs", text)

    def test_table_form_continuation_and_chapter_context(self):
        chapter = "# Chefsutbildningar\n\n"
        table = "| Kurskod: | Kursbenämning: |\n| --- | --- |\n"
        first = "## Ledarkurs 1\n\n" + table + "| ABCGK1234567 | Ledarkurs 1 |\n\n"
        page = ["Kursens syfte och lärandemål:", "Kursens slutmål:", "Hela sista meningen."]
        first += format_page(None, page, continuation=True) + "\n\n"
        second = "## Ledarkurs 2\n\n" + table + "| ABCFK1234567 | Ledarkurs 2 |"
        text = chapter + first + second
        limit = len(chapter + first)
        self.assertEqual(list(chunks(text, limit)), [chapter + first, second])
        self.assertEqual(list(chunks(text, limit, repeat_chapters=True)),
                         [chapter + first, chapter + second])
        self.assertTrue(first.endswith("### Kursens slutmål\n\nHela sista meningen.\n\n"))
        self.assertIsNone(format_page(None, page, continuation=False))
        self.assertIsNone(format_page(None, ["Kursdatum 2027", "Kurskod", "Vecka", "ÖVRIGT"], True))

    def test_metadata_before_code_and_schedule_after_last_course(self):
        intro = "Inledning\n" * 10
        course = ("# Chefskurser\n\n## Exempel\n\nKursens benämning: Exempel\n"
                  "Kursgrupp: Chef\nKurskod: ABCGK1234567\n\n### Urval\n\nAlla.\n\n")
        schedule = "Kursdatum 2027\n\n" + "En schemarad\n" * 25
        parts = list(chunks(intro + course + schedule, len(course)))
        self.assertEqual(parts[:2], [intro, course])
        self.assertEqual("".join(parts[2:]), schedule)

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
