import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from pydantic import TypeAdapter

COURSES = "courses.json"
SESSIONS = "sessions.json"
DATA = Path(__file__).resolve().parents[1] / "data"
REVIEWED = DATA.parent / ".review" / "catalog.json"


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def fingerprint(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def read_records(path, model):
    source = path.read_bytes()
    records = TypeAdapter(list[model]).validate_json(source)
    return records, source


def read_reviewed(path):
    """Read the finished catalog without opening a review or creating a workspace."""
    from .models import Course, Session

    snapshot = json.loads(path.read_bytes())
    if not isinstance(snapshot, dict) or not snapshot.get("reviewed"):
        raise ValueError("No completed reviews found.")
    return (TypeAdapter(list[Course]).validate_python(snapshot.get("courses")),
            TypeAdapter(list[Session]).validate_python(snapshot.get("sessions")))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            handle.write(json_text(value))
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def data_lock(directory):
    lock = directory / ".catalog.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise ValueError(f"Catalog is locked: {lock}") from exc
    os.close(fd)
    try:
        yield
    finally:
        lock.unlink()


def save_records(path, records, original, dependencies=()):
    payload = [record.model_dump() for record in records]
    if payload == json.loads(original):
        return False
    with data_lock(path.parent):
        for file, snapshot in ((path, original), *dependencies):
            if file.read_bytes() != snapshot:
                raise ValueError(f"{file} changed during this operation. Run it again.")
        write_json(path, payload)
    return True


def normalize_part(value):
    value = value.strip().upper()
    # PDF extraction sometimes returns a literal backslash-n instead of a line break.
    compact = "".join(value.replace(r"\R", "").replace(r"\N", "").split())
    # Older identifiers and name-based keys can have meaningful spaces.
    if (len(compact) == 12 and compact.isalnum() and compact[:3].isalpha()
            and sum(c.isdigit() for c in compact) >= 3):
        return compact
    return value


def normalize_code(value):
    return " | ".join(normalize_part(part) for part in value.split("|"))


def course_codes(value):
    """Split a syllabus key into distinct component codes, preserving display order."""
    parts = normalize_code(value).split(" | ")
    if not all(parts) or any("\n" in p or "\r" in p for p in parts):
        raise ValueError("Ange en kurskod på varje sida om |.")
    if len(set(parts)) != len(parts):
        raise ValueError("En kombinerad kurs måste ha olika kurskoder.")
    return parts


def parse_date(value):
    if value is None:
        return None
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Expected YYYY-MM-DD, got {value!r}")
    return parsed


def application_status(session, today):
    if session.installd:
        return "cancelled"
    deadline = parse_date(session.sista_ansokningsdag)
    if deadline and session.ansokningsstatus in {"open", "passed", "unknown"}:
        return "passed" if session.ansokningsstatus == "passed" or deadline < today else "open"
    return "unknown" if session.ansokningsstatus == "open" else session.ansokningsstatus


def report_result(report, destination, protected=()):
    if destination:
        if destination.resolve() in {path.resolve() for path in protected}:
            raise ValueError("A report cannot overwrite a catalog or an input.")
        write_json(destination, report)
    print(json_text(report), end="")

