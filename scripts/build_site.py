import argparse
import json
import shutil
from pathlib import Path

from .audiences import audience_codes
from .catalog import COURSES, DATA, SESSIONS, course_codes, read_records, write_json
from .models import Course, Session
from .review_rules import course_group
from .session_links import SessionLinks
from .session_parts import part_bounds
from .validate import require_valid

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("index.html", "styles.css", "app.js", "report.js", "issue.js")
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
    combinations = {frozenset(course_codes(key)): key for key in active if "|" in key}
    names = {course.canonical_kurskod: course.kursbenamning for course in courses}

    def display_ref(ref):
        code = ref.canonical_kurskod
        return {"canonical_kurskod": code, "kursbenamning": names.get(code) or ref.kursbenamning or code}

    public_courses = []
    for course in courses:
        if not course.aktiv:
            continue
        row = course.model_dump(include=COURSE_FIELDS)
        row["kursgrupp"] = course_group(course.canonical_kurskod, course.kursbenamning, course.kursgrupp)
        if "|" in course.canonical_kurskod:
            row["delkurser"] = course_codes(course.canonical_kurskod)
        duration = course.omfattning
        row["omfattning"] = {"dagar": duration.dagar, "timmar": duration.timmar}
        prerequisites = course.forkunskapskrav_strukturerad
        row["forkunskaper"] = {
            "kurser": [{"typ": group.typ, "alternativ": [display_ref(ref) for ref in group.alternativ]}
                       for group in prerequisites.kurser],
            "ovriga_krav": prerequisites.ovriga_krav,
        }
        row["ger_behorighet_till"] = [
            {**display_ref(ref), "villkor": ref.villkor}
            for ref in course.ger_behorighet_till
        ]
        row["forkunskaper"]["raw_text"] = prerequisites.raw_text
        public_courses.append(row)
    public_sessions = []
    links = SessionLinks(courses)
    by_code = {c["canonical_kurskod"]: c for c in public_courses}
    for session in sessions:
        codes = session.canonical_kurskoder
        if session.olosta_kurskoder:
            codes, _ = links.split(codes + session.olosta_kurskoder)
        combined = combinations.get(frozenset(codes))
        if codes and not combined and active.isdisjoint(codes):
            continue
        row = session.model_dump(include=SESSION_FIELDS)
        row.update(part_bounds(session.delar))
        row["canonical_kurskoder"] = [code for code in codes if code in active]
        if session.malgrupp and len(codes) == 1 and codes[0] in active:
            # Resolve the source's audience mapping against live codes, including promoted aliases.
            variants = {}
            for printed, label in audience_codes(session.raw_kurskod).items():
                linked, _ = links.split([printed])
                if linked and linked[0] in active:
                    variants[linked[0]] = label
            code = codes[0]
            if variants.pop(code, None) == session.malgrupp and variants:
                row["malgruppsalternativ"] = variants
                course = by_code[code]
                course["malgrupp"] = session.malgrupp
                course.setdefault("malgruppsalternativ", {}).update(variants)
        if combined:
            row["kombinerad_kurskod"] = combined
        row["delar"] = [part.model_dump(exclude={"datum_raw"}) for part in session.delar]
        public_sessions.append(row)
    return {"courses": public_courses, "sessions": public_sessions}


def read_catalog(directory):
    """Build from public V2 files, or read the original tracked export until replaced."""
    from .v2.publication import read_public, site_catalog

    # Only the existing flat export has these keys. Do not retry malformed V2
    # records through the more permissive source models.
    first = []
    for name in (COURSES, SESSIONS):
        records = json.loads((directory / name).read_bytes())
        if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
            raise ValueError(f"{name} must be an array of records.")
        first.append(records[0] if records else {})
    if ("canonical_kurskod" in first[0] or "session_id" in first[1]) and all("id" not in r for r in first):
        courses, _ = read_records(directory / COURSES, Course)
        sessions, _ = read_records(directory / SESSIONS, Session)
        require_valid(courses, sessions)
        return public_catalog(courses, sessions)
    return site_catalog(*read_public(directory))


def main():
    parser = argparse.ArgumentParser(description="Build the static GitHub Pages catalog")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    output = args.output.resolve()
    try:
        catalog = read_catalog(args.data_dir)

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
