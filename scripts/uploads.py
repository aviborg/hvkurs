"""Local, content-addressed uploads. Completed versions stay immutable during edits."""
import json
import hashlib
import re
from uuid import uuid4

from .catalog import data_lock, fingerprint, write_json
from .syllabus import CONTENT
from .review import Review, apply_decisions
from .review_notes import refresh_course_notes
from .review_rules import GROUP_RULES
from .review_sessions import part_offers, refresh_pending_combinations
from .references import learn_edits


class UploadReview(Review):
    def preview(self):
        from .build_site import public_catalog
        from .models import Course, Session
        base = self.base()
        return public_catalog([Course.model_validate(c) for c in base["courses"]],
                              [Session.model_validate(s) for s in base["sessions"]])

    def read_package(self, path):
        return json.loads(path.read_bytes()) if path.exists() else None

    def discard_active(self):
        self.active.unlink(missing_ok=True)

    def publish_revision(self, current, updated):
        write_json(self.path, updated)
        self.discard_active()

    def __init__(self, root, fresh=True):
        super().__init__(root, fresh)
        self.active = self.folder / "active.json"
        self._lessons = None

    def package_path(self, item, base):
        return self.folder / "drafts" / (item["draft"] + ".json")

    def previous_pdf(self, item, path):
        return path

    def after_document(self, rows, current):
        return rows

    def with_lessons(self, base):
        # Reconstruct missing lessons from older reviews without editing history.
        versions = tuple(step["version"] for step in base.get("history", []))
        if not versions:
            return base
        if self._lessons and self._lessons[0] == versions:
            return {**base, "learning": self._lessons[1]}
        memory = base.get("learning", {})
        for version in versions:
            memory = learn_edits(self.read_version(version)["items"], memory, base["courses"])
        self._lessons = versions, memory
        return {**base, "learning": memory}

    def snapshot(self, value):
        key = fingerprint(value)
        file = self.folder / "history" / (key + ".json")
        if not file.exists():
            write_json(file, value)
        return key

    def read_version(self, key):
        return json.loads((self.folder / "history" / (key + ".json")).read_bytes())

    def state(self):
        current = self.base()
        history = current.get("history", [])
        item = self.read_package(self.active)
        if item and item["draft"] == current.get("finished"):
            item = None
        base = current
        package = None
        if item:
            if "baseline" in item:
                base = self.read_version(item["baseline"])
            else:
                base = self.with_lessons(base)
            path = self.package_path(item, base)
            package = self.read_package(path)
            if package is not None:
                refresh_course_notes(package["items"])
                refresh_pending_combinations(package["items"], base)
        return dict(queue=history, current=item, package=package, catalog=base, uploads=True, groupRules=GROUP_RULES,
                    partOffers=part_offers(package["items"], base) if package else [],
                    combinedCourses=True, sessionLinkPicker=True, syllabusFields=sorted(CONTENT),
                    revision=fingerprint([current, item, package]))

    def select(self, revision, digest=None, name=None, content=None):
        with data_lock(self.folder):
            state = self.state()
            if revision != state["revision"]:
                raise ValueError("Ladda om sidan. Underlaget har ändrats.")
            if content is not None:
                import pypdfium2 as pdfium
                if not content.startswith(b"%PDF-") or not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]+\.pdf', name, re.I):
                    raise ValueError("Välj en PDF-fil med giltigt filnamn.")
                with pdfium.PdfDocument(content) as pdf:
                    if not len(pdf):
                        raise ValueError("PDF-filen saknar sidor.")
                digest = hashlib.sha256(content).hexdigest()
            if state["current"]:
                if state["current"]["sha256"] == digest:
                    return
                raise ValueError("Slutför eller stäng pågående granskning först.")
            previous = next((h for h in state["queue"] if h["sha256"] == digest), None)
            if not previous and content is None:
                raise ValueError("Dokumentet saknas.")
            item = dict(previous or {"name": name, "sha256": digest})
            item["draft"] = uuid4().hex
            pdf = self.folder / "pdf" / digest / item["name"]
            if content is not None:
                pdf.parent.mkdir(parents=True, exist_ok=True)
                pdf.write_bytes(content)
            elif previous and not pdf.exists():
                pdf = self.previous_pdf(item, pdf)
            if not pdf.exists():
                raise ValueError("Ladda upp samma PDF igen.")
            item["path"] = pdf.relative_to(self.root).as_posix()
            if previous:
                self.save_package(self.package_path(item, None), self.read_version(previous["version"]))
            self.save_package(self.active, item)

    def change(self, request):
        if request["action"] == "reopen":
            return self.select(request["revision"], digest=request["sha256"])
        if request["action"] == "close":
            with data_lock(self.folder):
                if request["revision"] != self.state()["revision"]:
                    raise ValueError("Ladda om sidan.")
                self.discard_active()
            return
        return super().change(request)

    def finish(self, base, item, package):
        current, updated, snapshots = self.plan_revision(base, item, package)
        for value in snapshots.values():
            self.snapshot(value)
        self.publish_revision(current, updated)

    def plan_revision(self, base, item, package):
        """Replay later decisions without writing history or touching the active draft."""
        current = self.base()
        snapshots = {fingerprint(package): package}
        history = [dict(h) for h in current.get("history", [])]
        index = next((i for i,h in enumerate(history) if h["sha256"] == item["sha256"]), len(history))
        entry = {k:item[k] for k in ("name", "sha256")}
        entry["version"] = fingerprint(package)
        history[index:index+1] = [entry]
        rows = {k:v for k,v in base.items() if k not in ("history","finished")}
        for step in history[index:]:
            step["baseline"] = fingerprint(rows)
            snapshots[step["baseline"]] = rows
            try:
                version = package if step is entry else self.read_version(step["version"])
                result = apply_decisions(rows, version)
            except ValueError as exc:
                raise ValueError(f"{step['name']}: {exc} Katalogen är oförändrad.") from exc
            rows = {**result, "reviewed": [*rows["reviewed"], step["sha256"]]}
            rows = self.after_document(rows, current)
        return current, {**rows, "history":history, "finished":item["draft"]}, snapshots
