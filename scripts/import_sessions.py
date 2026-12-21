import argparse
import re
from collections import defaultdict
from pathlib import Path

from .catalog import (
    COURSES, DATA, SESSIONS, fingerprint, normalize_code, parse_date,
    read_records, report_result, save_records,
)
from .models import Course, Session
from .pdf_reader import extract
from .validate import check_dates, require_valid

PROMPT = """Extrahera svenska kurstillfällen från de faktiska schematabellerna.
Utelämna innehållsförteckningar, rena kursplaner och tabellrubriker.
Bevara exakt kurskod från tabellen i raw_kurskod, inklusive radbrytningar.
Om flera uttryckliga koder avser samma tillfälle, ange källkoderna var för sig i canonical_kurskoder.
Gissa inte kurskoder utifrån kursnamnet. Sätt session_id till tom sträng.
Bevara varje separat kursdel i delar. Bevara målgrupp, region, ansvarig enhet och ort.
Ange endast uttryckliga, giltiga kalenderdatum som YYYY-MM-DD. Bevara osäkra datum i datum_raw.
Bevara ansökningstexten i ansokan_raw. ESO är tbd_eso, uttryckligen passerad är passed.
Ange en tom lista i import_keys och använd false för installd om inte källan uttryckligen anger inställt.
"""

SOURCE_FIELDS = {"session_id", "import_keys", "kallor", "needs_human_review", "review_note"}
IDENTITY_FIELDS = SOURCE_FIELDS | {"raw_kurskod", "canonical_kurskod"}


def flag(session, note):
    session.needs_human_review = True
    if note not in (session.review_note or ""):
        session.review_note = " ".join(filter(None, (session.review_note, note)))


def normalized_name(value):
    return " ".join(value.casefold().split())


def link_courses(session, courses):
    codes = {normalize_code(code): c for c in courses for code in (c.canonical_kurskod, *c.alternativa_kurskoder)}
    compact = defaultdict(set)
    for code, course in codes.items():
        compact["".join(code.split())].add(course.canonical_kurskod)

    def resolve(code):
        if code in codes:
            return codes[code].canonical_kurskod
        candidates = compact.get("".join(code.split()), set())
        return next(iter(candidates)) if len(candidates) == 1 else None

    name = normalized_name(session.kursbenamning)
    by_name = {c.canonical_kurskod for c in courses if normalized_name(c.kursbenamning) == name}
    raw = session.raw_kurskod or ""
    raw_codes = [normalize_code(code) for code in raw.splitlines() if code.strip() and code.strip() != "-"]
    extracted = {normalize_code(code) for code in (session.canonical_kurskoder or [session.canonical_kurskod]) if code}
    # A model may split a combined PDF cell, but every proposed code must be visible in the cell.
    if len(raw_codes) == 1 and len(extracted) > 1:
        split = {normalize_code(code) for code in re.split(r"[/,;+]", raw) if code.strip()}
        if split == extracted:
            raw_codes = sorted(split, key=lambda value: raw.upper().index(value))
    resolved = [resolve(code) for code in raw_codes]
    matched = list(dict.fromkeys(code for code in resolved if code))
    if None in resolved:
        flag(session, "En eller flera källkoder behöver granskas.")
    if matched and by_name and by_name.isdisjoint(matched):
        matched = []
        flag(session, "Källans kurskod och kursbenämning avser olika kurser.")
    if not raw_codes and len(by_name) == 1:
        matched = list(by_name)
        flag(session, "Kurskod saknas i källan. Matchningen bygger på kursbenämningen.")
    if not matched:
        flag(session, "Ingen säker koppling till kursregistret.")
    session.canonical_kurskoder = matched
    session.canonical_kurskod = matched[0] if matched else ""


def related(old, new):
    if old.ar != new.ar or old.region.casefold() != new.region.casefold():
        return False
    same_name = normalized_name(old.kursbenamning) == normalized_name(new.kursbenamning)
    same_code = set(old.canonical_kurskoder).intersection(new.canonical_kurskoder)
    if not (same_name or same_code):
        return False
    if old.malgrupp and new.malgrupp and normalized_name(old.malgrupp) != normalized_name(new.malgrupp):
        return False
    same_time = bool(old.startdatum and old.startdatum == new.startdatum)
    same_place = bool(old.ort and new.ort and normalized_name(old.ort) == normalized_name(new.ort))
    same_unit = bool(old.ansvarig_enhet and new.ansvarig_enhet and normalized_name(old.ansvarig_enhet) == normalized_name(new.ansvarig_enhet))
    shared_source = bool(set(old.kallor).intersection(new.kallor))
    return same_time or (same_name and (same_place or same_unit or shared_source))


def propose_sessions(existing, imported, courses, accept_new=()):
    result = list(existing)
    source_keys = {key for session in existing for key in session.import_keys}
    identities = {fingerprint(s.model_dump(exclude=IDENTITY_FIELDS)) for s in existing}
    report = {"additions": [], "review": [], "unchanged": 0}
    handled = set()
    for incoming in imported:
        source_key = fingerprint([incoming.kallor, incoming.model_dump(exclude=SOURCE_FIELDS)])
        session = incoming.model_copy(deep=True)
        session.session_id = f"SES-{session.ar}-{source_key[:16]}"
        session.import_keys = [source_key]
        if source_key in source_keys:
            report["unchanged"] += 1
            continue
        if not session.kursbenamning.strip() or normalized_name(session.kursbenamning) == "intro/kurs/fordon":
            continue
        link_courses(session, courses)
        identity = fingerprint(session.model_dump(exclude=IDENTITY_FIELDS))
        if identity in identities:
            report["unchanged"] += 1
            continue
        errors = []
        check_dates(session, session.session_id, ["startdatum", "slutdatum", "sista_ansokningsdag"], errors)
        for part in session.delar:
            check_dates(part, session.session_id, ["startdatum", "slutdatum"], errors)
        if errors or not 1900 <= session.ar <= 9999:
            report["review"].append({"reason": errors or ["Invalid year"], "candidate": session.model_dump()})
            continue
        matches = [s.session_id for s in existing if related(s, session)]
        matches.extend(s.session_id for s in result[len(existing):] if related(s, session) and
                       (s.startdatum == session.startdatum or not set(s.kallor).intersection(session.kallor)))
        if matches and session.session_id not in accept_new:
            report["review"].append({"reason": "Possible existing session", "matches": matches, "candidate": session.model_dump()})
            continue
        if matches:
            handled.add(session.session_id)
        result.append(session)
        identities.add(identity)
        source_keys.add(source_key)
        report["additions"].append(session.model_dump())
    if set(accept_new) - handled:
        raise ValueError(f"Unknown or ineligible --accept-new IDs: {', '.join(sorted(set(accept_new) - handled))}")
    return result, report


def prune(sessions, cutoff):
    keep, remove, uncertain = [], [], []
    for s in sessions:
        if s.delar:
            ends = [parse_date(part.slutdatum) for part in s.delar]
            if s.slutdatum:
                ends.append(parse_date(s.slutdatum))
        else:
            ends = [parse_date(s.slutdatum)]
        if any(end is None for end in ends):
            uncertain.append(s.session_id)
        if all(end is not None and end < cutoff for end in ends):
            remove.append(s.session_id)
        else:
            keep.append(s)
    return keep, {"remove": remove, "undated": uncertain}


def main():
    parser = argparse.ArgumentParser(description="Import schedule candidates from local PDFs")
    parser.add_argument("pdfs", type=Path, nargs="*")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--prune-before", type=parse_date, metavar="YYYY-MM-DD")
    parser.add_argument("--accept-new", action="append", default=[], metavar="SESSION_ID")
    args = parser.parse_args()
    if bool(args.pdfs) == bool(args.prune_before):
        parser.error("Supply PDF files or --prune-before.")
    if args.prune_before and (args.accept_new or args.refresh):
        parser.error("--accept-new and --refresh require PDF files.")
    course_path, session_path = (args.data_dir / name for name in (COURSES, SESSIONS))
    try:
        courses, course_source = read_records(course_path, Course)
        sessions, original = read_records(session_path, Session)
        require_valid(courses, sessions)
        if args.prune_before:
            result, report = prune(sessions, args.prune_before)
        else:
            imported = []
            for pdf in args.pdfs:
                imported.extend(s.model_copy(update={"kallor": [pdf.name]}) for s in
                                extract(pdf, Session, PROMPT, 16000, args.refresh))
            result, report = propose_sessions(sessions, imported, courses, args.accept_new)
        require_valid(courses, result)
        report_result(report, args.report, (course_path, session_path, *args.pdfs))
        if args.apply and result != sessions:
            save_records(session_path, result, original, [(course_path, course_source)])
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

