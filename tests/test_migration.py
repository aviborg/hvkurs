"""Exercise approval and installation only against synthetic, disposable workspaces."""
import json
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from scripts.catalog import fingerprint, write_json
from scripts.import_queue import file_hash
from scripts.models import Course, Session
from scripts.review import apply_decisions
from scripts.v2.__main__ import audit
from scripts.v2.evaluate import inventory
from scripts.v2.migration import install, prepare, preview
from scripts.v2.migration_ui import server_for
from scripts.v2.store import EMPTY, connection, load_public
from scripts.v2.workspace import database, SQLiteReview


def legacy(root):
    folder = root / ".review"
    name = "Test.pdf"
    code = "AAA123456789"
    course = Course(canonical_kurskod=code, kursbenamning="Testkurs", kallor=[name],
                    kursgrupp="Övrigt", har_kursplan=False, omfattning=dict(dagar=10),
                    syfte="Syfte").model_dump()

    def session(key, week, start, end, **kwargs):
        return Session(session_id=key, canonical_kurskoder=[code], canonical_kurskod=code,
                       raw_kurskod=code, kursbenamning="Testkurs", ar=int(start[:4]), region="MR M",
                       startdatum=start,slutdatum=end,vecka=week,kallor=[name],import_keys=[key],
                       ansokningsstatus="unknown",**kwargs).model_dump()

    deadline = "2027-08-20"
    records = [course,
               session("month","628-629","2026-07-06","2026-08-16"),
               session("estimated","736-737","2027-09-11","2027-09-11"),
               session("first","745","2027-11-08","2027-11-12",sista_ansokningsdag=deadline,malgrupp="Grupp"),
               session("second","745","2027-08-12","2027-11-12",sista_ansokningsdag=deadline,ort="Plats")]
    items = [dict(kind="sessions" if "session_id" in row else "courses",id=fingerprint(row),candidate=row,
                  flags={},matches=[],decision=dict(action="accept",row=row,marks=[])) for row in records]
    pdf = root / name
    pdf.write_bytes(b"%PDF-1.6 test fixture")
    digest = file_hash(pdf)
    saved = folder / "pdf" / digest / name
    saved.parent.mkdir(parents=True)
    pdf.rename(saved)
    package = dict(items=items,sha256=digest,origin="test")
    entry = dict(sha256=digest,name=name,baseline=fingerprint(EMPTY),version=fingerprint(package))
    for value in (EMPTY,package):
        write_json(folder/"history"/(fingerprint(value)+".json"),value)
    rows = apply_decisions(EMPTY,package)
    for kind in ("courses","sessions"):
        write_json(root/"data"/(kind+".json"),rows[kind])
    write_json(folder/"catalog.json",dict(rows,history=[entry],reviewed=[digest]))
    return digest


class Migration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.digest = legacy(self.root)
        self.original = inventory(self.root)
        self.plan = prepare(self.root)
        self.revision = self.plan["revision"]
        self.choices = {i["id"]:("merge" if "merge" in i["actions"] else "accept") for i in self.plan["issues"]}

    def test_preview_confirmation_and_replay(self):
        self.assertEqual(len(self.choices),4)
        after, report = preview(self.root,self.revision,self.choices)
        self.assertFalse(database(self.root).parent.exists())
        self.assertEqual(report["merged"],1)
        self.assertEqual(report["comparison"]["sessions"]["removed"],["second"])
        self.assertTrue(install(self.root,self.revision,self.choices,report["token"])["verified"])
        self.assertEqual(inventory(self.root),self.original)
        workspace = SQLiteReview(self.root)
        self.assertEqual(workspace.base(),after)
        self.assertNotIn(1,audit(self.root,True)["by_priority"])
        with connection(database(self.root),readonly=True) as db:
            self.assertEqual(len(load_public(db,1)[1]),4)
            self.assertEqual(load_public(db,1)[0][0].kursplan.typ,"beskrivning")
            courses,events = load_public(db,2)
            self.assertEqual(courses[0].kursplan.typ,"kursplan")
            parts = {s.id:s.delar[0] for s in events}
            self.assertEqual(parts["estimated"].slutdatum_kalla,"vecka")
            self.assertEqual(parts["month"].slutdatum_kalla,"granskad")
        workspace.select(workspace.state()["revision"],digest=self.digest)
        state = workspace.state()
        report = workspace.impact(state["revision"])
        workspace.change(dict(action="finish",revision=state["revision"],impact=report["token"]))
        self.assertEqual(workspace.base()["sessions"],after["sessions"])
        merged = next(r for r in after["sessions"] if r["session_id"]=="first")
        self.assertEqual(merged["import_keys"],["first","second"])
        self.assertEqual((merged["malgrupp"],merged["ort"]),("Grupp","Plats"))
        with self.assertRaises(ValueError):
            prepare(self.root)

    def test_keep_or_accept_date_alone_never_merges(self):
        for choice in ("keep","accept"):
            decisions = dict.fromkeys(self.choices,choice)
            rows,report = preview(self.root,self.revision,decisions)
            self.assertEqual(report["merged"],0)
            self.assertEqual(len(rows["sessions"]),4)
            self.assertEqual(rows["sessions"][-1]["startdatum"],"2027-08-12" if choice=="keep" else "2027-11-08")

    def test_stale_missing_or_forged_decisions(self):
        for choices in ({},dict.fromkeys(self.choices,"merge"),dict(self.choices,bogus="accept")):
            with self.assertRaises(ValueError):
                preview(self.root,self.revision,choices)
        with self.assertRaises(ValueError):
            preview(self.root,"stale",self.choices)
        with self.assertRaises(ValueError):
            install(self.root,self.revision,self.choices,"stale")
        self.assertFalse(database(self.root).parent.exists())

    def test_failed_restore_does_not_activate_workspace(self):
        report = preview(self.root,self.revision,self.choices)[1]
        with patch("scripts.v2.migration.verify_backup",return_value=None),self.assertRaises(ValueError):
            install(self.root,self.revision,self.choices,report["token"])
        self.assertEqual(inventory(self.root),self.original)
        self.assertFalse(database(self.root).parent.exists())
        self.assertFalse(list((self.root/".review").glob("migration-*")))

    def test_browser_requires_origin_and_explicit_confirmation(self):
        with server_for(self.root,0) as server:
            Thread(target=server.serve_forever,args=(.02,),daemon=True).start()
            c = HTTPConnection(*server.server_address,timeout=5)
            try:
                c.request("GET","/")
                html = c.getresponse().read().decode()
                plan = json.JSONDecoder().raw_decode(html.split("const plan=",1)[1])[0]
                headers = {"Content-Type":"application/json","X-Migration":plan["nonce"]}
                payload = json.dumps(dict(choices=self.choices))
                c.request("POST","/preview",payload,headers)
                with c.getresponse() as r:
                    self.assertEqual(r.status,403)
                    r.read()
                headers["Origin"] = f"http://127.0.0.1:{server.server_port}"
                c.request("POST","/preview",payload,headers)
                token = json.loads(c.getresponse().read())["token"]
                c.request("POST","/install",json.dumps(dict(choices=self.choices,token=token)),headers)
                with c.getresponse() as r:
                    self.assertEqual(r.status,400)
                    r.read()
                self.assertFalse(database(self.root).exists())
            finally:
                c.close()
                server.shutdown()
