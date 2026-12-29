import hashlib
import json
import tempfile
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import pypdfium2 as pdfium

from scripts.catalog.models import Course, Session
from scripts.importer.extract import Records, Suggestion, MergeText, advise
from scripts.review.workspace import SQLiteReview
from scripts.importer.reconcile import GroupAnswer
from scripts.publication.exchange import stage
from scripts.review_server import Handler
from scripts.catalog.session_matching import link_courses


def course(code="MAHGK9090001"):
    return Course(canonical_kurskod=code, kursbenamning="Instruktörskurs 1", kursgrupp="Övrigt")


def session(raw=None):
    return Session(session_id="", canonical_kurskod="", raw_kurskod=raw, kursbenamning="IK 1",
                   ar=2027, region="MR M", ansokningsstatus="unknown")


def group_reply(match, reason, uncertain_fields, conflicting_fields=()):
    def reply(cache, schema, instruction, content):
        return GroupAnswer(results=[
            dict(id=key, match=match, reason=reason, uncertain_fields=uncertain_fields,
                 conflicting_fields=list(conflicting_fields), course_codes=[], evidence=item["evidence"])
            for key, item in json.loads(content).items()
        ])
    return reply


class TestUploads(unittest.TestCase):
    def test_import_progress_resets_on_error_and_retry(self):
        pdf = self.root / "sample.pdf"
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(200, 300)
            doc.save(pdf)
        self.review.select(self.review.state()["revision"], name=pdf.name, content=pdf.read_bytes())
        updates = []

        def analyze(*args):
            updates.append(self.review.progress)
            if len(updates) == 1:
                raise ValueError("Avbruten analys")
            return Records(courses=[course()] if len(updates) == 2 else [], sessions=[])

        with patch("scripts.importer.extract.pdf_markdown", return_value="x" * 19000), \
                patch("scripts.importer.extract.ask", side_effect=analyze):
            with self.assertRaisesRegex(ValueError, "Avbruten analys"):
                self.change("prepare")
            self.assertIsNone(self.review.progress)
            self.change("prepare")
        self.assertIsNone(self.review.progress)
        self.assertEqual([(u["completed"], u["total"], u["courses"]) for u in updates],
                         [(0, 2, 0), (0, 2, 0), (1, 2, 1)])
        self.assertEqual(updates[-1]["draft"], self.review.state()["current"]["draft"])

    def test_preview_serves_only_active_pages_as_images(self):
        digest = self.upload(1, courses=[course()])
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.review = self.review
            with patch.object(Handler, "log_message"):
                Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
                client = HTTPConnection(*server.server_address, timeout=5)
                try:
                    client.request("GET", f"/page?v={digest}&page=1")
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Content-Type"), "image/png")
                    self.assertEqual(response.getheader("X-Page-Count"), "1")
                    self.assertTrue(response.read().startswith(b"\x89PNG\r\n\x1a\n"))
                    for query, status in [(f"v={digest}&page=0", 400),
                                          (f"v={digest}&page=2", 400), ("v=stale&page=1", 404)]:
                        client.request("GET", "/page?" + query)
                        with client.getresponse() as response:
                            self.assertEqual(response.status, status)
                finally:
                    client.close()
                    server.shutdown()

    def setUp(self):
        self.enterContext(patch("scripts.importer.extract.ask", side_effect=RuntimeError("Offline test")))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch("scripts.importer.reconcile.ask", side_effect=RuntimeError("Offline test")))
        self.review = SQLiteReview(self.root)

    def upload(self, n, courses=(), sessions=()):
        pdf = self.root / f"{n}.pdf"
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(200+n,300)
            doc.save(pdf)
        content = pdf.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        extracted = dict(origin="test",courses=[c.model_dump() for c in courses],
                         sessions=[s.model_dump() for s in sessions])
        self.review.select(self.review.state()["revision"],name=pdf.name,content=content)
        with patch("scripts.importer.reconcile.extract_document",return_value=extracted):
            self.change("prepare")
        return digest

    def change(self, action, **kwargs):
        if action == "finish" and self.review.state()["current"].get("version"):
            kwargs["impact"] = self.review.impact(self.review.state()["revision"])["token"]
        self.review.change(dict(action=action,revision=self.review.state()["revision"],**kwargs))

    def decide(self, action="accept", **opts):
        item = self.review.state()["package"]["items"][0]
        self.change("save",id=item["id"],decision=dict(action=action,row=item["candidate"],marks=[],**opts))
        self.change("finish")

    def multipart_rows(self):
        rows = [session() for _ in range(3)]
        for n, row in enumerate(rows, 1):
            row.kursbenamning = f"Förarutbildning del {n}(3)"
            row.startdatum = f"2027-0{n}-02"
            row.slutdatum = f"2027-0{n}-04"
            row.vecka = str(n * 4)
        rows[0].ovrigt = "Anmälan till del 1 omfattar även del 2 och 3 nedan."
        rows[0].sista_ansokningsdag = "2026-12-01"
        return rows

    def test_one_application_across_pages(self):
        rows = self.multipart_rows()
        with patch("scripts.review.actions.page_text", return_value=[
            "Förarutbildning del 1(3) 2027-01-02 Förarutbildning del 2(3) 2027-02-02",
            "Förarutbildning del 3(3) 2027-03-02",
        ]):
            self.upload(1, sessions=rows)
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["pages"], [1, 2])
        self.decide()
        saved, = self.review.base()["sessions"]
        self.assertEqual(saved["kursbenamning"], "Förarutbildning")
        self.assertEqual(saved["sista_ansokningsdag"], "2026-12-01")
        self.assertEqual((saved["startdatum"], saved["slutdatum"]), ("2027-01-02", "2027-03-04"))
        self.assertEqual([(p["startdatum"], p["slutdatum"], p["vecka"]) for p in saved["delar"]],
                         [(s.startdatum, s.slutdatum, s.vecka) for s in rows])

    def test_reviewed_part_dates_update_session_bounds(self):
        self.upload(1, sessions=self.multipart_rows())
        item, = self.review.state()["package"]["items"]
        row = item["candidate"]
        row["delar"][-1]["slutdatum"] = "2027-03-08"
        self.change("save", id=item["id"], decision=dict(action="accept", row=row, marks=[]))
        self.change("finish")
        saved, = self.review.base()["sessions"]
        self.assertEqual(saved["slutdatum"], "2027-03-08")

    @patch("scripts.importer.extract.pdf_markdown", return_value="x" * 19000)
    @patch("scripts.importer.extract.ask")
    def test_group_across_extraction_chunks(self, ask, markdown):
        from scripts.catalog.session_parts import PartGroups
        rows = self.multipart_rows()
        rows[0].ovrigt = "Alla tre momenten är obligatoriska."
        ask.side_effect = [Records(courses=[], sessions=rows[:2]),
                           Records(courses=[], sessions=rows[2:]),
                           PartGroups(groups=[[0, 1, 2]])]
        pdf = self.root / "schedule.pdf"
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(200, 300)
            doc.save(pdf)
        self.review.select(self.review.state()["revision"], name=pdf.name, content=pdf.read_bytes())
        self.change("prepare")
        self.assertEqual(ask.call_count, 3)
        self.assertEqual(len(json.loads(ask.call_args.args[-1])), 3)
        item, = self.review.state()["package"]["items"]
        self.assertEqual([p["startdatum"] for p in item["candidate"]["delar"]],
                         [row.startdatum for row in rows])

    @patch("scripts.importer.extract.ask")
    def test_document_wide_grouping_on_cached_extraction(self, ask):
        from scripts.catalog.session_parts import PartGroups
        rows = self.multipart_rows()
        rows[0].ovrigt = "En anmälan gäller hela utbildningen."
        ask.return_value = PartGroups(groups=[[0, 1, 2]])
        self.upload(1, sessions=rows)
        ask.assert_called_once()
        self.assertIs(ask.call_args.args[1], PartGroups)
        item, = self.review.state()["package"]["items"]
        self.assertEqual(len(item["candidate"]["delar"]), 3)
        self.assertEqual(item["candidate"]["kursbenamning"], "Förarutbildning")

    def test_ambiguous_parts_stay_separate(self):
        from scripts.catalog.session_parts import combine_parts
        rows = self.multipart_rows()
        for batch in (rows[:2], rows + rows, rows[1:] + [rows[1]]):
            self.assertEqual(combine_parts(batch), batch)
        rows[2].sista_ansokningsdag = "2027-02-01"
        self.assertEqual(combine_parts(rows), rows)
        rows[2].sista_ansokningsdag = None
        rows[0].ovrigt = None
        self.assertEqual(combine_parts(rows), rows)

    def test_keep_existing_records_identity_without_replacing_content(self):
        reviewed = course()
        reviewed.syfte = "Ursprungligt mål."
        self.upload(1, [reviewed])
        self.decide()
        saved = self.review.base()["courses"]
        incoming = course("MAHGK9090002")
        incoming.syfte = "Nytt mål."
        digest = self.upload(2, [incoming])
        item, = self.review.state()["package"]["items"]
        with self.assertRaises(ValueError):
            self.change("save", id=item["id"], decision=dict(action="keep", target=""))
        self.change("save", id=item["id"], decision=dict(action="keep", target=reviewed.canonical_kurskod))
        self.change("finish")
        self.assertEqual(self.review.base()["courses"], saved)
        self.change("reopen", sha256=digest)
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["decision"]["action"], "keep")
        self.change("finish")
        self.assertEqual(self.review.base()["courses"], saved)

    def test_accepting_corrected_dates_updates_year(self):
        row = session()
        row.ar, row.vecka = 2025, "643"
        row.startdatum, row.slutdatum = "2025-10-22", "2025-10-25"
        row.sista_ansokningsdag = "2026-07-05"
        self.upload(1, sessions=[row])
        item, = self.review.state()["package"]["items"]
        candidate = dict(item["candidate"], **item["suggested_dates"])
        self.change("save", id=item["id"], decision=dict(action="accept", row=candidate, marks=[]))
        self.change("finish")
        self.assertEqual(self.review.base()["sessions"][0]["ar"], 2026)

    def test_primary_code_correction_survives_reopening(self):
        old, new = "MAHGK9090001", "MAHGK9090002"
        self.upload(1, [course(old)])
        self.decide()
        self.upload(2, sessions=[session(old)])
        self.decide()
        digest = self.upload(3, [course(new)])
        self.decide(target=old, promote=True)
        base = self.review.base()
        syllabus, = base["courses"]
        self.assertEqual(syllabus["canonical_kurskod"], new)
        self.assertIn(old, syllabus["alternativa_kurskoder"])
        linked, = base["sessions"]
        self.assertEqual(linked["canonical_kurskoder"], [new])
        self.assertEqual(linked["raw_kurskod"], old)
        self.change("reopen", sha256=digest)
        self.change("finish")
        for key in ("courses", "sessions"):
            self.assertEqual(self.review.base()[key], base[key])

    def test_picker_label_resolves_by_known_code(self):
        from scripts.catalog.session_links import SessionLinks
        links = SessionLinks([course()])
        self.assertEqual(links.split(["INSTRUKTÖRSKURS 1 · MAHGK9090001"]),
                         (["MAHGK9090001"], []))

    def test_reopen_replays_later_reviews(self):
        first = self.upload(1,[course()])
        self.decide("reject")
        self.upload(2,sessions=[session("MAHGK9090001")])
        self.decide()
        interim = self.review.base()
        self.assertFalse(interim["courses"][0]["har_kursplan"])
        self.assertEqual(interim["sessions"][0]["canonical_kurskoder"],["MAHGK9090001"])
        self.review.select(self.review.state()["revision"],name="renamed.pdf",content=(self.root/"1.pdf").read_bytes())
        self.assertEqual(self.review.state()["current"]["sha256"],first)
        self.assertEqual(self.review.state()["package"]["items"][0]["decision"]["action"],"reject")
        self.decide()
        base=self.review.base()
        self.assertEqual(len(base["history"]),2)
        self.assertEqual(len(base["courses"]), 1)
        self.assertTrue(base["courses"][0]["har_kursplan"])
        self.assertEqual(base["sessions"][0]["canonical_kurskoder"],["MAHGK9090001"])
        self.assertNotIn("olosta_kurskoder",base["sessions"][0])

    def test_accepted_schedule_creates_only_missing_courses_and_later_upgrades(self):
        events = []
        for index, (name, code) in enumerate([
            ("Skyddsvakt", None),
            ("Skyddsvakt grundutbildning (Skvakt GU)", "UND424ISF45"),
            ("IK Skyddsvakt (IK Skvakt)", "UNDGK311SF11"),
            ("Avvisad", "MAHGK9090002"),
        ]):
            event = session(code)
            event.kursbenamning = name
            event.startdatum = f"2027-01-0{index+1}"
            events.append(event)
        self.upload(1, sessions=events)
        for index, item in enumerate(self.review.state()["package"]["items"]):
            row = item["candidate"]
            if not index:
                row["canonical_kurskoder"] = ["UND424ISF45"]
            self.change("save", id=item["id"], decision=dict(
                action="reject" if index == 3 else "accept", row=row, marks=[]))
        self.change("finish")
        base = self.review.base()
        self.assertEqual({c["canonical_kurskod"]: c["kursbenamning"] for c in base["courses"]},
                         {"UND424ISF45": "Skyddsvakt grundutbildning", "UNDGK311SF11": "IK Skyddsvakt"})
        self.assertFalse(any(c["har_kursplan"] for c in base["courses"]))
        self.assertEqual([s["canonical_kurskod"] for s in base["sessions"]],
                         ["UND424ISF45", "UND424ISF45", "UNDGK311SF11"])
        syllabus = course("UNDGK311SF11")
        syllabus.kursbenamning = "IK Skyddsvakt"
        syllabus.syfte = "Utbilda instruktörer."
        self.upload(2, courses=[syllabus])
        self.decide(target="UNDGK311SF11")
        base = self.review.base()
        self.assertEqual(len(base["courses"]), 2)
        upgraded = next(c for c in base["courses"] if c["canonical_kurskod"] == "UNDGK311SF11")
        self.assertTrue(upgraded["har_kursplan"])
        self.assertEqual(upgraded["syfte"], syllabus.syfte)
        self.assertEqual(upgraded["kallor"], ["1.pdf", "2.pdf"])

    def test_sparse_schedule_rows_use_course_week_for_evidence(self):
        rows = []
        for week, text in [("610", "V603; V604"), ("636", "V629; V630")]:
            row = session()
            row.kursbenamning = "Skyddsvakt"
            row.vecka = week
            row.datum_raw = text
            rows.append(row)
        with patch("scripts.review.actions.page_text", return_value=[
            "Skyddsvakt grundutbildning", "610 Skyddsvakt V603 V604", "636 Skyddsvakt V629 V630"]):
            self.upload(1, sessions=rows)
        items = self.review.state()["package"]["items"]
        self.assertEqual([i["page"] for i in items], [2, 3])
        for item, original in zip(items, rows):
            self.assertIn("vecka", item["flags"])
            self.assertEqual(item["candidate"]["ansokan_raw"], original.datum_raw)
            self.assertIsNone(item["candidate"]["datum_raw"])
            self.assertIsNone(item["candidate"]["startdatum"])

    def test_current_combined_schedule_proposes_and_reuses_aliases(self):
        pairs = {"ÄMPGK726V110": "MAHGK9090001", "ÄMPFK726V111": "MAHFK2011553"}
        for n, code in enumerate(pairs.values(), 1):
            c = course(code)
            c.kursbenamning = f"Instruktörskurs {n}"
            self.upload(n, [c])
            self.decide()
        raw = "\n".join(pairs)
        events = []
        for month in ("03", "06", "10"):
            event = session(raw)
            event.kursbenamning = "Instruktörskurs 1 + 2"
            event.startdatum = f"2027-{month}-14"
            events.append(event)
        with patch("scripts.catalog.session_matching.combined_aliases", return_value={}):
            digest = self.upload(3, sessions=events)
            state = self.review.state()
            self.assertFalse(state["package"]["items"][0].get("alias_pairs"))
        path = self.review.package_path(state["current"], None)
        before = self.review.read_package(path)
        items = self.review.state()["package"]["items"]
        self.assertEqual(before, self.review.read_package(path))
        self.assertEqual([i["alias_pairs"] for i in items], [pairs] * 3)
        for index in range(3):
            item = self.review.state()["package"]["items"][index]
            row = item["candidate"]
            self.assertEqual(row["canonical_kurskoder"], list(pairs.values()))
            self.assertEqual(bool(item.get("alias_pairs")), index == 0)
            if not index:
                with self.assertRaisesRegex(ValueError, "Kurskopplingarna"):
                    self.change("save", id=item["id"], decision=dict(action="accept", alias=True,
                                row=dict(row, canonical_kurskoder=list(reversed(row["canonical_kurskoder"])))))
            self.change("save", id=item["id"], decision=dict(action="accept", row=row, alias=index==0, marks=[]))
        self.change("finish")
        catalog = self.review.base()
        self.assertEqual(len(catalog["courses"]), 2)
        self.assertEqual([c["alternativa_kurskoder"] for c in catalog["courses"]], [[a] for a in pairs])
        self.assertEqual([s["raw_kurskod"] for s in catalog["sessions"]], [raw] * 3)
        self.assertEqual([s["canonical_kurskoder"] for s in catalog["sessions"]], [list(pairs.values())] * 3)
        self.change("reopen", sha256=digest)
        self.change("finish")
        self.assertEqual(self.review.base()["courses"], catalog["courses"])

    def test_alias_and_read_only_source(self):
        self.upload(1,[course()])
        self.decide()
        self.upload(2,sessions=[session("ÄMPGK726V110")])
        item=self.review.state()["package"]["items"][0]
        with self.assertRaises(ValueError):
            self.change("save",id=item["id"],decision=dict(action="accept",row=dict(item["candidate"],raw_kurskod="other")))
        self.decide(alias=True)
        base=self.review.base()
        self.assertIn("ÄMPGK726V110",base["courses"][0]["alternativa_kurskoder"])
        self.assertEqual(base["sessions"][0]["raw_kurskod"],"ÄMPGK726V110")
        self.assertEqual(base["sessions"][0]["canonical_kurskod"],"MAHGK9090001")

    def test_abbreviations_preserve_levels(self):
        for name in ("IK1","Instruktörskurs 1 (IK1)","IK 1"):
            row=session()
            row.kursbenamning=name
            link_courses(row,[course()])
            self.assertEqual(row.canonical_kurskod,"MAHGK9090001")
        row.kursbenamning="IK 2"
        link_courses(row,[course()])
        self.assertFalse(row.canonical_kurskoder)

    def test_schedule_capitals_do_not_create_a_new_syllabus(self):
        existing = course()
        existing.kursbenamning = "Stabschefskurs"
        self.upload(1, [existing])
        self.decide()
        event = session(existing.canonical_kurskod)
        event.kursbenamning = "STABSCHEFSKURS"
        self.upload(2, sessions=[event])
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["kind"], "sessions")
        self.assertEqual(item["source_link"]["kursbenamning"], "STABSCHEFSKURS")
        self.assertEqual(item["candidate"]["kursbenamning"], "Stabschefskurs")
        self.assertEqual(item["candidate"]["canonical_kurskoder"], [existing.canonical_kurskod])
        self.decide()
        self.assertEqual(len(self.review.base()["courses"]), 1)
        directory = Path(stage(self.root)["directory"])
        saved, = self.review.preview()["sessions"]
        self.assertEqual(saved["kursbenamning"], "Stabschefskurs")
        self.assertTrue((directory / "courses.json").exists())

    @patch("scripts.review.actions.page_text", return_value=["Kursnamn Vecka Kursstart FFU N8 545 ESO"])
    def test_eso_and_printed_abbreviation_in_cached_schedule(self, pages):
        event = session()
        event.kursbenamning = "Ffu N8"
        event.ar = 2025
        event.vecka = "545"
        event.datum_raw = "ESO"
        self.upload(1, sessions=[event])
        item, = self.review.state()["package"]["items"]
        row = item["candidate"]
        self.assertEqual(row["kursbenamning"], "FFU N8")
        self.assertEqual((row["startdatum"], row["slutdatum"]), ("2025-11-03", "2025-11-09"))
        self.assertIn("Beräknat från kursvecka", item["flags"]["startdatum"])

    def test_uppercase_syllabus_and_acronyms(self):
        from scripts.catalog.session_links import course_title
        self.assertEqual(course_title("GK ÖLAK"), "GK ÖLAK")
        self.assertEqual(course_title("GK ölak"), "GK ÖLAK")
        self.assertEqual(course_title("IK SUSA", "IK susa"), "IK SUSA")
        self.assertEqual(course_title("IK susa (del 1)"), "IK SUSA (del 1)")
        self.assertEqual(course_title("FK ABCD"), "FK ABCD")
        self.assertEqual(course_title("FFU N8"), "FFU N8")
        self.assertEqual(course_title("FFU N8", "Ffu N8"), "FFU N8")
        self.assertEqual(course_title("KURS FÖR XYZ N7"), "Kurs för XYZ N7")
        self.assertEqual(course_title("LEDARSKAP OCH SJÄLVKÄNNEDOM (LoS)"), "Ledarskap och självkännedom (LoS)")
        self.assertEqual(course_title("NY KURS FÖR HVSS"), "Ny kurs för HvSS")
        self.assertEqual(course_title("GK UNDERRÄTTELSETJÄNST HV", "GK Underrättelsetjänst HV"),
                         "GK Underrättelsetjänst HV")
        self.assertEqual(course_title("KURS DEL 2", "Kurs del 1"), "Kurs del 2")
        prior = course()
        self.upload(1, [prior])
        self.decide()
        copy = course()
        copy.kursbenamning = prior.kursbenamning.upper()
        self.upload(2, [copy])
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["matches"], [prior.canonical_kurskod])
        self.assertEqual(item["candidate"]["kursbenamning"], prior.kursbenamning)
        self.assertNotIn("advice", item)

    @patch("scripts.importer.reconcile.ask")
    def test_compare_on_import_latest_wins_after_conflict_review(self, ask):
        old = course()
        old.syfte = "Tidigare."
        old.kurslitteratur = ["Handbok"]
        old.omfattning.dagar = 3
        self.upload(1, [old])
        self.decide()
        ask.assert_not_called()
        new = course()
        new.syfte = "Senaste."
        new.omfattning.dagar = 5
        ask.side_effect = group_reply(match=old.canonical_kurskod, reason="Ändrat mål.",
            conflicting_fields=["syfte", "okänd"], uncertain_fields=[])
        self.upload(2, [new])
        ask.assert_called_once()
        payload = next(iter(json.loads(ask.call_args.args[-1]).values()))
        self.assertEqual(payload["source"]["syfte"], "Senaste.")
        self.assertEqual(payload["choices"][old.canonical_kurskod]["syfte"], "Tidigare.")
        item = self.review.state()["package"]["items"][0]
        self.assertEqual(item["advice"]["target"], old.canonical_kurskod)
        self.assertEqual(item["advice"]["conflicting_fields"], ["omfattning", "syfte"])
        self.assertEqual(item["advice"]["merges"], {})
        with self.assertRaises(ValueError):
            self.change("bulk", ids=[item["id"]])
        with self.assertRaisesRegex(ValueError, "motsägelserna"):
            self.decide(target=old.canonical_kurskod)
        self.decide(target=old.canonical_kurskod, confirmed=True)
        saved, = self.review.base()["courses"]
        self.assertEqual(saved["syfte"], "Senaste.")
        self.assertEqual(saved["omfattning"]["dagar"], 5)
        self.assertEqual(saved["kurslitteratur"], ["Handbok"])

    @patch("scripts.importer.reconcile.ask")
    def test_skip_unchanged_then_compare_code_change_and_correction(self, ask):
        self.upload(1, [course()])
        self.decide()
        code = course().canonical_kurskod
        self.upload(2, [course()])
        ask.assert_not_called()
        self.decide(target=code)
        ask.side_effect = group_reply(match=code, reason="Nytt kursnummer.", uncertain_fields=[])
        updated = course("MAHGK9090002")
        self.upload(3, [updated])
        self.assertEqual(self.review.state()["package"]["items"][0]["advice"]["match"], code)
        self.decide(target=code)
        self.upload(4, [updated])
        self.assertEqual(ask.call_count, 2)
        corrections = next(iter(json.loads(ask.call_args.args[-1]).values()))["corrections"]
        self.assertIn("code:" + updated.canonical_kurskod, corrections)

    def test_failed_comparison_preserves_review_and_local_conflicts(self):
        old = course()
        old.omfattning.timmar = 12
        self.upload(1, [old])
        self.decide()
        old.omfattning.timmar = 22
        self.upload(2, [old])
        item, = self.review.state()["package"]["items"]
        self.assertTrue(item["advice"]["unavailable"])
        self.assertIn("omfattning", item["advice"]["conflicting_fields"])

    @patch("scripts.importer.reconcile.ask")
    def test_compare_session_update_and_preserve_printed_code(self, ask):
        self.upload(1, [course()])
        self.decide()
        event = session(course().canonical_kurskod)
        event.startdatum = "2027-05-01"
        event.ort = "Uppsala"
        self.upload(2, sessions=[event])
        self.decide()
        ask.assert_not_called()
        key = self.review.base()["sessions"][0]["session_id"]
        event.ort = "Stockholm"
        ask.side_effect = group_reply(match=key, reason="Samma kurstillfälle.", uncertain_fields=[])
        self.upload(3, sessions=[event])
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["advice"]["target"], key)
        self.assertEqual(item["advice"]["conflicting_fields"], ["ort"])
        self.decide(target=key, confirmed=True)
        saved, = self.review.base()["sessions"]
        self.assertEqual(saved["ort"], "Stockholm")
        self.assertEqual(saved["raw_kurskod"], event.raw_kurskod)

    def test_manual_ai_assessment_selects_session_and_checks_its_conflicts(self):
        self.upload(1, [course()])
        self.decide()
        event = session(course().canonical_kurskod)
        event.startdatum = "2027-05-01"
        event.ort = "Uppsala"
        self.upload(2, sessions=[event])
        self.decide()
        key = self.review.base()["sessions"][0]["session_id"]
        event.ort = "Stockholm"
        self.upload(3, sessions=[event])
        item, = self.review.state()["package"]["items"]
        answer = Suggestion(match=key, reason="Samma kurstillfälle.", uncertain_fields=[])
        with patch("scripts.importer.extract.ask", return_value=answer):
            self.change("advise", id=item["id"], target="")
        item, = self.review.state()["package"]["items"]
        self.assertEqual(item["advice"]["target"], key)
        self.assertIn("ort", item["advice"]["conflicting_fields"])
        self.assertNotIn("decision", item)

    @patch("scripts.importer.reconcile.ask")
    def test_ambiguous_match_needs_a_human_choice(self, ask):
        self.upload(1, [course(), course("MAHGK9090002")])
        for item in self.review.state()["package"]["items"]:
            self.change("save", id=item["id"], decision=dict(action="accept", row=item["candidate"]))
        self.change("finish")
        ask.side_effect = group_reply(match=None, reason="Två alternativ.", uncertain_fields=[])
        self.upload(2, [course("MAHGK9090003")])
        item, = self.review.state()["package"]["items"]
        self.assertEqual(len(next(iter(json.loads(ask.call_args.args[-1]).values()))["choices"]), 2)
        self.assertEqual(item["advice"]["target"], "")
        self.assertIn("kursbenamning", item["advice"]["uncertain_fields"])

    @patch("scripts.importer.extract.ask")
    def test_only_verbatim_merges_are_offered(self,ask):
        ask.return_value=Suggestion(match="C",reason="Samma kurs",uncertain_fields=[],
            merges=[MergeText(field="syfte",fragments=["Gammal.","Ny."]),
                    MergeText(field="innehall",fragments=["Gammal.","Påhittad."])])
        answer=advise(self.root,{"candidate":dict(kursbenamning="Test",syfte="Ny.",innehall="Ny.")},
                      {"C":dict(syfte="Gammal.",innehall="Gammal.")},{},target="C")
        self.assertEqual(answer["merges"],{"syfte":"Gammal. Ny."})
