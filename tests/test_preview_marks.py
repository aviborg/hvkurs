"""Private preview controls and cross-workspace course classification."""
import json
import tempfile
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from scripts import preview_marks
from scripts.build_site import ASSETS, public_catalog
from scripts.catalog import fingerprint, write_json
from scripts.models import Course, Session
from scripts.review import build_proposals
from scripts.review_rules import course_group
from scripts.review_server import Handler
from scripts.session_links import schedule_courses
from scripts.uploads import UploadReview
from scripts.v2.exchange import current, stage
from scripts.v2.store import EMPTY, commit
from scripts.v2.workspace import SQLiteReview


def records():
    courses = [Course(canonical_kurskod=code, kursbenamning=name, kursgrupp="Övrigt")
               for code,name in (("FMUS123A123","Musikkurs"),("ABC123456789","IK Exempel"))]
    sessions = [Session(session_id="test",raw_kurskod=c.canonical_kurskod,canonical_kurskod=c.canonical_kurskod,
                        canonical_kurskoder=[c.canonical_kurskod],kursbenamning=c.kursbenamning,
                        ar=2027,region="MR M",startdatum="2027-01-02",slutdatum="2027-01-04",
                        ansokningsstatus="unknown") for c in courses]
    sessions[1].session_id="test2"
    return courses,sessions


def fixture(root, backend):
    review = backend(root)
    courses,sessions = records()
    snapshot = dict(courses=[c.model_dump() for c in courses],sessions=[s.model_dump() for s in sessions],
                    history=[],reviewed=[])
    if backend is SQLiteReview:
        commit(review.path,snapshot,{},fingerprint(EMPTY))
    else:
        write_json(review.path,snapshot)
    return review


class PreviewMarks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_group_overrides_precede_chapter_and_learned_group(self):
        courses,sessions = records()
        pages = ["Chefsutbildningar " + c.kursbenamning + " Kurskod: " + c.canonical_kurskod for c in courses]
        base = dict(EMPTY,learning={"group:ABC123456789":["Ledarskapsutbildningar"]})
        proposals = build_proposals(dict(courses=[c.model_dump() for c in courses],sessions=[]),base,"test.pdf",pages)
        groups = ["Musikutbildningar","Instruktörsutbildningar"]
        self.assertEqual([i["candidate"]["kursgrupp"] for i in proposals],groups)
        self.assertTrue(all(i["group_rule"] and "chapter" not in i for i in proposals))
        self.assertEqual([r["kursgrupp"] for r in public_catalog(courses,[])["courses"]],groups)
        self.assertEqual([c.kursgrupp for c in schedule_courses([], [s.model_dump() for s in sessions])],groups)
        self.assertEqual(course_group(" fmus77","IK Musik","Övrigt"),groups[0])
        self.assertEqual(course_group("A"," ik-2","Övrigt"),groups[1])
        self.assertEqual(course_group("A","Grundkurs IK","Övrigt"),"Övrigt")

    def test_marks_survive_restarts_and_stay_out_of_catalog(self):
        for backend in (UploadReview,SQLiteReview):
            with self.subTest(backend=backend.__name__):
                review = fixture(self.root,backend)
                original = review.base()
                data = preview_marks.state(review)
                self.assertEqual(review.preview()["courses"][0]["kursgrupp"] in {
                    "Musikutbildningar","Instruktörsutbildningar"},True)
                for target,field in [("courses:FMUS123A123","Kursgrupp"),("sessions:test","Datum")]:
                    payload = dict(action="save",target=target,field=field,comment="Privat kontroll",
                                   revision=data["revision"])
                    data = preview_marks.change(review,payload)
                    with self.assertRaises(ValueError):
                        preview_marks.change(review,payload)
                review = backend(self.root)
                self.assertEqual(preview_marks.state(review),data)
                self.assertEqual(review.base(),original)
                self.assertNotIn("Privat kontroll",json.dumps(review.preview()))
                mark = data["marks"][0]
                data = preview_marks.change(review,dict(payload,id=mark["id"],comment="Ny text",revision=data["revision"]))
                self.assertEqual(data["marks"][0]["comment"],"Ny text")
                for action in ("resolve","reopen"):
                    data = preview_marks.change(review,dict(action=action,id=mark["id"],revision=data["revision"]))
                    self.assertEqual(data["marks"][0]["resolved"],action=="resolve")
        self.assertEqual({c.kursgrupp for c in current(self.root)[1][0]},
                         {"Musikutbildningar","Instruktörsutbildningar"})
        folder = Path(stage(self.root)["directory"])
        for name in ("courses.json","sessions.json"):
            self.assertNotIn("Privat kontroll",(folder/name).read_text(encoding="utf-8"))
            self.assertNotIn("Ny text",(folder/name).read_text(encoding="utf-8"))

    def test_local_controls_and_same_origin_writes(self):
        self.assertNotIn("marks.js",ASSETS)
        self.assertNotIn("marks.css",ASSETS)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server, patch.object(Handler,"log_message"):
            server.review = fixture(self.root,SQLiteReview)
            Thread(target=server.serve_forever,args=(.02,),daemon=True).start()
            c = HTTPConnection(*server.server_address,timeout=5)
            try:
                c.request("GET","/preview/")
                self.assertIn(b"marks.js",c.getresponse().read())
                c.request("GET","/preview/marks")
                data = json.loads(c.getresponse().read())
                payload = dict(action="save",revision=data["revision"],target="sessions:test",field="Datum",comment="Test")
                headers={"Content-Type":"application/json"}
                def post(**changes):
                    c.request("POST","/preview/marks",json.dumps(dict(payload,**changes)),headers)
                    with c.getresponse() as response:
                        response.read()
                        return response.status
                self.assertEqual(post(),403)
                headers["Origin"]=f"http://127.0.0.1:{server.server_port}"
                self.assertEqual(post(target="unknown"),400)
                self.assertEqual(post(comment=" "),400)
                self.assertEqual(post(field="Kursgrupp"),400)
                self.assertEqual(post(),200)
            finally:
                c.close()
                server.shutdown()
