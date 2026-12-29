import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import check_reports
from scripts.catalog.store import connection, initialize

COURSE = dict(canonical_kurskod="ABC123", alternativa_kurskoder=["OLD1"], kursbenamning="Testkurs")
SESSION = dict(session_id="SES-1", canonical_kurskoder=["ABC123"], registreringskoder={}, kursbenamning="Testkurs")
CATALOG = dict(courses=[COURSE], sessions=[SESSION])
BODY = """## Vilken kurs gäller det?

```text
Testkurs
ABC123 · Övrigt
ID: ABC123
```

<https://example.test/#kurs/ABC123>

## Felaktig uppgift

`````text
Omfattning

Fel dagar
````
## Korrekt uppgift

```text
Falsk rubrik
```
`````

## Korrekt uppgift

Inte angivet.

## Källa

```text
Katalog s. 4
```

---
Skickad anonymt via formuläret på webbplatsen."""


def issue(body=BODY):
    return dict(number=1, title="Fel", html_url="https://example.test/1", user=dict(login="bot"),
                state="open", created_at="2026-12-27", comments=0, body=body)


class CheckReportsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_visitor_text_cannot_forge_other_sections(self):
        report = check_reports.parse(BODY.replace("\n", "\r\n"))
        self.assertEqual((report["key"], report["field"], report["source"]), ("ABC123", "Omfattning", "Katalog s. 4"))
        self.assertIn("Falsk rubrik", report["comment"])
        self.assertIsNone(report["correction"])
        for body in (None, "", "Fritext", BODY.replace("ID: ", "")):
            self.assertIsNone(check_reports.parse(body))

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_reads_what_the_website_writes(self):
        script = """import(process.argv[1]).then(({cleanReport, issueFor}) => {
          const report = {key: "SES-1", title: "Kurs", context: "2027 · Ort", field: "Datum",
                          comment: "Rad 1\\n\\n```\\nRad 2", correction: "Ny", source: ""};
          console.log(JSON.stringify(["sessions", "general"].map(kind =>
            issueFor(cleanReport({...report, kind}), "https://example.test/").body)));
        })"""
        module = (check_reports.ROOT / "site/issue.js").as_uri()
        result = subprocess.run(["node", "-e", script, module], capture_output=True, encoding="utf-8", check=True)
        session, general = map(check_reports.parse, json.loads(result.stdout))
        self.assertEqual(session, dict(key="SES-1", field="Datum", comment="Rad 1\n\n```\nRad 2",
                                       correction="Ny", source=None))
        self.assertEqual(general, dict(kind="general", comment="Rad 1\n\n```\nRad 2", correction="Ny"))

    def test_finds_current_and_former_codes_and_sessions(self):
        self.assertEqual(check_reports.find_record(CATALOG, "OLD1"), ("courses", COURSE))
        self.assertEqual(check_reports.find_record(CATALOG, "SES-1"), ("sessions", SESSION))
        self.assertEqual(check_reports.find_record(CATALOG, "saknas"), (None, None))
        self.assertEqual(check_reports.codes_of("courses", dict(COURSE, canonical_kurskod="A1 | c_1")), ["A1", "OLD1"])

    def test_works_without_local_sources(self):
        result = check_reports.check(issue(), CATALOG, check_reports.Sources(self.root))
        self.assertEqual(result["published"], COURSE)
        self.assertEqual((result["evidence"], result["pdf_matches"]), ([], {"ABC123": [], "OLD1": []}))
        self.assertNotIn("local_changes", result)
        self.assertEqual(check_reports.check(issue("Fritext"), CATALOG, None)["body"], "Fritext")
        self.assertFalse(list(self.root.iterdir()))

    def test_evidence_prefers_latest_import_and_leaves_database_unchanged(self):
        database = self.root / ".review/v2/catalog.sqlite3"
        initialize(database, self.root / "backups")
        with connection(database) as db:
            for n, code in enumerate(["ABC123", "XYZ | OLD1", "OTHER"]):
                db.execute("INSERT INTO document VALUES(?,?,?)", (str(n), f"{n}.pdf", n))
                db.execute("INSERT INTO observation VALUES(?,?,?,?,?,?,?)", (
                    str(n), str(n), "courses", n+1, "utdrag",
                    json.dumps(dict(canonical_kurskod=code, kursbenamning="Testkurs", syfte=None)), "test"))
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        result = check_reports.check(issue(), CATALOG, check_reports.Sources(self.root))
        self.assertEqual([(e["document"], e["page"]) for e in result["evidence"]], [("1.pdf", 2), ("0.pdf", 1)])
        self.assertNotIn("syfte", result["evidence"][0]["extracted"])
        self.assertEqual(before, {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()})

    def test_shows_corrections_that_are_not_published(self):
        sources = check_reports.Sources(self.root)
        sources.catalog = dict(CATALOG, courses=[dict(COURSE, kursbenamning="Rättad")])
        result = check_reports.check(issue(), CATALOG, sources)
        self.assertEqual(result["local_changes"],
                         {"kursbenamning": dict(published="Testkurs", local="Rättad")})
        sources.catalog = dict(courses=[], sessions=[])
        self.assertEqual(check_reports.check(issue(), CATALOG, sources)["local_changes"], dict(missing=True))

    def test_search_reports_pages_and_import_state(self):
        sources = check_reports.Sources(self.root)
        pages = [(Path("a.pdf"), True, ["inget", "Kurs ABC123 här", "abc123"]), (Path("b.pdf"), False, ["inget"])]
        with patch.object(sources, "read_pdfs", return_value=pages) as read:
            hit, = sources.search(" abc123 ")
            self.assertEqual((hit["path"], hit["imported"], hit["pages"]), ("a.pdf", True, [2, 3]))
            self.assertEqual(sources.search(" "), [])
            read.assert_called_once()

    def test_saves_a_page_outside_the_repository(self):
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument.new()
        pdf.new_page(100, 200)
        source = self.root / "test.pdf"
        pdf.save(source)
        pdf.close()
        with patch.object(check_reports, "mkdtemp", return_value=str(self.root)):
            self.assertEqual(check_reports.save_page(source, 1).read_bytes()[:4], b"\x89PNG")
            for number in (0, 2):
                with self.assertRaises(ValueError):
                    check_reports.save_page(source, number)

    def test_named_issues_include_closed_reports_but_not_pull_requests(self):
        rows = {"/1": dict(number=1), "/2": dict(number=2, pull_request={})}
        with patch.object(check_reports, "fetch", side_effect=lambda url: rows[url[-2:]]):
            self.assertEqual(check_reports.fetch_issues([1, 2, 1]), [dict(number=1)])


if __name__ == "__main__":
    unittest.main()
