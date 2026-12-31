"""Stage one revision, publish its validated catalog locally and preview CSV edits."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.catalog.common import PUBLIC_FILES as FILES, RELATIONSHIPS, data_lock, file_hash, write_json
from scripts.catalog.rules import course_group
from scripts.publication.contracts import Session, validate
from scripts.publication.relationships import join_courses, split_courses
from scripts.catalog.baseline import content_digest, read_files, serialize, verify_handoff
from scripts.catalog.sync import check_current, remember
from scripts.publication.projection import read_public, site_catalog
from scripts.catalog.store import connection, database, load_public

EDITABLE = ("ort", "ansvarig_enhet", "sista_ansokningsdag", "installd")
COLUMNS = ("revision", "id", "kursbenamning", "region", "datum", *EDITABLE)


def published_hashes(directory):
    return {name: file_hash(directory / name) if (directory / name).exists() else None
            for name in FILES}


def current(root):
    with connection(database(root), readonly=True) as db:
        db.execute("BEGIN")
        record = db.execute("SELECT rev,digest FROM revision ORDER BY rev DESC LIMIT 1").fetchone()
        if not record:
            raise ValueError("Granska minst ett dokument först.")
        courses, sessions = load_public(db, record["rev"])
        for course in courses:
            course.kursgrupp = course_group(course.varianter[0].kurskod, course.kursbenamning, course.kursgrupp)
        return dict(record), (courses, sessions)


def changes(before, after):
    left, right = ({(r["id"] if "id" in r else r["course_id"]):r for r in rows} for rows in (before, after))
    return dict(added=sorted(right.keys()-left.keys()), removed=sorted(left.keys()-right.keys()),
                changed=sorted(k for k in right.keys() & left.keys() if left[k] != right[k]))


def stage(root):
    check_current(root, database(root))
    folder = root / "reports/v2"
    folder.mkdir(parents=True, exist_ok=True)
    with data_lock(folder), TemporaryDirectory(dir=folder) as temp:
        rev, pair = current(root)
        work = Path(temp)
        names = FILES
        courses, relationships = split_courses(pair[0])
        sessions = [r.model_dump(exclude_none=True) for r in pair[1]]
        for name, rows in zip(names, (courses, sessions, relationships), strict=True):
            write_json(work / name, rows)
        pair = join_courses(courses, relationships), pair[1]
        if read_public(work) != pair:
            raise ValueError("Export round trip failed")
        verify_handoff(pair)
        preview = site_catalog(*pair)
        manifest = folder / "manifest.json"
        previous = json.loads(manifest.read_bytes()) if manifest.exists() else {}
        diff = {}
        for name in names:
            dest = folder / name
            expected = previous.get("files", {}).get(name)
            if (file_hash(dest) if dest.exists() else None) != expected or (previous and not expected and name != RELATIONSHIPS):
                raise ValueError(f"Unexpected manual edits or missing file: {dest}")
            diff[name] = changes(json.loads(dest.read_bytes()) if expected else [], json.loads((work / name).read_bytes()))
        write_json(work / manifest.name, {**rev, "files":published_hashes(work),
                                         "published":published_hashes(root / "data")})
        saved = folder / "previous"
        saved.mkdir(exist_ok=True)
        moved = []
        try:
            for name in [*names, manifest.name]:
                dest = folder / name
                existed = dest.exists()
                if existed:
                    dest.replace(saved / name)
                moved.append((dest, existed))
                (work / name).replace(dest)
        except OSError:
            for dest, existed in reversed(moved):
                if existed:
                    (saved / dest.name).replace(dest)
                else:
                    dest.unlink(missing_ok=True)
            raise
        return dict(revision=rev["rev"], directory=str(folder), diff=diff,
                    preview={k:len(v) for k,v in preview.items()})


def publish(root, *, replace=False):
    """Only copy a staged revision to tracked files when explicitly requested."""
    folder, data = root / "reports/v2", root / "data"
    if not (folder / "manifest.json").is_file():
        raise ValueError("Run python -m scripts.catalog export first.")
    data.mkdir(exist_ok=True)
    path = database(root)
    with data_lock(path.parent), data_lock(folder), data_lock(data), TemporaryDirectory(dir=data) as temp:
        manifest = json.loads((folder / "manifest.json").read_bytes())
        revision, pair = current(root)
        if any(manifest.get(k) != v for k, v in revision.items()):
            raise ValueError("A newer review exists. Export and preview it first.")
        work = Path(temp)
        if set(manifest["files"]) != set(FILES):
            raise ValueError("Export the three catalog files before publishing.")
        pair = join_courses(*split_courses(pair[0])), pair[1]
        for name in FILES:
            (work / name).write_bytes((folder / name).read_bytes())
        if published_hashes(work) != manifest["files"] or read_public(work) != pair:
            raise ValueError("The staged files do not match the reviewed catalog.")
        existing = published_hashes(data)
        if existing not in (manifest["published"],manifest["files"]):
            raise ValueError("The published files changed since export. Synchronize before publishing.")
        state = check_current(root,path)
        if state["empty"] and state["digest"] and not replace:
            raise ValueError("This workspace started empty. Check the preview and use publish --replace to replace the existing catalog.")
        if existing == manifest["files"]:
            with connection(path) as db:
                remember(db,dict(digest=content_digest(read_files(root)),base=serialize(pair),empty=False))
            return dict(revision=revision["rev"], changed=False)
        saved = folder / "before-publish"
        saved.mkdir(exist_ok=True)
        for name in FILES:
            if existing[name]:
                (saved / name).write_bytes((data / name).read_bytes())
        replaced = []
        try:
            for name in FILES:
                (work / name).replace(data / name)
                replaced.append(name)
            with connection(path) as db:
                remember(db,dict(digest=content_digest(read_files(root)),base=serialize(pair),empty=False))
        except Exception:
            for name in replaced:
                if existing[name]:
                    (saved / name).replace(data / name)
                else:
                    (data / name).unlink()
            raise
        return dict(revision=revision["rev"], changed=True, directory=str(data))


def csv_rows(rev, pair):
    names = {s["session_id"]:s["kursbenamning"] for s in site_catalog(*pair)["sessions"]}
    for s in pair[1]:
        dates = " | ".join(" – ".join([p.startdatum.datum if p.startdatum else "?",
                                         p.slutdatum.datum if p.slutdatum else "?"])
                          if p.startdatum or p.slutdatum else p.period or p.benamning or "?" for p in s.delar)
        row = dict(revision=str(rev["rev"])+"-"+rev["digest"], id=s.id,
                   kursbenamning=names[s.id], region=s.region, datum=dates,
                   **{k:str(getattr(s,k) or "") for k in EDITABLE})
        row["installd"] = "1" if s.installd else "0"
        yield {k:("'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v) for k,v in row.items()}


def csv_export(root, dest):
    rev, pair = current(root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, COLUMNS, delimiter=";")
        writer.writeheader()
        writer.writerows(csv_rows(rev, pair))
    return dict(revision=rev["rev"], sessions=len(pair[1]))


def csv_preview(root, source):
    rev, pair = current(root)
    lookup = {r["id"]:r for r in csv_rows(rev, pair)}
    records = {s.id:s for s in pair[1]}
    proposals = []
    with source.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        if reader.fieldnames != list(COLUMNS):
            raise ValueError("Unexpected columns")
        for r in reader:
            key = r["id"]
            original = lookup.pop(key, None)
            if not original or None in r or None in r.values():
                raise ValueError(f"Duplicate, unknown or incomplete row: {key}")
            if any(r[k] != original[k] for k in COLUMNS if k not in EDITABLE):
                raise ValueError(f"Stale revision or changed read-only field: {key}")
            if r["installd"] not in ("0", "1"):
                raise ValueError("Use 0 or 1 for installd")
            delta = {k:r[k] or None for k in EDITABLE if r[k] != original[k]}
            if delta:
                if "installd" in delta:
                    delta["installd"] = r["installd"] == "1"
                before = records[key].model_dump()
                records[key] = Session.model_validate({**before, **delta})
                proposals.append(dict(id=key, before={k:before[k] for k in delta}, proposed=delta))
    validate(pair[0], list(records.values()))
    return dict(revision=rev["rev"], proposals=proposals)
