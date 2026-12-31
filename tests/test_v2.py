"""V2 never opens the checkout's catalog or calls a live model in tests."""
import csv
import shutil
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import pypdfium2 as pdfium

from scripts import build_site
from scripts.review import preview_marks
from scripts.catalog.rules import schedule_heading
from scripts.catalog.baseline import deserialize, serialize
from scripts.catalog.common import fingerprint, write_json
from scripts.catalog.models import Course, Session
from scripts.catalog.__main__ import audit
from scripts.review.audit import findings
from scripts.publication.contracts import Part, schemas, validate
from scripts.catalog.dates import infer_dates, period_hint, week_window
from scripts.importer.evidence import facts
from scripts.publication.exchange import csv_export, csv_preview, current, publish, stage
from scripts.publication.projection import project, read_public, site_catalog
from scripts.importer.reconcile import GroupAnswer, reconcile
from scripts.retrieval.candidates import schedule_alternatives
from scripts.catalog.store import EMPTY, commit, connection, load_public, verify_backup
from scripts.review.workspace import SQLiteReview


def course(code="AAA123456789", **fields):
    return Course(canonical_kurskod=code, kursbenamning="Övningskurs", kursgrupp="Övrigt", **fields).model_dump()


def session(**fields):
    return Session(session_id="test", canonical_kurskod="AAA123456789", canonical_kurskoder=["AAA123456789"],
                   raw_kurskod="AAA123456789", kursbenamning="Övningskurs", ar=2027, region="MR M",
                   ansokningsstatus="unknown", **fields).model_dump()


class Contracts(unittest.TestCase):
    def test_plausible_dates_take_precedence_over_printed_week(self):
        examples = [("2027-04-04","2027-04-07","714","713–714"),
                    ("2027-11-01","2027-11-11","745-746","744–745"),
                    ("2027-07-26","2028-01-30","830-\n804","730–804"),
                    ("2027-01-01","2027-01-03","701","653")]
        for start,end,week,expected in examples:
            row = session(startdatum=start,slutdatum=end,vecka=week)
            raw = dict(courses=[course()],sessions=[row])
            pair = project(raw,{})
            self.assertNotIn("vecka",pair[1][0].model_dump_json())
            self.assertEqual(site_catalog(*pair)["sessions"][0]["vecka"],expected)
            issues = findings(raw)
            self.assertEqual([(i["priority"],i["proposal"]) for i in issues],[(3,expected)])
            self.assertEqual(row["vecka"],week)

    def test_invalid_month_requires_duration_and_week_support(self):
        row = dict(session(startdatum="2026-07-06",slutdatum="2026-08-16",vecka="628-629"),ar=2026)
        raw = dict(courses=[course(omfattning={"dagar":10})],sessions=[row])
        issue, = findings(raw)
        self.assertEqual(issue["proposal"]["slutdatum"],"2026-07-16")
        self.assertEqual(row["slutdatum"],"2026-08-16")
        raw["courses"] = [course()]
        self.assertIsNone(findings(raw)[0]["proposal"])

    def test_deadline_and_other_registration_support_start_only(self):
        row = session(startdatum="2027-08-12",slutdatum="2027-11-12",vecka="745",
                      sista_ansokningsdag="2027-08-20")
        other = dict(row,session_id="other",startdatum="2027-11-08")
        data = dict(courses=[course()],sessions=[row,other])
        issue, = findings(data)
        self.assertEqual(issue["proposal"],dict(startdatum="2027-11-08",slutdatum="2027-11-12"))
        self.assertEqual(issue["candidates"],["other"])
        self.assertEqual(issue["deadline"],"2027-08-20")
        other["malgrupp"],row["malgrupp"] = "A","B"
        self.assertFalse(any(i["proposal"] for i in findings(data)))
        data["sessions"][1] = dict(other,malgrupp="B",startdatum="2027-02-01",slutdatum="2027-02-05",
                                   sista_ansokningsdag=None,vecka="705")
        self.assertEqual(findings(data)[0]["proposal"]["startdatum"],"2027-11-08")

    def test_syllabus_evidence_without_literal_heading(self):
        row = course(har_kursplan=False,syfte="Mål",innehall="Innehåll",
                     forkunskapskrav_strukturerad={"ovriga_krav":["Avtal"]})
        doc = dict(courses=[row],sessions=[])
        self.assertIs(findings(doc)[0]["proposal"],True)
        self.assertTrue(reconcile(doc,EMPTY,"program.pdf",[])["items"][0]["candidate"]["har_kursplan"])
        self.assertFalse(row["har_kursplan"])

    def test_calendar_match_requires_title_level_and_compatible_audience(self):
        row = session(startdatum="2027-04-04",slutdatum="2027-04-08",malgrupp="A")
        row["kursbenamning"] = "Fordonsutbildning 2"
        other = dict(row,kursbenamning="Fordonutbildning 2",canonical_kurskoder=["BBB123456789"])
        self.assertEqual(schedule_alternatives(row,[other]),["test"])
        for change in (dict(malgrupp="B"),dict(kursbenamning="Fordonsutbildning 3"),
                       dict(startdatum="2027-04-05"),dict(region="MR S")):
            self.assertFalse(schedule_alternatives(row,[{**other,**change}]))

    def test_partial_description_is_preserved(self):
        pair = project(dict(courses=[course(har_kursplan=False,syfte="Syfte")],sessions=[]),{})
        row, = site_catalog(*pair)["courses"]
        self.assertEqual(row["syfte"],"Syfte")
        self.assertFalse(row["har_kursplan"])

    def test_multiple_meetings_and_undated_study(self):
        parts = [dict(benamning="Del 1",startdatum="2027-04-08",slutdatum="2027-04-11",dagar=4),
                 dict(benamning="Del 2",startdatum="2027-06-11",slutdatum="2027-06-13",dagar=3),
                 dict(benamning="Distans",dagar=8)]
        raw = dict(courses=[course()],sessions=[session(delar=parts,ort="HvSS")])
        pair = project(raw,{})
        row, = site_catalog(*pair)["sessions"]
        self.assertEqual((row["startdatum"],row["slutdatum"]),("2027-04-08","2027-06-13"))
        self.assertEqual(sum(p["dagar"] for p in row["delar"]),15)
        self.assertEqual(row["delar"][2]["form"],"distans")
        self.assertIsNone(row["delar"][2]["startdatum"])

    def test_calendar_boundaries(self):
        for year, week, expected in [(2026, "653–701", ("2026-12-28", "2027-01-10")),
                                     (2026, "603–604", ("2026-01-12", "2026-01-25")),
                                     (2027, "714", ("2027-04-05", "2027-04-11"))]:
            self.assertEqual(tuple(map(str, week_window(week, year))), expected)
        for text in ("753","754","700","714-615","614","v714; v718"):
            with self.assertRaises(ValueError):
                week_window(text, 2027)
        self.assertEqual(infer_dates(dict(vecka="714",startdatum="2027-04-08"),2027),
                         ({"slutdatum":"2027-04-11"}, None))
        self.assertFalse(infer_dates(dict(vecka="714",startdatum="2027-04-01"),2027)[0])
        self.assertFalse(infer_dates(dict(vecka="714",datum_raw="V703; V704"),2027)[0])
        self.assertEqual(period_hint("ESO Nov 2027",2027),"2027-11")

    def test_immutable_observations(self):
        doc = dict(courses=[],sessions=[session(vecka="714",datum_raw="ESO")])
        pages = ["Kurskod: BBB123456789 Kursbenämning: Annan kurs Kursgrupp: Övrigt"]
        prepared, obs, flags = facts(doc,pages,"digest","model")
        self.assertIsNone(obs[0]["raw"]["startdatum"])
        self.assertIsNone(doc["sessions"][0]["startdatum"])
        self.assertEqual(prepared["sessions"][0]["startdatum"],"2027-04-05")
        self.assertIn("missing_syllabus",[flag["kind"] for flag in flags])

    def test_nested_dates_and_legacy_reader(self):
        old = dict(startdatum="2027-04-05", startdatum_kalla="vecka", slutdatum="2027-04-11")
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            write_json(folder / "courses.json", [])
            write_json(folder / "sessions.json", [dict(id="s", variant_ids=[], region="M",
                                                       kursbenamning="Test", delar=[old])])
            pair = read_public(folder)
        part = pair[1][0].delar[0]
        self.assertEqual(part.model_dump(exclude_none=True, exclude_defaults=True), {
            "startdatum": {"datum":"2027-04-05", "kalla":"vecka"},
            "slutdatum": {"datum":"2027-04-11"},
        })
        row = site_catalog(*pair)["sessions"][0]
        self.assertEqual({key: row[key] for key in old}, old)
        baseline = serialize(pair)
        saved = baseline["sessions"]["s"]["delar"][0]
        self.assertEqual({key: saved[key] for key in old}, old)
        self.assertEqual(deserialize(baseline), pair)

    def test_public_validation(self):
        for invalid in [dict(startdatum={"datum":"2027-04-10"},slutdatum={"datum":"2027-04-08"}),
                        dict(startdatum={"datum":"2027-11-01"},period="2027-11"),
                        dict(startdatum="2027-04-10"),
                        dict(startdatum={"kalla":"vecka"}),
                        dict(startdatum={"datum":"2027-02-29"}),
                        dict(startdatum={"datum":"2027-04-10","kalla":"other"}),
                        dict(startdatum_kalla="vecka"),dict(vecka="714")]:
            with self.assertRaises(ValueError):
                Part(**invalid)
        courses,sessions = project(dict(courses=[course()],sessions=[session()]),{})
        with self.assertRaises(ValueError):
            validate([],sessions)
        courses[0].kursplan.syfte = "a@example.org"
        with self.assertRaises(ValueError):
            validate(courses,sessions)

    def test_alias_promotion_and_registration(self):
        mapping = {}
        before = project(dict(courses=[course()],sessions=[]),mapping)[0][0]
        changed = course("BBB123456789",alternativa_kurskoder=["AAA123456789"])
        row = session()
        row.update(canonical_kurskod="BBB123456789",canonical_kurskoder=["BBB123456789"])
        courses, sessions = project(dict(courses=[changed],sessions=[row]),mapping)
        self.assertEqual(courses[0].id,before.id)
        self.assertEqual(sessions[0].registreringskoder,{before.varianter[0].id:"AAA123456789"})

    def test_schemas_current(self):
        with tempfile.TemporaryDirectory() as temp:
            schemas(Path(temp))
            for name in ("courses.schema.json","sessions.schema.json","relationships.schema.json"):
                saved = Path(__file__).resolve().parents[1] / "schemas/v2" / name
                self.assertEqual(json.loads((Path(temp)/name).read_bytes()),json.loads(saved.read_bytes()))

    def test_group_answer_must_cite_real_observation(self):
        base = dict(EMPTY,courses=[course(syfte="Före")])
        doc = dict(courses=[course(syfte="Efter")],sessions=[])
        def reply(cache, schema, instruction, content):
            request = json.loads(content)
            key, = request
            self.assertTrue(request[key]["previous"])
            return GroupAnswer(results=[dict(id=key,match="AAA123456789",course_codes=[],conflicting_fields=[],
                                             uncertain_fields=[],reason="test",evidence=["fabricated"])])
        with tempfile.TemporaryDirectory() as tmp, patch("scripts.importer.reconcile.ask",side_effect=reply) as ask:
            package = reconcile(doc,base,"test.pdf",[],root=Path(tmp),report=lambda *a,**k:None,
                                prior={"AAA123456789":{"changed":["syfte"]}})
            ask.assert_called_once()
            self.assertTrue(package["items"][0]["advice"]["unavailable"])


class ReviewRoundTrip(unittest.TestCase):
    def test_sunday_is_an_estimate_until_review_and_traced_after_confirmation(self):
        rows = [session(startdatum="2027-04-03",slutdatum="2027-03-26",vecka="713-714"),
                session(startdatum="2027-09-11",slutdatum="2027-09-11",vecka="736-737")]
        self.upload(courses=[],sessions=rows)
        for item, expected in zip(self.review.state()["package"]["items"],["2027-04-11","2027-09-19"]):
            self.assertEqual(item["suggested_dates"]["slutdatum"],expected)
            self.assertNotEqual(item["candidate"]["slutdatum"],expected)
            decision = dict(action="accept",marks=[],row=dict(item["candidate"],slutdatum=expected))
            with self.assertRaisesRegex(ValueError,"bekräfta"):
                self.change("save",id=item["id"],decision=decision)
            self.change("save",id=item["id"],decision=dict(decision,confirmed=True))
        self.change("finish")
        for event in current(self.root)[1][1]:
            self.assertEqual(event.delar[0].startdatum.kalla,"tryckt")
            self.assertEqual(event.delar[0].slutdatum.kalla,"vecka")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("scripts.importer.extract.ask",side_effect=RuntimeError("Offline")))
        self.enterContext(patch("scripts.importer.reconcile.ask",side_effect=RuntimeError("Offline")))
        self.review = SQLiteReview(self.root)

    def change(self, action, **opts):
        if action == "finish" and self.review.state()["current"].get("version"):
            opts.update(impact=self.review.impact(self.review.state()["revision"])["token"])
        self.review.change(dict(action=action,revision=self.review.state()["revision"],**opts))

    def upload(self, n=1, **rows):
        pdf = self.root / f"{n}.pdf"
        with pdfium.PdfDocument.new() as doc:
            doc.new_page(200+n,300)
            doc.save(pdf)
        self.review.select(self.review.state()["revision"],name=pdf.name,content=pdf.read_bytes())
        with patch("scripts.importer.reconcile.extract_document",return_value=dict(origin="fixture",**rows)):
            self.change("prepare")
        return self.review.state()["current"]["sha256"]

    def decide(self, action="accept"):
        for item in self.review.state()["package"]["items"]:
            self.change("save",id=item["id"],decision=dict(action=action,row=item["candidate"],marks=[],confirmed=True))
        self.change("finish")

    def complete(self):
        digest = self.upload(courses=[course()],sessions=[session(vecka="714",datum_raw="ESO")])
        self.decide()
        return digest

    def test_history_stale_revision_and_backup(self):
        original = self.review.state()["revision"]
        digest = self.complete()
        self.assertFalse((self.root/".review/catalog.json").exists())
        self.assertFalse((self.root/"data").exists())
        self.assertIsNone(self.review.state()["current"])
        with self.assertRaises(ValueError):
            self.review.change(dict(action="close",revision=original))
        with self.assertRaises(ValueError):
            commit(self.review.path,self.review.base(),{},fingerprint(EMPTY))
        pair = current(self.root)[1]
        self.assertEqual(pair[1][0].delar[0].startdatum.kalla,"vecka")
        self.assertEqual(self.review.preview()["sessions"][0]["startdatum"],"2027-04-05")
        backup, = self.review.backups.glob("*.sqlite3")
        self.assertEqual(verify_backup(backup,self.root/"copy.sqlite3"),pair)
        self.change("reopen",sha256=digest)
        self.decide("reject")
        self.assertEqual(self.review.preview()["sessions"],[])
        self.assertEqual(len(audit(self.root)["issues"]),2)
        with connection(self.review.path,readonly=True) as db:
            self.assertEqual(load_public(db,1),pair)
            self.assertEqual(db.execute("SELECT count(*) FROM observation").fetchone()[0],2)
            self.assertGreater(db.execute("SELECT count(*) FROM field_evidence").fetchone()[0],0)
        self.change("reopen",sha256=digest)
        self.decide()
        self.assertEqual(current(self.root)[1],pair)
        self.assertEqual(len(self.review.base()["history"]),1)
        backup.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            verify_backup(backup,self.root/"copy2.sqlite3")

    def test_second_import_and_rollback(self):
        digest = self.complete()
        (self.review.folder/"pdf"/digest/"1.pdf").unlink()
        self.upload(2,courses=[course(syfte="Ny version")],sessions=[])
        item, = self.review.state()["package"]["items"]
        self.assertIn("AAA123456789",item["prior"])
        self.change("save",id=item["id"],decision=dict(action="accept",row=item["candidate"],marks=[],
                                                      target="AAA123456789",confirmed=True))
        before = self.review.base()
        with patch("scripts.catalog.store.save_public",side_effect=ValueError("broken")), self.assertRaises(ValueError):
            self.change("finish")
        self.assertEqual(before,self.review.base())
        self.assertTrue(self.review.state()["current"])
        self.change("finish")
        after = self.review.base()
        self.assertEqual(len(after["sessions"]),1)
        self.assertEqual(after["courses"][0]["syfte"],"Ny version")

    def test_reopening_requires_impact_confirmation(self):
        first = self.complete()
        self.upload(2,courses=[],sessions=[session(startdatum="2027-12-01",slutdatum="2027-12-03")])
        self.decide()
        self.change("reopen",sha256=first)
        old = self.review.base()
        row = self.review.state()["package"]["items"][-1]
        self.change("save",id=row["id"],decision=dict(action="reject"))
        rev = self.review.state()["revision"]
        report = self.review.impact(rev)
        self.assertEqual(report["later"],["2.pdf"])
        self.assertTrue(any(r["op"]=="Tas bort" for r in report["effects"]))
        with self.assertRaises(ValueError):
            self.review.change(dict(action="finish",revision=rev))
        self.assertEqual(self.review.base(),old)
        self.change("finish")
        self.assertEqual(len(self.review.base()["sessions"]),1)

    def audience_rows(self):
        rows = []
        for day in range(1,12):
            row = session(startdatum=f"2027-04-{day:02}",slutdatum=f"2027-04-{day:02}")
            row.update(raw_kurskod="GK2-FÖM 424L0036 (sjv)\nGK2-FÖM 524L0037 (leg.ssk/läkare)",
                       canonical_kurskod="",canonical_kurskoder=[],kursbenamning="GK2 DNBI Krigssjukvård")
            rows.append(row)
        return rows

    def test_audience_registration_links(self):
        page = "Kontakt\nSjukvårdsutbildningar\nKURSKOD KURSBENÄMNING VECKA\nGK2 DNBI Krigssjukvård"
        with patch("scripts.review.actions.page_text", return_value=[""]*5+[page]):
            self.upload(courses=[],sessions=self.audience_rows())
        self.decide()
        courses,sessions = current(self.root)[1]
        self.assertEqual((len(courses),len(courses[0].varianter),len(sessions)),(1,2,22))
        self.assertEqual(courses[0].kursgrupp,"Sjukvårdsutbildningar")
        for row in self.review.preview()["sessions"]:
            self.assertEqual(len(row["malgruppsalternativ"]),1)
            self.assertNotIn(row["canonical_kurskoder"][0],row["malgruppsalternativ"])

    def test_schedule_heading_scoped_to_table(self):
        text = ("Musikutbildningar\nKurskod Kursnamn\nFörsta\n"
                "Sjukvårdskurser\nKurskod Kursbenämning\nAndra\n"
                "Okänt\nKurskod Kursnamn\nTredje")
        self.assertEqual(schedule_heading(text,text.index("Första")),"Musikutbildningar")
        self.assertEqual(schedule_heading(text,text.index("Andra")),"Sjukvårdsutbildningar")
        self.assertIsNone(schedule_heading(text,text.index("Tredje")))
        self.assertIsNone(schedule_heading(text,0))

    def mark(self,action,**opts):
        return preview_marks.change(self.review,dict(action=action,revision=preview_marks.state(self.review)["revision"],**opts))

    def test_direct_shared_course_correction(self):
        digest = self.upload(courses=[],sessions=self.audience_rows()[:1])
        self.decide()
        group = "Sjukvårdsutbildningar"
        for target in preview_marks.state(self.review)["targets"]:
            if target.startswith("courses:"):
                notes = self.mark("save",target=target,field="Kursgrupp",comment=group)
        self.assertEqual(len(notes["marks"]),2)
        key = notes["marks"][0]["id"]
        form = self.mark("edit-form",id=key)
        self.assertEqual(len(form["variants"]),2)
        self.assertEqual(form["selected"],"Kursgrupp")
        request = dict(id=key,section="Kursgrupp",values={"kursgrupp":group})
        plan = self.mark("edit-preview",**request)
        self.assertEqual(plan["resolves"],2)
        self.assertEqual(len(plan["changes"]),2)
        with self.assertRaises(ValueError):
            self.mark("edit-save",**request,token=plan["token"])
        with self.assertRaises(ValueError):
            self.mark("edit-save",**request,token="stale",confirmed=True)
        with patch("scripts.catalog.store.save_public",side_effect=ValueError("failed")), self.assertRaisesRegex(ValueError,"failed"):
            self.mark("edit-save",**request,token=plan["token"],confirmed=True)
        self.assertEqual(preview_marks.state(self.review),notes)
        self.mark("edit-save",**request,token=plan["token"],confirmed=True)
        self.assertTrue(all(m["resolved"] for m in preview_marks.state(self.review)["marks"]))
        self.assertEqual({c["kursgrupp"] for c in self.review.preview()["courses"]},{group})
        with connection(self.review.path,readonly=True) as db:
            self.assertEqual(load_public(db,1)[0][0].kursgrupp,"Övrigt")
        self.change("reopen",sha256=digest)
        with self.assertRaisesRegex(ValueError,"dokumentgranskningen"):
            self.mark("edit-form",target=target)
        self.change("finish")
        self.assertEqual(current(self.root)[1][0][0].kursgrupp,group)

    def test_direct_session_correction(self):
        self.complete()
        state = preview_marks.state(self.review)
        target = next(k for k in state["targets"] if k.startswith("sessions:"))
        with self.assertRaises(ValueError):
            self.mark("edit-preview",target=target,section="Datum",values={"session_id":"bad"})
        with self.assertRaises(ValueError):
            self.mark("edit-preview",target=target,section="Datum",values={"startdatum":"2027-04-15"})
        request = dict(target=target,section="Datum",values={"startdatum":"2027-04-06"})
        plan = self.mark("edit-preview",**request)
        self.mark("edit-save",**request,token=plan["token"],confirmed=True)
        part = current(self.root)[1][1][0].delar[0]
        self.assertEqual((part.startdatum.datum,part.startdatum.kalla),("2027-04-06","granskad"))
        with self.assertRaisesRegex(ValueError,"Ladda om"):
            preview_marks.change(self.review,dict(action="edit-form",target=target,revision=state["revision"]))

    def test_direct_correction_in_later_comparison(self):
        self.complete()
        group = "Sjukvårdsutbildningar"
        request = dict(target="courses:AAA123456789",section="Kursgrupp",values={"kursgrupp":group})
        plan = self.mark("edit-preview",**request)
        self.mark("edit-save",**request,token=plan["token"],confirmed=True)
        self.upload(2,courses=[course()],sessions=[])
        item = self.review.state()["package"]["items"][0]
        self.assertEqual(item["prior"]["AAA123456789"]["corrected"],{"kursgrupp":group})
        self.assertEqual(item["candidate"]["kursgrupp"],group)
        self.change("save",id=item["id"],decision=dict(action="accept",target="AAA123456789",
                    row=item["candidate"],marks=[],confirmed=True))
        self.change("finish")
        page = "Musikutbildningar\nÖvningskurs\nKurskod: AAA123456789"
        with patch("scripts.review.actions.page_text",return_value=[page]):
            self.upload(3,courses=[course()],sessions=[])
        item = self.review.state()["package"]["items"][0]
        self.assertEqual(item["candidate"]["kursgrupp"],"Musikutbildningar")
        self.assertIn("kursgrupp",item["advice"]["conflicting_fields"])
        self.assertEqual(item["category"],"conflict")

    def test_staged_site_and_manual_edits(self):
        self.complete()
        folder = Path(stage(self.root)["directory"])
        self.assertEqual(read_public(folder),current(self.root)[1])
        before = (folder/"sessions.json").read_bytes()
        for private in [b"raw_kurskod",b"1.pdf",b'"ar"',b'"vecka":',b"import_keys",b"kallor",b"review_note"]:
            self.assertNotIn(private,before)
        self.assertFalse(stage(self.root)["diff"]["sessions.json"]["changed"])
        self.assertEqual((folder/"sessions.json").read_bytes(),before)
        output = self.root/"site"
        with patch.object(sys,"argv",["build_site","--data-dir",str(folder),"--output",str(output)]):
            build_site.main()
        self.assertEqual(json.loads((output/"catalog.json").read_bytes()),self.review.preview())
        page = (output/"index.html").read_text(encoding="utf-8")
        url = "https://aviborg.github.io/hvkurs/"
        self.assertIn(f'rel="canonical" href="{url}"', page)
        sitemap = ElementTree.parse(output/"sitemap.xml")
        self.assertEqual(sitemap.findtext("{*}url/{*}loc"), url)
        self.assertIn('href="favicon.svg"', page)
        self.assertTrue((output/"favicon.svg").is_file())
        verification = "googleaf21eb2c32c617b2.html"
        self.assertEqual((output/verification).read_bytes(), (build_site.ROOT/"site"/verification).read_bytes())
        (folder/"sessions.json").write_bytes(b"[]")
        with self.assertRaises(ValueError):
            stage(self.root)

    def test_publish_requires_a_current_unmodified_preview(self):
        self.complete()
        with self.assertRaisesRegex(ValueError,"export"):
            publish(self.root)
        directory = Path(stage(self.root)["directory"])
        data = self.root / "data"
        self.assertFalse(data.exists())
        write_json(data / "courses.json", [course("CCC123456789")])
        write_json(data / "sessions.json", [])
        with self.assertRaises(ValueError):
            build_site.read_catalog(data)
        with self.assertRaises(ValueError):
            SQLiteReview(self.root)
        public, _ = project(dict(courses=[course("CCC123456789")], sessions=[]), {})
        write_json(data / "courses.json", [c.model_dump(exclude_none=True) for c in public])
        self.assertEqual(len(build_site.read_catalog(data)["courses"]), 1)
        with self.assertRaisesRegex(ValueError,"changed since"):
            publish(self.root)
        with self.assertRaisesRegex(ValueError,"sync"):
            stage(self.root)
        self.review = SQLiteReview(self.root)
        stage(self.root)
        previous = (data / "courses.json").read_bytes()
        self.assertTrue(publish(self.root)["changed"])
        self.assertEqual(previous, (directory / "before-publish/courses.json").read_bytes())
        self.assertEqual(build_site.read_catalog(data), self.review.preview())
        self.assertFalse(publish(self.root)["changed"])
        self.upload(2, courses=[course("BBB123456789")], sessions=[])
        self.decide()
        with self.assertRaisesRegex(ValueError, "newer review"):
            publish(self.root)
        stage(self.root)
        (directory / "courses.json").write_bytes(b"[]")
        with self.assertRaisesRegex(ValueError, "staged"):
            publish(self.root)
        self.assertEqual(len(read_public(data)[0]), 2)

    def test_publish_rolls_back_on_third_file_failure(self):
        self.complete()
        data = self.root / "data"
        for name in ("courses.json","sessions.json","relationships.json"):
            write_json(data / name, [])
        self.review = SQLiteReview(self.root)
        stage(self.root)
        replace = Path.replace
        def fail_third(source, dest):
            if dest == data / "relationships.json":
                raise OSError("locked")
            return replace(source, dest)
        with patch.object(Path, "replace", fail_third), self.assertRaisesRegex(OSError, "locked"):
            publish(self.root)
        self.assertEqual(read_public(data), ([], []))

    def checkout(self, name="clone"):
        other = self.root / name
        shutil.copytree(self.root/"data",other/"data")
        return SQLiteReview(other)

    def test_continue_from_published_on_a_second_machine(self):
        self.complete()
        stage(self.root)
        publish(self.root)
        original = current(self.root)[1]
        other = self.checkout()
        self.assertEqual(current(other.root)[1],original)
        self.assertFalse(other.state()["queue"])
        self.assertFalse((other.folder/"pdf").exists())
        self.assertEqual(other.preview(),self.review.preview())
        self.root, self.review = other.root, other
        digest = self.upload(2,courses=[course(syfte="Ny text")],sessions=[])
        item, = self.review.state()["package"]["items"]
        self.assertIn("AAA123456789",item["matches"])
        self.change("save",id=item["id"],decision=dict(action="accept",target="AAA123456789",
                    row=item["candidate"],marks=[],confirmed=True))
        self.change("finish")
        self.change("reopen",sha256=digest)
        self.change("finish")
        stage(self.root)
        publish(self.root)
        pair = read_public(self.root/"data")
        self.assertEqual(pair[0][0].id,original[0][0].id)
        self.assertEqual(pair[0][0].kursplan.syfte,"Ny text")
        self.assertEqual(pair[1],original[1])
        self.assertEqual(current(self.checkout("third").root)[1],pair)

    def test_published_audiences_survive_a_new_import(self):
        self.upload(courses=[],sessions=self.audience_rows()[:1])
        self.decide()
        stage(self.root)
        publish(self.root)
        before = current(self.root)[1]
        self.review = self.checkout()
        self.root = self.review.root
        self.upload(2,courses=[course()],sessions=[])
        self.decide()
        courses,sessions = current(self.root)[1]
        self.assertIn(before[0][0],courses)
        self.assertEqual(before[1],sessions)
        self.assertTrue(all(r["malgruppsalternativ"] for r in self.review.preview()["sessions"]))

    def test_published_references_parts_aliases_and_periods_round_trip(self):
        first, second = "AAA123456789","BBB123456789"
        courses = [course(first,alternativa_kurskoder=["OLD123456789"]),
                   dict(course(second),kursbenamning="Påbyggnad",
                        forkunskapskrav_strukturerad={"kurser":[dict(typ="AND",alternativ=[{"kurskod":first}])]}),
                   dict(course(first+" | "+second),kursbenamning="Kombination"),
                   dict(course("UTAN KOD"),kursbenamning="Utan kod")]
        parts = [dict(benamning="Del 1",startdatum="2027-04-08",slutdatum="2027-04-11",dagar=4),
                 dict(benamning="Distans",dagar=8)]
        sessions = [dict(session(delar=parts),raw_kurskod="OLD123456789"),
                    dict(session(datum_raw="Nov 2027"),session_id="combined",canonical_kurskoder=[first,second])]
        pair = project(dict(courses=courses,sessions=sessions),{})
        for kind, rows in zip(("courses","sessions"),pair):
            write_json(self.root / "data" / (kind+".json"),[r.model_dump(exclude_none=True) for r in rows])
        other = self.checkout()
        self.assertEqual(current(other.root)[1],pair)
        self.assertEqual(read_public(Path(stage(other.root)["directory"])),pair)
        self.assertTrue(any(s.registreringskoder for s in pair[1]))
        self.assertTrue(any(p.period=="2027-11" for s in pair[1] for p in s.delar))

    def test_remote_removal_requires_review_and_active_draft_is_preserved(self):
        self.complete()
        stage(self.root)
        publish(self.root)
        self.upload(2,courses=[course("CCC123456789")],sessions=[])
        draft = self.review.state()["package"]
        write_json(self.root/"data/sessions.json",[])
        self.review = SQLiteReview(self.root)
        self.assertEqual(self.review.state()["package"],draft)
        self.assertIsNone(self.review.state()["sync"])
        self.decide()
        info = self.review.state()["sync"]
        removal, = info["conflicts"]
        self.assertIsNone(removal["published"])
        self.change("sync",token=info["token"],choices={removal["id"]:"local"})
        self.assertEqual(len(current(self.root)[1][1]),1)
        self.assertEqual(len(current(self.root)[1][0]),2)

    def test_missing_or_invalid_published_pair_cannot_reset_workspace(self):
        self.complete()
        stage(self.root)
        publish(self.root)
        before = current(self.root)
        data = self.root / "data"
        write_json(data/"courses.json",[])
        with self.assertRaisesRegex(ValueError,"unknown variant"):
            SQLiteReview(self.root)
        (data/"sessions.json").unlink()
        with self.assertRaisesRegex(ValueError,"Both"):
            SQLiteReview(self.root)
        self.assertEqual(current(self.root),before)

    def test_empty_first_publication_needs_confirmation(self):
        self.complete()
        stage(self.root)
        publish(self.root)
        root = self.root/"clean"
        shutil.copytree(self.root/"data",root/"data")
        self.root = root
        self.review = SQLiteReview(root,empty=True)
        self.assertEqual(self.review.preview()["courses"],[])
        self.upload(2,courses=[course("BBB123456789")],sessions=[])
        self.decide()
        self.assertEqual(len(SQLiteReview(root).base()["courses"]),1)
        stage(root)
        with self.assertRaisesRegex(ValueError,"--replace"):
            publish(root)
        publish(root,replace=True)
        self.assertFalse(publish(root)["changed"])

    def test_sync_incoming_edits_with_local_history_and_conflict(self):
        digest = self.complete()
        stage(self.root)
        publish(self.root)
        other = self.checkout()
        def edit(review, section, **fields):
            req = dict(target="courses:AAA123456789",section=section,values=fields,
                       revision=preview_marks.state(review)["revision"])
            plan = preview_marks.change(review,dict(req,action="edit-preview"))
            preview_marks.change(review,dict(req,action="edit-save",token=plan["token"],confirmed=True))
        edit(other,"Kursplan",syfte="Från andra datorn")
        edit(self.review,"Kursgrupp",kursgrupp="Musikutbildningar")
        stage(other.root)
        publish(other.root)
        shutil.copytree(other.root/"data",self.root/"data",dirs_exist_ok=True)
        with self.assertRaisesRegex(ValueError,"sync"):
            stage(self.root)
        self.review = SQLiteReview(self.root)
        row, = self.review.base()["courses"]
        self.assertEqual((row["syfte"],row["kursgrupp"]),("Från andra datorn","Musikutbildningar"))
        self.change("reopen",sha256=digest)
        self.change("finish")
        self.assertEqual(self.review.base()["courses"][0]["syfte"],"Från andra datorn")
        edit(other,"Kursplan",syfte="Nytt gemensamt")
        edit(self.review,"Kursplan",syfte="Lokalt")
        stage(other.root)
        publish(other.root)
        shutil.copytree(other.root/"data",self.root/"data",dirs_exist_ok=True)
        self.review = SQLiteReview(self.root)
        info = self.review.state()["sync"]
        conflict, = info["conflicts"]
        self.assertEqual(conflict["local"],"Lokalt")
        with self.assertRaises(ValueError):
            self.change("sync",token=info["token"],choices={})
        with self.assertRaises(ValueError):
            self.change("sync",token="stale",choices={conflict["id"]:"local"})
        with self.assertRaises(ValueError):
            stage(self.root)
        self.change("sync",token=info["token"],choices={conflict["id"]:"published"})
        self.assertIsNone(self.review.state()["sync"])
        self.assertEqual(self.review.base()["courses"][0]["syfte"],"Nytt gemensamt")
        stage(self.root)
        publish(self.root)

    def test_csv_preview_does_not_mutate(self):
        digest = self.complete()
        path = self.root/"demo.csv"
        csv_export(self.root,path)
        with path.open(encoding="utf-8-sig",newline="") as f:
            headers,row = list(csv.reader(f,delimiter=";"))
        def save():
            with path.open("w",encoding="utf-8-sig",newline="") as f:
                csv.writer(f,delimiter=";").writerows([headers,row])
        row[headers.index("ort")] = "Malmö"
        save()
        self.assertEqual(csv_preview(self.root,path)["proposals"][0]["proposed"],{"ort":"Malmö"})
        self.assertIsNone(self.review.base()["sessions"][0]["ort"])
        self.change("reopen",sha256=digest)
        self.change("finish")
        with self.assertRaises(ValueError):
            csv_preview(self.root,path)
