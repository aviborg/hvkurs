import argparse
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
SESSIONS = "sessions.json"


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


def write_json(path, value):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def session_end_date(session):
    parts = session.get("delar")
    if not isinstance(parts, list) or not parts:
        return None

    end_dates = []
    for part in parts:
        if not isinstance(part, dict):
            return None
        value = part.get("slutdatum")
        if isinstance(value, dict):
            value = value.get("datum")
        if not isinstance(value, str):
            return None
        try:
            end_date = date.fromisoformat(value)
        except ValueError:
            return None
        if end_date.isoformat() != value:
            return None
        end_dates.append(end_date)

    return max(end_dates)


def prune_expired_sessions(sessions, today=None):
    today = today or date.today()
    retained = [
        session for session in sessions
        if (end_date := session_end_date(session)) is None or end_date >= today
    ]
    return retained, len(sessions) - len(retained)


def main():
    parser = argparse.ArgumentParser(description="Remove expired course sessions")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    args = parser.parse_args()
    path = args.data_dir / SESSIONS

    with data_lock(args.data_dir):
        with path.open(encoding="utf-8") as source:
            sessions = json.load(source)
        if not isinstance(sessions, list):
            parser.error(f"{path} must contain a JSON array")

        retained, removed = prune_expired_sessions(sessions)
        if removed:
            write_json(path, retained)

    print(f"Removed {removed} expired course session(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
