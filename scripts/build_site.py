import argparse
import shutil
from pathlib import Path

from .catalog import COURSES, DATA, SESSIONS, read_records, write_json
from .models import Course, Session
from .validate import require_valid

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("index.html", "styles.css", "app.js")
COURSE_FIELDS = {
    "canonical_kurskod", "alternativa_kurskoder", "kursbenamning", "kursgrupp",
    "har_kursplan", "befattningstaggar", "omfattning", "kursansvarig",
    "syfte", "faststallande_datum", "needs_human_review",
    "innehall", "urval_raw", "genomforande_skola", "examination",
    "kurslitteratur", "slutmal", "delmal", "ovrigt",
}
SESSION_FIELDS = {
    "session_id", "installd", "canonical_kurskoder", "kursbenamning", "ar",
    "region", "ansvarig_enhet", "ort", "vecka", "startdatum", "slutdatum",
    "del_av_kurs", "delar", "malgrupp", "sista_ansokningsdag", "ansokningsstatus",
    "needs_human_review",
}


def public_catalog(courses, sessions):
    active = {course.canonical_kurskod for course in courses if course.aktiv}
    public_courses = []
    for course in courses:
        if not course.aktiv:
            continue
        row = course.model_dump(include=COURSE_FIELDS)
        duration = course.omfattning
        row["omfattning"] = {"dagar": duration.dagar, "timmar": duration.timmar}
        prerequisites = course.forkunskapskrav_strukturerad
        row["forkunskaper"] = {
            "kurser": [group.model_dump() for group in prerequisites.kurser],
            "ovriga_krav": prerequisites.ovriga_krav,
        }
        row["ger_behorighet_till"] = [
            {"canonical_kurskod": ref.canonical_kurskod, "kursbenamning": ref.kursbenamning}
            for ref in course.ger_behorighet_till
        ]
        row["forkunskaper"]["raw_text"] = prerequisites.raw_text
        public_courses.append(row)
    public_sessions = []
    for session in sessions:
        if session.canonical_kurskoder and active.isdisjoint(session.canonical_kurskoder):
            continue
        row = session.model_dump(include=SESSION_FIELDS)
        row["canonical_kurskoder"] = [code for code in session.canonical_kurskoder if code in active]
        row["delar"] = [part.model_dump(exclude={"datum_raw"}) for part in session.delar]
        public_sessions.append(row)
    return {"courses": public_courses, "sessions": public_sessions}


def main():
    parser = argparse.ArgumentParser(description="Build the static GitHub Pages catalog")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    output = args.output.resolve()
    try:
        courses, _ = read_records(args.data_dir / COURSES, Course)
        sessions, _ = read_records(args.data_dir / SESSIONS, Session)
        require_valid(courses, sessions)
        catalog = public_catalog(courses, sessions)

        if output.exists():
            unexpected = {path.name for path in output.iterdir()} - {*ASSETS, "catalog.json"}
            if unexpected:
                raise ValueError(f"Use a dedicated site directory. Unexpected files in {output}: {', '.join(sorted(unexpected))}")
            if any(path.is_symlink() or not path.is_file() for path in output.iterdir()):
                raise ValueError(f"Unexpected link or directory in {output}")
        output.mkdir(parents=True, exist_ok=True)
        for asset in ASSETS:
            shutil.copyfile(ROOT / "site" / asset, output / asset)
        write_json(output / "catalog.json", catalog)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Built {len(catalog['courses'])} courses and {len(catalog['sessions'])} sessions in {output}")


if __name__ == "__main__":
    main()

