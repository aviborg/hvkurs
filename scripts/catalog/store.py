"""SQLite review journal and relational publication model. One transaction per revision."""
import json
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path
from uuid import uuid4

from scripts.catalog.common import file_hash, fingerprint, write_json
from scripts.review.audit import findings
from scripts.publication.contracts import Course, Session, nest_dates, validate
from scripts.publication.projection import new_id, project

MIGRATIONS = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
EMPTY = {"courses": [], "sessions": [], "reviewed": []}


def database(root):
    return root / ".review/v2/catalog.sqlite3"


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@contextmanager
def connection(path, *, create=False, readonly=False):
    mode = "ro" if readonly else "rwc" if create else "rw"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        with db:
            yield db


def initialize(path, backups):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connection(path, create=True) as db:
        current = db.execute("PRAGMA user_version").fetchone()[0]
        if current > len(MIGRATIONS):
            raise ValueError("This database requires a newer importer.")
        if current and current < len(MIGRATIONS):
            backup(path, backups)
        for version, script in enumerate(MIGRATIONS[current:], current+1):
            if int(script.stem.split("_")[0]) != version:
                raise ValueError("Missing or duplicate database migration.")
            db.executescript(f"BEGIN IMMEDIATE;\n{script.read_text(encoding='utf-8')}\n"
                             f"PRAGMA user_version={version};\nCOMMIT;")


def check(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite integrity check failed")


def backup(path, directory):
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / (uuid4().hex + ".sqlite3")
    with connection(path, readonly=True) as src, connection(dest, create=True) as copy:
        src.backup(copy)
        check(copy)
        manifest = {"schema":copy.execute("PRAGMA user_version").fetchone()[0],
                    "revision":copy.execute("SELECT max(rev) FROM revision").fetchone()[0],
                    "documents":[r[0] for r in copy.execute("SELECT digest FROM document ORDER BY sequence")]}
    write_json(dest.with_suffix(".json"), {**manifest, "sha256":file_hash(dest)})
    return dest


def verify_backup(snapshot, destination):
    """Restore to a new disposable path only. Never replace an open workspace."""
    manifest = json.loads(snapshot.with_suffix(".json").read_bytes())
    if file_hash(snapshot) != manifest["sha256"]:
        raise ValueError("Backup checksum mismatch")
    destination.touch(exist_ok=False)
    with connection(snapshot, readonly=True) as src, connection(destination) as db:
        src.backup(db)
        check(db)
        if db.execute("PRAGMA user_version").fetchone()[0] != manifest["schema"]:
            raise ValueError("Backup schema mismatch")
        if db.execute("SELECT max(rev) FROM revision").fetchone()[0] != manifest["revision"]:
            raise ValueError("Backup revision mismatch")
        if [r[0] for r in db.execute("SELECT digest FROM document ORDER BY sequence")] != manifest["documents"]:
            raise ValueError("Backup document list mismatch")
        if manifest["revision"]:
            return load_public(db, manifest["revision"])


def latest(db):
    row = db.execute("SELECT snapshot FROM revision ORDER BY rev DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else dict(courses=[], sessions=[], reviewed=[])


def registry(db):
    return {r[0]:(r[1], r[2]) for r in db.execute("SELECT * FROM identity_map")}


def date_sources(packages, edits=()):
    basis = {}
    for pos, package in enumerate(packages,1):
        for i in package["items"]:
            d = i.get("decision", {})
            if d.get("action") != "accept" or i["kind"] != "sessions":
                continue
            row = d["row"]
            key = d.get("target") or i["candidate"]["session_id"]
            for n, part in enumerate(row.get("delar") or [row]):
                original = i["candidate"].get("delar") or [i["candidate"]]
                if n >= len(original):
                    continue
                for field in ("startdatum", "slutdatum"):
                    value = part.get(field)
                    advice = i.get("calendar") or {}
                    if (not row.get("delar") and field in advice.get("estimated", [])
                            and value == advice["dates"][field]):
                        basis[key, n, field] = (value, "vecka")
                    elif value != original[n].get(field):
                        basis[key, n, field] = (value, "granskad")
                    elif field in i.get("inferred", {}).get(str(n), {}):
                        basis[key, n, field] = (value, "vecka")
                    elif i.get("observations"):
                        basis[key, n, field] = (value, "tryckt")
        for event in edits:
            if event["documents"] != pos:
                continue
            if "sync" in event:
                # The synchronized projection records the provenance through
                # this boundary. Only later reviews should supersede it.
                basis.clear()
            for edit in event["changes"]:
                field = edit["field"]
                if field in ("startdatum", "slutdatum"):
                    basis[edit["key"], 0, field] = (edit["after"], "granskad")
                elif field == "delar":
                    for n, (a, b) in enumerate(zip(edit["before"], edit["after"])):
                        for k in ("startdatum", "slutdatum"):
                            if a.get(k) != b.get(k):
                                basis[edit["key"], n, k] = (b.get(k), "granskad")
    return basis


def save_public(db, rev, courses, sessions):
    for c in courses:
        db.execute("INSERT INTO course VALUES(?,?,?,?,?)",
                   (rev, c.id, c.kursbenamning, c.kursgrupp, encode(c.befattningstaggar)))
        if c.kursplan:
            db.execute("INSERT INTO syllabus VALUES(?,?,?)", (rev, c.id, c.kursplan.model_dump_json()))
        for n, v in enumerate(c.varianter):
            db.execute("INSERT INTO variant VALUES(?,?,?,?,?)", (rev, v.id, c.id, n, v.malgrupp))
            for code in [v.kurskod, *v.alternativa_kurskoder]:
                if code:
                    db.execute("INSERT INTO course_code VALUES(?,?,?,?)", (rev, code, v.id, int(code==v.kurskod)))
    for c in courses:
        db.executemany("INSERT INTO course_component VALUES(?,?,?,?)",
                       [(rev, c.id, child, n) for n, child in enumerate(c.komponenter)])
    old = {(r[1], r[2]):r[0] for r in db.execute(
        "SELECT id,session_id,position FROM session_part WHERE rev=?", (rev-1,))}
    for s in sessions:
        attrs = s.model_dump_json(exclude={"id","delar","variant_ids","registreringskoder"})
        db.execute("INSERT INTO session VALUES(?,?,?)", (rev, s.id, attrs))
        for n, vid in enumerate(s.variant_ids):
            db.execute("INSERT INTO session_variant VALUES(?,?,?,?,?)",
                       (rev, s.id, vid, n, s.registreringskoder.get(vid)))
        for n, part in enumerate(s.delar):
            pid = old.get((s.id,n)) or new_id("p")
            details = part.flat()
            start, end = details.pop("startdatum"), details.pop("slutdatum")
            days = details.pop("dagar")
            db.execute("INSERT INTO session_part VALUES(?,?,?,?,?,?,?,?)",
                       (rev,pid,s.id,n,start,end,days,encode(details)))


def load_public(db, rev=None):
    if rev is None:
        rev = db.execute("SELECT max(rev) FROM revision").fetchone()[0]
    if not rev or not db.execute("SELECT 1 FROM revision WHERE rev=?", (rev,)).fetchone():
        raise ValueError("No completed revision")
    courses, variants, sessions = {}, {}, {}
    for _, cid, name, category, tags in db.execute("SELECT * FROM course WHERE rev=? ORDER BY id", (rev,)):
        courses[cid] = dict(id=cid, kursbenamning=name, kursgrupp=category, befattningstaggar=json.loads(tags),
                            varianter=[], komponenter=[])
    for _, cid, data in db.execute("SELECT * FROM syllabus WHERE rev=?", (rev,)):
        courses[cid]["kursplan"] = json.loads(data)
    for _, parent, child, _ in db.execute("SELECT * FROM course_component WHERE rev=? ORDER BY position", (rev,)):
        courses[parent]["komponenter"].append(child)
    for _, vid, cid, _, audience in db.execute("SELECT * FROM variant WHERE rev=? ORDER BY position", (rev,)):
        variants[vid] = dict(id=vid, malgrupp=audience, alternativa_kurskoder=[])
        courses[cid]["varianter"].append(variants[vid])
    for _, code, vid, primary in db.execute("SELECT * FROM course_code WHERE rev=? ORDER BY rowid", (rev,)):
        if primary:
            variants[vid]["kurskod"] = code
        else:
            variants[vid]["alternativa_kurskoder"].append(code)
    for _, sid, attrs in db.execute("SELECT * FROM session WHERE rev=? ORDER BY id", (rev,)):
        # Older revisions may still contain the former derived `ansokan` field.
        # Ignore it while reading; do not rewrite review history or stored data.
        session_attrs = json.loads(attrs)
        session_attrs.pop("ansokan", None)
        sessions[sid] = dict(session_attrs, id=sid, variant_ids=[], registreringskoder={}, delar=[])
    for _, sid, vid, _, registered in db.execute("SELECT * FROM session_variant WHERE rev=? ORDER BY position", (rev,)):
        sessions[sid]["variant_ids"].append(vid)
        if registered:
            sessions[sid]["registreringskoder"][vid] = registered
    for _, _, sid, _, a, b, days, details in db.execute("SELECT * FROM session_part WHERE rev=? ORDER BY position", (rev,)):
        sessions[sid]["delar"].append(nest_dates(dict(json.loads(details), startdatum=a, slutdatum=b, dagar=days)))
    result = ([Course.model_validate(c) for c in courses.values()], [Session.model_validate(s) for s in sessions.values()])
    validate(*result)
    return result


def record_review(db, rev, digest, package):
    for obs in package.get("observations", []):
        db.execute("INSERT OR IGNORE INTO observation VALUES(?,?,?,?,?,?,?)",
                   (obs["id"], digest, obs["kind"], obs.get("page"), obs.get("excerpt"),
                    encode(obs["raw"]), obs["extractor"]))
    for item in package["items"]:
        pid = item["id"]
        decision = item["decision"]
        db.execute("INSERT INTO proposal VALUES(?,?,?,?)",
                   (pid, rev, digest, encode({k:v for k,v in item.items() if k != "decision"})))
        db.execute("INSERT INTO review_decision VALUES(?,?,?,?)",
                   (rev, pid, decision["action"], encode(decision)))
        if decision["action"] != "accept":
            continue
        for field, value in decision["row"].items():
            if field in {"import_keys", "kallor", "session_id"}:
                continue
            origin = "review" if item["candidate"].get(field) != value else "proposal"
            db.executemany("INSERT INTO field_evidence VALUES(?,?,?,?,?)",
                           [(rev,pid,field,obs,origin) for obs in item.get("observations") or [None]])


def commit(path, snapshot, versions, expected, *, marks=None, synchronization=None):
    """Record a full accepted snapshot and its rebuildable public projection atomically."""
    with connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        old = latest(db)
        if fingerprint(old) != expected:
            raise ValueError("Katalogen har ändrats. Ladda om sidan.")
        history = snapshot["history"]
        ids = registry(db)
        if synchronization:
            from scripts.catalog.sync import remember
            state, imported, expected_pair = synchronization
            for key, identity in imported.items():
                if key in ids and ids[key] != identity:
                    raise ValueError(f"{key} har en annan identitet i den lokala katalogen.")
                ids[key] = identity
            remember(db,state)
        basis = date_sources((versions[h["version"]] for h in history),
                             snapshot.get("direct_edits", []))
        projection = project(snapshot, ids, basis)
        if synchronization and projection != expected_pair:
            raise ValueError("Synkronisering avbruten. Alla publicerade uppgifter kunde inte bevaras.")
        rev = db.execute("INSERT INTO revision(digest,snapshot) VALUES(?,?)",
                         (fingerprint(snapshot), encode(snapshot))).lastrowid
        for pos, entry in enumerate(history):
            digest = entry["sha256"]
            db.execute("INSERT OR IGNORE INTO document VALUES(?,?,?)", (digest, entry["name"], pos))
            if pos >= len(old.get("history", [])) or old["history"][pos]["version"] != entry["version"]:
                record_review(db, rev, digest, versions[entry["version"]])
        for key, (cid, vid) in ids.items():
            db.execute("INSERT OR REPLACE INTO identity_map VALUES(?,?,?)", (key, cid, vid))
        save_public(db, rev, *projection)
        if load_public(db, rev) != projection:
            raise ValueError("SQLite round-trip mismatch")
        for issue in findings(snapshot):
            db.execute("INSERT OR IGNORE INTO review_issue VALUES(?,?,?,?,?)",
                       (rev,issue["id"],issue["priority"],issue["kind"],encode(issue)))
        if marks is None:
            db.execute("DELETE FROM workspace WHERE key='active.json'")
        else:
            if db.execute("SELECT 1 FROM workspace WHERE key='active.json'").fetchone():
                raise ValueError("En dokumentgranskning pågår.")
            db.execute("INSERT OR REPLACE INTO workspace VALUES('preview-marks.json',?)",(encode(marks),))
        return rev
