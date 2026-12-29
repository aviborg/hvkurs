"""SQLite storage for catalog uploads, review decisions and versioned corrections."""
import json
import sqlite3

from scripts.catalog.common import fingerprint
from scripts.review.uploads import UploadWorkflow
from scripts.review.direct_edits import correct, current_corrections, replay_edits
from scripts.publication.projection import site_catalog
from scripts.importer.reconcile import prepare
from scripts.review.reextract import compare_review
from scripts.catalog.store import backup, commit, connection, database, encode, initialize, latest, load_public
from scripts.catalog.sync import check_current, pending, synchronize


class SQLiteReview(UploadWorkflow):
    def __init__(self, root, *, empty=False):
        self.root = root
        self.path = database(root)
        self.folder = self.path.parent
        self.active = self.folder / "active.json"
        self.backups = self.folder / "backups"
        self.progress = self._lessons = self.warning = None
        initialize(self.path, self.backups)
        synchronize(self, empty=empty)

    def base(self):
        with connection(self.path, readonly=True) as db:
            return latest(db)

    def correct(self, data, request, mark):
        check_current(self.root, self.path)
        return correct(self, data, request, mark)

    def select(self, revision, **kwargs):
        check_current(self.root, self.path)
        return super().select(revision, **kwargs)

    def after_document(self, rows, current):
        return replay_edits(rows, current)

    def preview(self):
        with connection(self.path, readonly=True) as db:
            if not db.execute("SELECT 1 FROM revision LIMIT 1").fetchone():
                return {"courses": [], "sessions": []}
            return site_catalog(*load_public(db))

    def state(self):
        state = super().state()
        plan = pending(self) if not state["current"] else None
        return dict(state, backupWarning=self.warning, sync=plan[0] if plan else None)

    def impact(self, revision):
        state = self.state()
        item = state["current"]
        if revision != state["revision"] or not item or not state["package"]:
            raise ValueError("Granskningen ändrades. Ladda om sidan.")
        before, after, _ = self.plan_revision(state["catalog"], item, state["package"])
        effects = []
        for kind, field in (("courses", "canonical_kurskod"), ("sessions", "session_id")):
            left, right = ({r[field]:r for r in snapshot[kind]} for snapshot in (before, after))
            for key in sorted(left.keys() | right.keys()):
                a, b = left.get(key, {}), right.get(key, {})
                if a == b:
                    continue
                op = "Tillkommer" if not a else "Tas bort" if not b else "Ändras"
                fields = {k:[a.get(k), b.get(k)] for k in sorted(a.keys() | b.keys())
                          if a.get(k) != b.get(k) and k not in {"import_keys", "session_id"}}
                effects.append(dict(op=op, key=key, title=(b or a)["kursbenamning"], fields=fields))
        idx = after["reviewed"].index(item["sha256"])
        return dict(token=fingerprint([revision, after]), effects=effects,
                    later=[step["name"] for step in after["history"][idx+1:]])

    def change(self, request):
        if request["action"] == "sync":
            return synchronize(self, request=request)
        if request["action"] == "finish" and (self.read_package(self.active) or {}).get("version"):
            if self.impact(request["revision"])["token"] != request.get("impact"):
                raise ValueError("Kontrollera och bekräfta följderna av omgranskningen.")
        return super().change(request)

    def read_package(self, path):
        key = path.relative_to(self.folder).as_posix()
        with connection(self.path, readonly=True) as db:
            row = db.execute("SELECT payload FROM workspace WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def save_package(self, path, package):
        key = path.relative_to(self.folder).as_posix()
        with connection(self.path) as db:
            if key.startswith("history/"):
                db.execute("INSERT OR IGNORE INTO workspace VALUES(?,?)", (key, encode(package)))
            else:
                db.execute("INSERT OR REPLACE INTO workspace VALUES(?,?)", (key, encode(package)))

    def snapshot(self, value):
        key = fingerprint(value)
        self.save_package(self.folder / "history" / (key + ".json"), value)
        return key

    def read_version(self, key):
        value = self.read_package(self.folder / "history" / (key + ".json"))
        if value is None or fingerprint(value) != key:
            raise ValueError("Granskningshistoriken är ofullständig.")
        return value

    def discard_active(self):
        with connection(self.path) as db:
            db.execute("DELETE FROM workspace WHERE key='active.json'")

    def prepare_package(self, item, pdf, pages, report, base):
        prior = {}
        history = base.get("history", [])
        if item.get("reextract"):
            # A historical baseline omits the history list. Only earlier
            # documents were available at the time of this review.
            history = self.base()["history"][:len(base["reviewed"])]
        reviewed = []
        for step in history:
            package = self.read_version(step["version"])
            reviewed.append((step["name"], package))
            for entry in package["items"]:
                decision = entry["decision"]
                if decision["action"] != "accept":
                    continue
                row = decision["row"]
                key = decision.get("target") or row.get("session_id") or row["canonical_kurskod"]
                prior[key] = dict(page=entry.get("page"), excerpt=(entry.get("excerpt") or "")[:600],
                                  changed=[k for k in row if row[k] != entry["candidate"].get(k)
                                           and k not in {"kallor", "import_keys", "review_note"}])
        for key, field, value in current_corrections(base):
            entry = prior.setdefault(key, dict(changed=[]))
            if field not in entry["changed"]:
                entry["changed"].append(field)
            if isinstance(value, dict):
                value = {k:v for k,v in value.items() if k != "raw_text"}
            entry.setdefault("corrected", {})[field] = value
        if not item.get("reextract"):
            return prepare(self.folder, pdf, item["sha256"], pages, report, base, prior, history=reviewed)
        previous = self.read_version(item["version"])
        package = prepare(self.folder, pdf, item["sha256"], pages, report, base, prior,
                          fresh_draft=item["draft"], history=reviewed)
        if not package["items"]:
            raise ValueError("Inga poster hittades. Den tidigare granskningen finns kvar.")
        report("Jämför med förra granskningen av samma PDF")
        compare_review(package, previous)
        return package

    def publish_revision(self, current, updated, *, marks=None, synchronization=None):
        versions = {h["version"]: self.read_version(h["version"]) for h in updated["history"]}
        commit(self.path, updated, versions, fingerprint(current), marks=marks, synchronization=synchronization)
        try:
            backup(self.path, self.backups)
            self.warning = None
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.warning = f"Ändringarna sparades men säkerhetskopieringen misslyckades. {exc}"
