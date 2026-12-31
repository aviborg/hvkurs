import json
import tempfile
from datetime import date
from pathlib import Path

COURSES = "courses.json"
SESSIONS = "sessions.json"
RELATIONSHIPS = "relationships.json"
PUBLIC_FILES = (COURSES, SESSIONS, RELATIONSHIPS)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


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


def parse_date(value):
    if value is None:
        return None
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Expected YYYY-MM-DD, got {value!r}")
    return parsed


def report_result(report, destination, protected=()):
    if destination:
        if destination.resolve() in {path.resolve() for path in protected}:
            raise ValueError("A report cannot overwrite a catalog or an input.")
        write_json(destination, report)
    print(json_text(report), end="")
