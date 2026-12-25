"""Private staging and a revision-bound, non-destructive CSV review interface."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..catalog import data_lock, write_json
from ..import_queue import file_hash
from ..review_rules import course_group
from .contracts import Session, validate
from .publication import read_public, site_catalog
from .store import connection, load_public
from .workspace import database

EDITABLE = ("ort", "ansvarig_enhet", "sista_ansokningsdag", "installd")
COLUMNS = ("revision", "id", "kursbenamning", "region", "datum", *EDITABLE)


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
    left, right = ({r["id"]:r for r in rows} for rows in (before, after))
    return dict(added=sorted(right.keys()-left.keys()), removed=sorted(left.keys()-right.keys()),
                changed=sorted(k for k in right.keys() & left.keys() if left[k] != right[k]))


def stage(root):
    folder = root / "reports/v2"
    folder.mkdir(parents=True, exist_ok=True)
    with data_lock(folder), TemporaryDirectory(dir=folder) as temp:
        rev, pair = current(root)
        work = Path(temp)
        names = ["courses.json", "sessions.json"]
        for name, rows in zip(names, pair):
            write_json(work / name, [r.model_dump(exclude_none=True) for r in rows])
        if read_public(work) != pair:
            raise ValueError("Export round trip failed")
        preview = site_catalog(*pair)
        manifest = folder / "manifest.json"
        previous = json.loads(manifest.read_bytes()) if manifest.exists() else {}
        diff = {}
        for name in names:
            dest = folder / name
            expected = previous.get("files", {}).get(name)
            if (file_hash(dest) if dest.exists() else None) != expected or (previous and not expected):
                raise ValueError(f"Unexpected manual edits or missing file: {dest}")
            diff[name] = changes(json.loads(dest.read_bytes()) if expected else [], json.loads((work / name).read_bytes()))
        write_json(work / manifest.name, {**rev, "files":{name:file_hash(work / name) for name in names}})
        saved = folder / "previous"
        saved.mkdir(exist_ok=True)
        moved = []
        try:
            for name in [*names, manifest.name]:
                dest = folder / name
                if dest.exists():
                    dest.replace(saved / name)
                moved.append(dest)
                (work / name).replace(dest)
        except OSError:
            for dest in reversed(moved):
                if previous:
                    (saved / dest.name).replace(dest)
                else:
                    dest.unlink(missing_ok=True)
            raise
        return dict(revision=rev["rev"], directory=str(folder), diff=diff,
                    preview={k:len(v) for k,v in preview.items()})


def csv_rows(rev, pair):
    names = {s["session_id"]:s["kursbenamning"] for s in site_catalog(*pair)["sessions"]}
    for s in pair[1]:
        dates = " | ".join(" – ".join([p.startdatum or "?", p.slutdatum or "?"])
                          if p.startdatum or p.slutdatum else p.period or p.benamning or "?" for p in s.delar)
        row = dict(revision=str(rev["rev"])+"-"+rev["digest"], id=s.id,
                   kursbenamning=names[s.id], region=s.region, datum=dates,
                   **{k:str(getattr(s,k) or "") for k in EDITABLE})
        row["installd"] = "1" if s.installd else "0"
        yield {k:("'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v) for k,v in row.items()}


def csv_export(root, dest):
    rev, pair = current(root)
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
