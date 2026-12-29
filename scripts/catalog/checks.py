"""Cross-check extracted facts before comparing a PDF with the reviewed catalog."""
import re
from collections import Counter, defaultdict

from scripts.catalog.common import normalize_code, parse_date
from scripts.catalog.session_links import LEVELS, combined_aliases, title_key, title_score
from scripts.catalog.session_parts import WEEK


def schedule_codes(courses, sessions, reviewed, suggest=None):
    """Reconcile the PDF's descriptions with its printed schedule before catalog matching."""
    candidates = defaultdict(dict)
    unmatched = {}
    owners = {key: c.canonical_kurskod for c in reviewed
              for key in (c.canonical_kurskod, *c.alternativa_kurskoder)}
    def literal(text):
        return re.sub(r"[\W_]", "", text.casefold())

    for event in sessions:
        raw = event.raw_kurskod or ""
        code = normalize_code(raw)
        printed = [code]
        if not re.fullmatch(r"[A-ZÅÄÖ]{3}[A-ZÅÄÖ0-9]{8,9}", code) or not any(c.isdigit() for c in code):
            if not LEVELS.fullmatch(event.kursbenamning.strip()):
                continue
            printed = [normalize_code(s) for s in re.split(r"[\r\n|,;]+|\\[rn]", raw) if s.strip()]
            if len(printed) != 2 or len(set(printed)) != 2:
                continue
            pairs = combined_aliases(event.kursbenamning, printed, reviewed)
            targets = [owners.get(s) or pairs.get(s) for s in printed]
            if not all(targets) or len(set(targets)) != 2:
                continue
            code = " | ".join(targets)
        scores = [title_score(event.kursbenamning, c.kursbenamning) for c in courses]
        if len(printed) == 2:
            prefix = title_key(event.kursbenamning) + " "
            scores = [score or (2 if title_key(c.kursbenamning).startswith(prefix) else 0)
                      for score, c in zip(scores, courses)]
        best = max(scores, default=0)
        if best and scores.count(best) == 1:
            candidates[scores.index(best)][code] = (best, event, printed)
        elif not best and len(printed) == 1:
            unmatched[code] = event
    assigned = {code for choices in candidates.values() for code in choices}
    schedule = {code: s.kursbenamning for code, s in unmatched.items() if code not in assigned}
    titles = {i: c.kursbenamning for i, c in enumerate(courses)
              if i not in candidates and not c.raw_kurskoder and not c.canonical_kurskod}
    if suggest and titles and schedule:
        links = suggest(titles, schedule)
        ids = Counter(link.index for link in links)
        codes = Counter(link.code for link in links)
        for link in links:
            if (link.index in titles and link.code in schedule and ids[link.index] == codes[link.code] == 1
                    and re.findall(r"\d+", titles[link.index]) == re.findall(r"\d+", schedule[link.code])):
                candidates[link.index][link.code] = (0, unmatched[link.code], [link.code])
    evidence = {}
    for index, choices in candidates.items():
        course = courses[index]
        code = normalize_code(course.canonical_kurskod)
        fallback = not code or literal(code) == literal(course.kursbenamning)
        if len(choices) != 1:
            evidence[index] = ("Flera koder i schemat: " + ", ".join(sorted(choices)), True)
            continue
        source, (score, event, printed) = next(iter(choices.items()))
        if not fallback and code == source:
            continue
        origin = "Schema" if score else "AI-förslag från schemat"
        message = f"{origin}: {event.kursbenamning} · {source}"
        if fallback and not any(normalize_code(raw) != source and literal(raw) != literal(course.kursbenamning)
                                for raw in course.raw_kurskoder):
            course.canonical_kurskod = source
            course.raw_kurskoder = printed if len(printed) > 1 else [event.raw_kurskod]
            evidence[index] = (message, score < 3)
        else:
            evidence[index] = (message + ". Kontrollera avvikande kurskod.", True)
    return evidence


def suggested_years(session):
    """Offer a year-only repair when a dated anchor and both printed weeks agree."""
    if session.delar or not session.startdatum or not session.slutdatum:
        return {}
    week = re.fullmatch(r"[vV]?(\d)(\d\d)(?:\s*[-–—]\s*\1?(\d\d))?", (session.vecka or "").strip())
    if not week:
        return {}
    try:
        start, end, deadline = map(parse_date, (session.startdatum, session.slutdatum, session.sista_ansokningsdag))
    except ValueError:
        return {}
    anchors = {d.year for d in (start, end, deadline) if d and d.year % 10 == int(week[1])}
    if len(anchors) != 1:
        return {}
    year = anchors.pop()
    if start.year == end.year == year:
        return {}
    try:
        first, last = start.replace(year=year), end.replace(year=year)
    except ValueError:
        return {}
    if first > last or (deadline and deadline > first):
        return {}
    if (first.isocalendar()[:2] != (year, int(week[2])) or
            last.isocalendar()[:2] != (year, int(week[3] or week[2]))):
        return {}
    return {"startdatum": first.isoformat(), "slutdatum": last.isoformat()}


def session_checks(session, courses, flags, *, check_weeks=True):
    """Flag conflicting facts. Never manufacture dates for a gap in instruction."""
    try:
        start, end, deadline = map(parse_date, (session.startdatum, session.slutdatum, session.sista_ansokningsdag))
    except ValueError:
        flags["startdatum"] = "Kontrollera datumformatet."
        return
    if start and session.ar != start.year:
        flags["ar"] = "Året stämmer inte med kursstarten."
    if start and deadline and deadline > start:
        flags["sista_ansokningsdag"] = "Sista ansökningsdag ligger efter kursstarten."
    if start and end and end < start:
        flags["slutdatum"] = "Slutdatum ligger före kursstarten."
    # A split session's top-level week can describe only its first meeting.
    for index, period in enumerate(session.delar or [session], 1):
        if not check_weeks:
            break
        week = re.fullmatch(WEEK + r"(?:\s*[-–—]\s*" + WEEK + r")?", (period.vecka or "").strip(), re.I)
        if not week:
            continue
        for field, offset in (("startdatum", 0), ("slutdatum", 3 if week[6] else 0)):
            try:
                value = parse_date(getattr(period, field))
            except ValueError:
                flags["delar"] = f"Del {index}: Kontrollera datumformatet."
                continue
            if not value:
                continue
            year, number, _ = value.isocalendar()
            full, digit, expected = week.groups()[offset:offset+3]
            if ((full and int(full) != year) or (digit and int(digit) != year % 10)
                    or int(expected) != number):
                message = f"Datumet {value} stämmer inte med kursvecka {period.vecka}."
                if session.delar:
                    flags.setdefault("delar", f"Del {index}: {message}")
                else:
                    flags[field] = message
    days = 0
    for index, part in enumerate(session.delar or [session], 1):
        try:
            a, z = parse_date(part.startdatum), parse_date(part.slutdatum)
        except ValueError:
            flags["delar"] = "Kontrollera kursdelarnas datum."
            return
        span = (z - a).days + 1 if a and z and a <= z else None
        stated = getattr(part, "dagar", None)
        if stated and span and stated > span:
            flags.setdefault("delar", f"Del {index} anges som {stated} dagar men datumen omfattar {span}.")
        if not (stated or span):
            return
        days += stated or span
    if len(session.canonical_kurskoder) != 1:
        return
    course = courses.get(session.canonical_kurskoder[0])
    if not course:
        return
    duration = course.omfattning
    if not session.delar and re.search(r"uppdelat|två perioder|veckovila|[0-9]\s*\+\s*[0-9]",
                                       duration.raw_text or "", re.I):
        flags["delar"] = "Kursplanen anger flera perioder. Kontrollera delarnas datum mot källan."
    if duration.dagar and days != duration.dagar:
        flags.setdefault("slutdatum", f"Kursplanen anger {duration.dagar:g} dagar. Schemat omfattar "
                         f"{days} dagar. Kontrollera eventuella uppehåll.")
