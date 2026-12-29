"""Validation of working records before projection to the public schema."""
from collections import Counter

from scripts.catalog.common import course_codes, normalize_code, parse_date
from scripts.catalog.checks import session_checks
from scripts.catalog.session_parts import part_bounds


def check_catalog(courses, sessions):
    errors, warnings = [], []
    directory = {c.canonical_kurskod: c for c in courses}
    codes = set(directory)
    names = {c.canonical_kurskod: c.kursbenamning.strip().casefold() for c in courses}
    aliases = {code: code for code in codes}
    combinations = {}
    raw_codes = {}
    for code, count in Counter(c.canonical_kurskod for c in courses).items():
        if count > 1:
            errors.append(f"Duplicate course code: {code}")
    for c in courses:
        code = c.canonical_kurskod
        if not code or normalize_code(code) != code:
            errors.append(f"Invalid canonical course code: {code!r}")
        parts = frozenset()
        if "|" in code:
            try:
                parts = frozenset(course_codes(code))
            except ValueError as exc:
                errors.append(f"{code}: {exc}")
            if parts in combinations:
                errors.append(f"Duplicate combination: {code} and {combinations[parts]}")
            combinations[parts] = code
            if c.alternativa_kurskoder:
                errors.append(f"Combined syllabus cannot own aliases: {code}")
        for alias in c.alternativa_kurskoder:
            key = normalize_code(alias)
            if not key or "|" in key or aliases.get(key, code) != code:
                errors.append(f"Ambiguous approved alias {alias!r} for {code}")
            else:
                aliases[key] = code
        for raw in c.raw_kurskoder:
            if normalize_code(raw) in parts:
                continue
            raw_codes.setdefault(normalize_code(raw), set()).add(code)
        check_dates(c, code, ["faststallande_datum", "katalogdatum"], errors)
        refs = [ref for group in c.forkunskapskrav_strukturerad.kurser for ref in group.alternativ]
        for ref in [*refs, *c.ger_behorighet_till]:
            if not ref.canonical_kurskod:
                warnings.append(f"{code}: unlinked course name {ref.kursbenamning}")
            elif ref.canonical_kurskod not in codes:
                warnings.append(f"{code}: unknown course reference {ref.canonical_kurskod}")
            elif ref.kursbenamning and ref.kursbenamning.strip().casefold() != names[ref.canonical_kurskod]:
                warnings.append(f"{code}: review reference to {ref.canonical_kurskod} ({ref.kursbenamning})")
        if c.needs_human_review:
            warnings.append(f"{code}: {c.review_note or 'Syllabus needs review'}")
    for raw, owners in sorted(raw_codes.items()):
        known_owners = owners | ({aliases[raw]} if raw in aliases else set())
        if raw and len(known_owners) > 1:
            warnings.append(f"Source code {raw!r} is ambiguous: {', '.join(sorted(known_owners))}")

    for sid, count in Counter(s.session_id for s in sessions).items():
        if not sid or count > 1:
            errors.append(f"Missing or duplicate session ID: {sid!r}")
    for s in sessions:
        sid = s.session_id
        linked = frozenset(s.canonical_kurskoder)
        if any("|" in code for code in linked):
            errors.append(f"{sid}: list component codes separately")
        if linked not in combinations:
            for code in sorted(linked - codes):
                errors.append(f"{sid}: unknown linked course {code}")
        if len(set(s.canonical_kurskoder)) != len(s.canonical_kurskoder):
            errors.append(f"{sid}: duplicate linked course codes")
        if s.canonical_kurskod != next(iter(s.canonical_kurskoder), ""):
            errors.append(f"{sid}: primary code must match the first linked course")
        if s.olosta_kurskoder:
            pending = set(s.olosta_kurskoder)
            if (pending & linked or len(pending) != len(s.olosta_kurskoder)
                    or any(not code or "|" in code or normalize_code(code) != code for code in pending)):
                errors.append(f"{sid}: invalid pending course codes")
            warnings.append(f"{sid}: waiting for syllabus ({', '.join(s.olosta_kurskoder)})")
        elif not s.canonical_kurskoder:
            warnings.append(f"{sid}: no linked course ({s.kursbenamning})")
        if s.needs_human_review:
            warnings.append(f"{sid}: {s.review_note or 'Session needs review'}")
        if not 1900 <= s.ar <= 9999:
            errors.append(f"{sid}: invalid session year")
        check_dates(s, sid, ["startdatum", "slutdatum", "sista_ansokningsdag"], errors)
        for index, part in enumerate(s.delar, 1):
            check_dates(part, f"{sid} part {index}", ["startdatum", "slutdatum"], errors)
        bounds = part_bounds(s.delar)
        for field, date in bounds.items():
            if getattr(s, field) != date:
                warnings.append(f"{sid}: {field} differs from course parts ({date})")
        flags = {}
        session_checks(s.model_copy(update=bounds), directory, flags)
        warnings.extend(f"{sid}: {key}: {message}" for key, message in flags.items())
    return {"courses": len(courses), "sessions": len(sessions), "errors": errors, "warnings": warnings}


def check_dates(record, key, fields, errors):
    dates = {}
    for field in fields:
        try:
            dates[field] = parse_date(getattr(record, field))
        except ValueError:
            errors.append(f"{key}: invalid ISO date in {field}: {getattr(record, field)!r}")
    start, end = dates.get("startdatum"), dates.get("slutdatum")
    if start and end and start > end:
        errors.append(f"{key}: start date falls after end date")


def require_valid(courses, sessions):
    errors = check_catalog(courses, sessions)["errors"]
    if errors:
        raise ValueError("\n".join(errors))
