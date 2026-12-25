import argparse
import csv
from collections import Counter
from pathlib import Path

from .catalog import (COURSES, DATA, REVIEWED, SESSIONS, course_codes, fingerprint, parse_date,
                      read_records, read_reviewed, report_result, save_records)
from .models import Course, Session, SessionPart
from .session_links import SessionLinks
from .session_parts import part_bounds
from .validate import require_valid

TEXT_FIELDS = (
    "kursbenamning", "region", "ansvarig_enhet", "ort", "vecka", "startdatum", "slutdatum",
    "del_av_kurs", "malgrupp", "sista_ansokningsdag", "ansokningsstatus",
    "kontakt_epost", "ovrigt", "review_note",
)
REQUIRED_TEXT = {"kursbenamning", "region", "ansokningsstatus"}
BOOL_FIELDS = ("installd", "needs_human_review")
SOURCE_FIELDS = ("raw_kurskod", "datum_raw", "ansokan_raw")
FIELDS = ("session_id", "revision", "kurskoder", "olosta_kurskoder", "ar",
          *TEXT_FIELDS, *BOOL_FIELDS, *SOURCE_FIELDS)
PART_FIELDS = ("benamning", "dagar", "vecka", "startdatum", "slutdatum", "datum_raw")


def columns(sessions):
    count = max((len(s.delar) for s in sessions), default=0)
    return [*FIELDS, *(f"del_{i}_{key}" for i in range(1, count + 1) for key in PART_FIELDS)]


def session_cells(session):
    cells = {field: getattr(session, field) or "" for field in (*TEXT_FIELDS, *SOURCE_FIELDS)}
    cells.update(part_bounds(session.delar))
    for i, part in enumerate(session.delar, 1):
        for key in PART_FIELDS:
            cells[f"del_{i}_{key}"] = str(getattr(part, key) or "")
    for field in BOOL_FIELDS:
        cells[field] = "true" if getattr(session, field) else "false"
    return {**cells, "kurskoder": "|".join(session.canonical_kurskoder),
            "olosta_kurskoder": "|".join(session.olosta_kurskoder), "ar": str(session.ar)}


def revision(sid, cells):
    # Blank padding for shorter sessions must not affect the row's identity.
    return fingerprint([sid, {key: value for key, value in cells.items() if value}])


def export_csv(path, sessions):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, columns(sessions))
        writer.writeheader()
        for session in sessions:
            cells = session_cells(session)
            writer.writerow({"session_id": session.session_id, "revision": revision(session.session_id, cells), **cells})


def update_parts(session, edits, updates):
    parts = [part.model_dump() for part in session.delar]
    changed = set()
    for key, value in edits.items():
        if not key.startswith("del_") or key == "del_av_kurs":
            continue
        _, index, field = key.split("_", 2)
        if int(index) > len(parts):
            raise ValueError("Add course parts in the review form.")
        changed.add(int(index) - 1)
        parts[int(index) - 1][field] = int(value) if field == "dagar" and value else value or None
    for index in changed:
        if not any(parts[index].values()):
            raise ValueError("Remove course parts in the review form.")
    if not parts:
        return
    updated = [SessionPart.model_validate(part) for part in parts]
    if changed:
        updates["delar"] = updated
    before, after = part_bounds(session.delar), part_bounds(updated)
    for field in before.keys() | after.keys():
        if field in edits and updates[field] != after.get(field):
            raise ValueError(f"{field} is calculated from course parts. Edit the individual dates.")
        if before.get(field) != after.get(field):
            updates[field] = after.get(field)


def csv_update(session, cells, links=None):
    before = session_cells(session)
    edits = {key: value for key, value in cells.items() if before.get(key, "") != value}
    for name in edits:
        if name in SOURCE_FIELDS or name.endswith("_datum_raw"):
            raise ValueError(f"{name} is read-only. Keep the original PDF value.")
    updates = {name: edits[name] or None for name in TEXT_FIELDS if name in edits}
    for name in REQUIRED_TEXT:
        if not cells[name].strip():
            raise ValueError(f"{name} cannot be blank")
    for name in BOOL_FIELDS:
        value = cells[name].strip().lower()
        if value not in {"true", "false"}:
            raise ValueError(f"{name} must be true or false")
        updates[name] = value == "true"
    if "kurskoder" in edits or "olosta_kurskoder" in edits:
        codes, pending = [course_codes(cells[k]) if cells[k].strip() else []
                          for k in ("kurskoder", "olosta_kurskoder")]
        if links is not None:
            codes, pending = links.split(codes + pending)
        updates.update(canonical_kurskoder=codes, canonical_kurskod=next(iter(codes), ""),
                       olosta_kurskoder=pending)
    update_parts(session, edits, updates)
    year = int(cells["ar"])
    start = parse_date(updates.get("startdatum", before["startdatum"]) or None)
    if start and "ar" in edits and year != start.year:
        raise ValueError("ar must match the start year")
    updates["ar"] = start.year if start and "startdatum" in updates else year
    return Session.model_validate({**session.model_dump(), **updates})


def import_csv(path, sessions, courses=None):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if Counter(reader.fieldnames or []) != Counter(columns(sessions)):
            raise ValueError("CSV header differs from the exported columns. Export a fresh copy.")
        rows = list(reader)
    existing = {s.session_id: s for s in sessions}
    links = SessionLinks(courses) if courses is not None else None
    changes = {}
    seen = set()
    for row in rows:
        sid = row["session_id"]
        if sid in seen or sid not in existing:
            raise ValueError(f"Unknown or duplicate session ID: {sid!r}")
        seen.add(sid)
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{sid}: malformed CSV row")
        original_revision = row["revision"]
        cells = {key: value for key, value in row.items() if key not in {"session_id", "revision"}}
        if revision(sid, cells) == original_revision:
            continue
        current = existing[sid]
        if revision(sid, session_cells(current)) != original_revision:
            raise ValueError(f"{sid}: this CSV is stale or the revision was edited. Export a fresh copy.")
        try:
            updated = csv_update(current, cells, links)
        except ValueError as exc:
            raise ValueError(f"{sid}: {exc}") from exc
        if updated != current:
            changes[sid] = updated
    result = [changes.get(s.session_id, s) for s in sessions]
    report = {"updated": []}
    for sid, session in changes.items():
        old_cells = session_cells(existing[sid])
        fields = {
            key: {"from": old_cells[key], "to": after}
            for key, after in session_cells(session).items()
            if old_cells[key] != after
        }
        report["updated"].append({"session_id": sid, "fields": fields})
    return result, report


def main():
    parser = argparse.ArgumentParser(description="Edit session fields in a spreadsheet")
    parser.add_argument("command", choices=["export", "import"])
    parser.add_argument("csv_file", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--data-dir", type=Path, default=DATA)
    source.add_argument("--reviewed", action="store_true", help="Export completed reviews before publishing to data/")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "export" and args.apply:
        parser.error("--apply only works with import.")
    if args.reviewed and args.command != "export":
        parser.error("Completed reviews are read-only. Import CSV edits into data/ only.")
    course_path, session_path = (args.data_dir / name for name in (COURSES, SESSIONS))
    try:
        if args.reviewed:
            courses, sessions = read_reviewed(REVIEWED)
        else:
            courses, course_source = read_records(course_path, Course)
            sessions, original = read_records(session_path, Session)
        require_valid(courses, sessions)
        if args.command == "export":
            export_csv(args.csv_file, sessions)
        else:
            result, report = import_csv(args.csv_file, sessions, courses)
            require_valid(courses, result)
            report_result(report, None)
            if args.apply and report["updated"]:
                save_records(session_path, result, original, [(course_path, course_source)])
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

