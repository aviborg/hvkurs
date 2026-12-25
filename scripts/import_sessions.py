import argparse
import re
from collections import defaultdict
from pathlib import Path

from .catalog import (
    COURSES, DATA, SESSIONS, course_codes, data_lock, fingerprint, normalize_code, parse_date,
    read_records, report_result, save_records, write_json,
)
from .models import Course, Session
from .session_parts import PART_INSTRUCTIONS, combine_parts
from .pdf_reader import extract
from .session_links import (TITLE_INSTRUCTIONS, SessionLinks, combined_aliases, course_title, matching_titles,
                            printed_code, schedule_courses, title_key)
from .validate import check_dates, require_valid

PROMPT = """Extrahera svenska kurstillfällen från de faktiska schematabellerna.
Skriv alla granskningskommentarer på svenska och utgå bara från källan.
Utelämna innehållsförteckningar, rena kursplaner och tabellrubriker.
Bevara exakt kurskod från tabellen i raw_kurskod, inklusive radbrytningar.
Om flera uttryckliga koder avser samma tillfälle, ange källkoderna var för sig i canonical_kurskoder.
Gissa inte kurskoder utifrån kursnamnet. Sätt session_id till tom sträng.
Ange endast uttryckliga, giltiga kalenderdatum som YYYY-MM-DD. Bevara osäkra datum i datum_raw.
Bevara ansökningstexten i ansokan_raw. ESO för ansökan är tbd_eso, uttryckligen passerad är passed.
Ange en tom lista i import_keys och använd false för installd om inte källan uttryckligen anger inställt.
""" + TITLE_INSTRUCTIONS + PART_INSTRUCTIONS

SOURCE_FIELDS = {"session_id", "import_keys", "kallor", "needs_human_review", "review_note", "olosta_kurskoder"}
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

    by_name = matching_titles(session.kursbenamning, courses)
    raw = session.raw_kurskod or ""
    raw_codes = [normalize_code(code) for code in re.split(r"[|\r\n]|\\[rn]", raw)
                 if code.strip() and code.strip() != "-"]
    # Two recognized legacy codes can also add up to twelve characters.
    single = normalize_code(raw)
    if len(raw_codes) > 1 and printed_code(single) and not all(resolve(c) for c in raw_codes):
        raw_codes = [single]
    if len(raw_codes) == 1 and raw_codes[0] not in codes:
        tokens = [normalize_code(x) for x in re.findall(r"[^\W_]+", raw) if printed_code(x)]
        if tokens:
            raw_codes = tokens
        elif title_key(raw) == title_key(session.kursbenamning):
            raw_codes = []
    extracted = {normalize_code(code) for code in (session.canonical_kurskoder or [session.canonical_kurskod]) if code}
    # A model may split a combined PDF cell, but every proposed code must be visible in the cell.
    if len(raw_codes) == 1 and len(extracted) > 1:
        split = [normalize_code(code) for code in re.split(r"[/,;+]", raw) if code.strip()]
        if set(split) == extracted:
            raw_codes = list(dict.fromkeys(split))
    combinations = {frozenset(course_codes(code)) for code in codes if "|" in code}
    resolved = [resolve(code) for code in raw_codes]
    if frozenset(raw_codes) in combinations:
        resolved = raw_codes
    pairs = {}
    if None in resolved:
        pairs = combined_aliases(session.kursbenamning, raw_codes, courses)
        if pairs:
            resolved = [pairs.get(code, owner) for code, owner in zip(raw_codes, resolved)]
    matched = list(dict.fromkeys(code for code in resolved if code))
    session.olosta_kurskoder = list(dict.fromkeys(
        raw_code for raw_code, owner in zip(raw_codes, resolved) if owner is None
    ))
    if None in resolved:
        flag(session, "En eller flera källkoder behöver granskas.")
        if len(raw_codes) == 1 and len(by_name) == 1 and not matched:
            matched = course_codes(next(iter(by_name)))
            session.olosta_kurskoder = []
            flag(session, "Kursnamnet stämmer. Kontrollera avvikande kod innan du godkänner ett alias.")
    if matched and by_name and by_name.isdisjoint(matched) and not any(
        "|" in key and set(course_codes(key)) == set(matched) for key in by_name
    ):
        matched = []
        pairs = {}
        flag(session, "Källans kurskod och kursbenämning avser olika kurser.")
    if not raw_codes and len(by_name) == 1:
        matched = course_codes(next(iter(by_name)))
        flag(session, "Kurskod saknas i källan. Matchningen bygger på kursbenämningen.")
    if not matched:
        flag(session, "Ingen säker koppling till kursregistret.")
    session.canonical_kurskoder = matched
    session.canonical_kurskod = matched[0] if matched else ""
    linked = codes.get(session.canonical_kurskod) if len(matched) == 1 else None
    session.kursbenamning = course_title(session.kursbenamning, linked.kursbenamning if linked else None)
    return pairs


def first_date(session):
    return session.startdatum or next((p.startdatum for p in session.delar if p.startdatum), None)


def related(old, new):
    if old.ar != new.ar or old.region.casefold() != new.region.casefold():
        return False
    same_name = normalized_name(old.kursbenamning) == normalized_name(new.kursbenamning)
    old_codes, new_codes = set(old.canonical_kurskoder), set(new.canonical_kurskoder)
    # A standalone module may start on the same day as a longer course including it.
    if not same_name and old_codes and new_codes and old_codes != new_codes:
        return False
    same_code = old_codes.intersection(new_codes)
    if not (same_name or same_code):
        return False
    if old.malgrupp and new.malgrupp and normalized_name(old.malgrupp) != normalized_name(new.malgrupp):
        return False
    same_time = bool(first_date(old) and first_date(old) == first_date(new))
    same_place = bool(old.ort and new.ort and normalized_name(old.ort) == normalized_name(new.ort))
    same_unit = bool(old.ansvarig_enhet and new.ansvarig_enhet and normalized_name(old.ansvarig_enhet) == normalized_name(new.ansvarig_enhet))
    shared_source = bool(set(old.kallor).intersection(new.kallor))
    return same_time or (same_name and (same_place or same_unit or shared_source))


def propose_sessions(existing, imported, courses, accept_new=(), suggest=None):
    result = list(existing)
    source_keys = {key for session in existing for key in session.import_keys}
    identities = {fingerprint(s.model_dump(exclude=IDENTITY_FIELDS)) for s in existing}
    report = {"additions": [], "review": [], "unchanged": 0}
    handled = set()
    for incoming in combine_parts(imported, suggest):
        source_key = fingerprint([incoming.kallor, incoming.model_dump(exclude=SOURCE_FIELDS)])
        session = incoming.model_copy(deep=True)
        session.session_id = f"SES-{session.ar}-{source_key[:16]}"
        session.import_keys = [source_key]
        if source_key in source_keys:
            report["unchanged"] += 1
            continue
        if not session.kursbenamning.strip() or normalized_name(session.kursbenamning) == "intro/kurs/fordon":
            continue
        pairs = link_courses(session, courses)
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
                       (first_date(s) == first_date(session) or not set(s.kallor).intersection(session.kallor)))
        if matches and session.session_id not in accept_new:
            report["review"].append({"reason": "Possible existing session", "matches": matches, "candidate": session.model_dump()})
            continue
        if matches:
            handled.add(session.session_id)
        for alias, target in pairs.items():
            proposals = report.setdefault("aliases", {})
            if proposals.setdefault(alias, target) != target:
                raise ValueError(f"Motstridiga alias för {alias}. Granska dokumentet i granskningsverktyget.")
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


def save_schedule(directory, courses, sessions, course_source, original):
    """Keep schedule links and newly created courses consistent on write failure."""
    course_path, session_path = directory / COURSES, directory / SESSIONS
    with data_lock(directory):
        if course_path.read_bytes() != course_source or session_path.read_bytes() != original:
            raise ValueError("Catalog changed during this operation. Run it again.")
        write_json(course_path, [course.model_dump() for course in courses])
        try:
            write_json(session_path, [session.model_dump() for session in sessions])
        except OSError:
            import json
            write_json(course_path, json.loads(course_source))
            raise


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
        additions = []
        if args.prune_before:
            result, report = prune(sessions, args.prune_before)
        else:
            from .review_extract import suggest_parts
            imported = []
            for pdf in args.pdfs:
                imported.extend(s.model_copy(update={"kallor": [pdf.name]}) for s in
                                extract(pdf, Session, PROMPT, 16000, args.refresh))
            result, report = propose_sessions(
                sessions, imported, courses, args.accept_new, suggest_parts(Path(__file__).resolve().parents[1]))
            directory = {c.canonical_kurskod: c for c in courses}
            for alias, target in report.get("aliases", {}).items():
                directory[target].alternativa_kurskoder.append(alias)
            additions = schedule_courses(courses, report["additions"])
            if additions or report.get("aliases"):
                courses = courses + additions
                links = SessionLinks(courses)
                for index, event in enumerate(result):
                    if event.olosta_kurskoder:
                        row = event.model_dump()
                        links.update(row)
                        result[index] = Session.model_validate(row)
                report["additions"] = [s.model_dump() for s in result[len(sessions):]]
                report["new_courses"] = [c.model_dump() for c in additions]
        require_valid(courses, result)
        report_result(report, args.report, (course_path, session_path, *args.pdfs))
        if args.apply and (additions or report.get("aliases")):
            save_schedule(args.data_dir, courses, result, course_source, original)
        elif args.apply and result != sessions:
            save_records(session_path, result, original, [(course_path, course_source)])
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

