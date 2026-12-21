import argparse
import csv
from collections import Counter
from pathlib import Path

from .catalog import COURSES, DATA, SESSIONS, fingerprint, read_records, report_result, save_records
from .models import Course, Session
from .validate import require_valid

TEXT_FIELDS = (
    "kursbenamning", "region", "ansvarig_enhet", "ort", "vecka", "startdatum", "slutdatum",
    "del_av_kurs", "malgrupp", "sista_ansokningsdag", "ansokningsstatus",
    "kontakt_epost", "ovrigt", "review_note",
)
REQUIRED_TEXT = {"kursbenamning", "region", "ansokningsstatus"}
BOOL_FIELDS = ("installd", "needs_human_review")
FIELDS = ("session_id", "revision", "kurskoder", "ar", *TEXT_FIELDS, *BOOL_FIELDS)


def editable_cells(session):
    cells = {field: getattr(session, field) or "" for field in TEXT_FIELDS}
    for field in BOOL_FIELDS:
        cells[field] = "true" if getattr(session, field) else "false"
    return {**cells, "kurskoder": "|".join(session.canonical_kurskoder), "ar": str(session.ar)}


def export_csv(path, sessions):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        writer.writeheader()
        for session in sessions:
            cells = editable_cells(session)
            writer.writerow({"session_id": session.session_id, "revision": fingerprint(cells), **cells})


def csv_update(session, cells):
    updates = {name: cells[name] or None for name in TEXT_FIELDS}
    for name in REQUIRED_TEXT:
        if not cells[name].strip():
            raise ValueError(f"{name} cannot be blank")
    for name in BOOL_FIELDS:
        value = cells[name].strip().lower()
        if value not in {"true", "false"}:
            raise ValueError(f"{name} must be true or false")
        updates[name] = value == "true"
    codes = [item.strip() for item in cells["kurskoder"].split("|") if item.strip()]
    updates.update(
        ar=int(cells["ar"]),
        canonical_kurskoder=codes,
        canonical_kurskod=next(iter(codes), ""),
    )
    return Session.model_validate({**session.model_dump(), **updates})


def import_csv(path, sessions):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if Counter(reader.fieldnames or []) != Counter(FIELDS):
            raise ValueError("CSV header differs from the exported columns. Export a fresh copy.")
        rows = list(reader)
    existing = {s.session_id: s for s in sessions}
    changes = {}
    seen = set()
    for row in rows:
        sid = row["session_id"]
        if sid in seen or sid not in existing:
            raise ValueError(f"Unknown or duplicate session ID: {sid!r}")
        seen.add(sid)
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"{sid}: malformed CSV row")
        revision = row["revision"]
        cells = {key: value for key, value in row.items() if key not in {"session_id", "revision"}}
        if fingerprint(cells) == revision:
            continue
        current = existing[sid]
        if fingerprint(editable_cells(current)) != revision:
            raise ValueError(f"{sid}: this CSV is stale or the revision was edited. Export a fresh copy.")
        try:
            updated = csv_update(current, cells)
        except ValueError as exc:
            raise ValueError(f"{sid}: {exc}") from exc
        if updated != current:
            changes[sid] = updated
    result = [changes.get(s.session_id, s) for s in sessions]
    report = {"updated": []}
    for sid, session in changes.items():
        old_cells = editable_cells(existing[sid])
        fields = {
            key: {"from": old_cells[key], "to": after}
            for key, after in editable_cells(session).items()
            if old_cells[key] != after
        }
        report["updated"].append({"session_id": sid, "fields": fields})
    return result, report


def main():
    parser = argparse.ArgumentParser(description="Edit session fields in a spreadsheet")
    parser.add_argument("command", choices=["export", "import"])
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.command == "export" and args.apply:
        parser.error("--apply only works with import.")
    course_path, session_path = (args.data_dir / name for name in (COURSES, SESSIONS))
    try:
        courses, course_source = read_records(course_path, Course)
        sessions, original = read_records(session_path, Session)
        require_valid(courses, sessions)
        if args.command == "export":
            export_csv(args.csv_file, sessions)
        else:
            result, report = import_csv(args.csv_file, sessions)
            require_valid(courses, result)
            report_result(report, None)
            if args.apply and report["updated"]:
                save_records(session_path, result, original, [(course_path, course_source)])
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

