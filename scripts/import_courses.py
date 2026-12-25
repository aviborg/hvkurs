import argparse
from collections import defaultdict
from pathlib import Path

from .catalog import (
    COURSES, DATA, SESSIONS, fingerprint, normalize_code, parse_date,
    read_records, report_result, save_records,
)
from .models import Course, Session
from .pdf_reader import extract
from .session_links import TITLE_INSTRUCTIONS, course_title
from .syllabus import merge_syllabus
from .validate import require_valid

PROMPT = """Extrahera faktiska kursplaner på svenska.
Skriv alla granskningskommentarer på svenska och utgå bara från källan.
Utelämna innehållsförteckningar, rena schemarader och kursnamn utan kursplan.
Behåll kurskod, ÅÄÖ, betydelsefulla mellanslag och källans exakta ursprungliga koder.
Återge kursplanens uppgifter troget. Bevara ordalydelsen för förkunskapskraven i raw_text.
Ange explicit fastställandedatum och katalogdatum som YYYY-MM-DD. Gissa inte uppgifter.
Använd null eller tom lista för okända uppgifter. Skapa inga godkända alias.
Jämför kursnamn, innehåll, syfte, krav, omfattning och publiceringsår genom hela
katalogen. Vid kodbyte, föreslå nyare kod endast med tydliga belägg för samma
kurs och bevara alla uttryckliga koder i raw_kurskoder. Slå inte samman kurser
enbart på grund av liknande namn. Beskriv motstridiga uppgifter i review_note.
Skilj nivåer, delar och inriktningar. Bevara samtliga namngivna förkunskapskurser
och fortsättningskurser, även utan kod. Skilj obligatoriska krav från alternativ.
Ange en gemensam kursplan för flera delkurser som "KOD1 | KOD2" i
canonical_kurskod med separata raw_kurskoder. Använd aldrig | för alias.
Lämna saknad referenskod tom och behåll namnet. En okänd referens påverkar
inte huvudkursens kod. Vid konkret osäkerhet ange needs_human_review och
skriv en rad per berört fält i review_note enligt "fältnamn: skäl och belägg".
""" + TITLE_INSTRUCTIONS

CONTENT_FIELDS = {
    "kallor", "raw_kurskoder", "aktiv", "alternativa_kurskoder",
    "needs_human_review", "review_note",
}


def course_version(existing, candidate):
    old_approval = parse_date(existing.faststallande_datum)
    new_approval = parse_date(candidate.faststallande_datum)
    if old_approval and new_approval:
        old, new = old_approval, new_approval
    elif old_approval or new_approval:
        return "incomparable"
    else:
        old, new = parse_date(existing.katalogdatum), parse_date(candidate.katalogdatum)
    if not old or not new or old == new:
        return "conflicting"
    return "newer" if new > old else "older"


def propose_courses(existing, imported, accept_updates=()):
    index = {normalize_code(code): c for c in existing for code in (c.canonical_kurskod, *c.alternativa_kurskoder)}
    pending = defaultdict(dict)
    updates = defaultdict(dict)
    report = {"additions": [], "updates": [], "review": [], "unchanged": 0}
    for incoming in imported:
        code = normalize_code(incoming.canonical_kurskod)
        current = index.get(code)
        candidate = incoming.model_copy(update={
            "kursbenamning": course_title(incoming.kursbenamning, current.kursbenamning if current else None),
            "canonical_kurskod": current.canonical_kurskod if current else code,
            "alternativa_kurskoder": [], "aktiv": True,
        })
        if not code or not candidate.kursbenamning.strip() or not candidate.har_kursplan:
            report["review"].append({"reason": "Incomplete syllabus", "candidate": candidate.model_dump()})
            continue
        try:
            parse_date(candidate.faststallande_datum)
            parse_date(candidate.katalogdatum)
        except ValueError:
            report["review"].append({"reason": "Invalid source date", "candidate": candidate.model_dump()})
            continue
        meaningful = candidate.model_dump(exclude=CONTENT_FIELDS)
        if current:
            if current.model_dump(exclude=CONTENT_FIELDS) == meaningful:
                report["unchanged"] += 1
            else:
                reason = "inactive" if not current.aktiv else course_version(current, candidate)
                proposal = {
                    "reason": reason,
                    "current": current.model_dump(), "candidate": candidate.model_dump(),
                }
                report["review"].append(proposal)
                if reason not in {"inactive", "older"}:
                    updates[current.canonical_kurskod][fingerprint(candidate.model_dump())] = candidate
            continue
        pending[code].setdefault(fingerprint(meaningful), candidate)
    additions = []
    for code, candidates in sorted(pending.items()):
        choices = list(candidates.values())
        if len(choices) == 1 and not choices[0].needs_human_review:
            additions.append(choices[0])
        else:
            report["review"].append({
                "reason": "Uncertain syllabus",
                "code": code, "candidates": [c.model_dump() for c in choices],
            })
    report["additions"] = [c.model_dump() for c in additions]
    requested = set(accept_updates)
    result = []
    for current in existing:
        code = current.canonical_kurskod
        if code not in requested:
            result.append(current)
            continue
        requested.remove(code)
        if len(updates[code]) != 1:
            raise ValueError(f"{code}: Select one PDF containing an eligible replacement syllabus.")
        candidate = next(iter(updates[code].values()))
        merged = candidate.model_dump()
        retained = merge_syllabus(current.model_dump(), candidate.model_dump(), merged)
        updated = Course.model_validate(merged).model_copy(update={
            "aktiv": current.aktiv,
            "alternativa_kurskoder": current.alternativa_kurskoder,
            "raw_kurskoder": sorted(set(current.raw_kurskoder + candidate.raw_kurskoder)),
            "kallor": sorted(set(current.kallor + candidate.kallor)),
        })
        result.append(updated)
        report["updates"].append({"current": current.model_dump(), "replacement": updated.model_dump(),
                                  "retained": retained})
    if requested:
        raise ValueError(f"Unknown --accept-update codes: {', '.join(sorted(requested))}")
    return [*result, *additions], report


def main():
    parser = argparse.ArgumentParser(description="Import syllabus candidates from local PDFs")
    parser.add_argument("pdfs", type=Path, nargs="+")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--apply", action="store_true", help="Save eligible additions and selected replacements")
    parser.add_argument("--accept-update", action="append", default=[], metavar="COURSE_CODE")
    parser.add_argument("--refresh", action="store_true", help="Repeat extraction instead of using cache")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    course_path, session_path = (args.data_dir / name for name in (COURSES, SESSIONS))
    try:
        courses, original = read_records(course_path, Course)
        require_valid(courses, [])
        imported = []
        for pdf in args.pdfs:
            imported.extend(c.model_copy(update={"kallor": [pdf.name]}) for c in
                            extract(pdf, Course, PROMPT, 24000, args.refresh))
        result, report = propose_courses(courses, imported, args.accept_update)
        require_valid(result, [])
        report_result(report, args.report, (course_path, session_path, *args.pdfs))
        if args.apply and result != courses:
            save_records(course_path, result, original)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

