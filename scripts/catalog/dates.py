"""ISO week windows are proposals. Preserve the printed facts independently."""
import re
from datetime import date, timedelta

from scripts.catalog.common import parse_date
from scripts.catalog.session_parts import WEEK

RANGE = re.compile(WEEK + r"(?:\s*[-–—]\s*" + WEEK + r")?", re.I)
MONTHS = "jan feb mar apr maj jun jul aug sep okt nov dec".split()


def display_weeks(start, end):
    """Derive YWW from the ISO week-year, including dates on either side of New Year."""
    def label(value):
        year, week, _ = value.isocalendar()
        return f"{year % 10}{week:02}"

    if not start or not end or start > end:
        return None
    return label(start) if start.isocalendar()[:2] == end.isocalendar()[:2] else f"{label(start)}–{label(end)}"


def comparable(a, b):
    if a.session_id == b.session_id or b.delar or b.installd or a.region.casefold() != b.region.casefold():
        return False
    if not a.canonical_kurskoder or set(a.canonical_kurskoder) != set(b.canonical_kurskoder):
        return False
    return all(not x or not y or x.casefold() == y.casefold()
               for x, y in ((a.malgrupp,b.malgrupp), (a.ort,b.ort)))


def schedule_advice(session, courses, existing):
    """Propose repairs for contradictory explicit dates. Never rewrite the printed row."""
    if session.delar or not session.vecka or not (session.startdatum and session.slutdatum):
        return None
    try:
        start, end, deadline = map(parse_date, (session.startdatum, session.slutdatum, session.sista_ansokningsdag))
    except ValueError:
        return None
    derived = display_weeks(start, end)
    if session.ar != start.year or re.search(r"anmäl|ansök|sista dag", session.datum_raw or "", re.I):
        return None
    match = RANGE.fullmatch(session.vecka.strip())
    if not match:
        return None
    try:
        first, last = week_window(session.vecka, session.ar)
    except ValueError:
        # A misprinted year digit may leave both week numbers perfectly consistent.
        if (derived and start.year != end.year and match[6] and
                (int(match[3]), int(match[6])) == (start.isocalendar().week, end.isocalendar().week)
                and (not deadline or deadline <= start)):
            return dict(derived=derived)
        return None
    start_ok = first <= start < first + timedelta(days=7)
    end_ok = last - timedelta(days=7) < end <= last
    if start_ok and end_ok and start <= end:
        return None

    def offer(a, b, field, reason, **extra):
        return dict(field=field, dates=dict(startdatum=a.isoformat(), slutdatum=b.isoformat()),
                    derived=display_weeks(a,b), reason=reason, **extra)

    if deadline and deadline > start:
        if not (end_ok and deadline <= first and not match[6] and not start_ok):
            return None
        # A separately reviewed registration with the same deadline and end is stronger
        # evidence than the weekday pattern of a different offering.
        peers = [s for s in existing if comparable(session,s)]
        matches = [s for s in peers if s.slutdatum == session.slutdatum and
                   s.sista_ansokningsdag == session.sista_ansokningsdag and
                   s.startdatum and first.isoformat() <= s.startdatum <= end.isoformat()]
        if len(matches) == 1:
            peer = matches[0]
            return offer(parse_date(peer.startdatum), end, "startdatum",
                         "Kursstarten ligger före sista ansökningsdag. En annan post har samma kurskod, "
                         "region, slutdatum och sista ansökningsdag. Kontrollera om det är samma tillfälle.",
                         candidates=[peer.session_id], sources=peer.kallor)
        if matches:
            return None
        for peer in peers:
            if not (peer.startdatum and peer.slutdatum):
                continue
            a, b = parse_date(peer.startdatum), parse_date(peer.slutdatum)
            if a.weekday() == 0 and b-a == end-first and a != first:
                return offer(first, end, "startdatum", "Kursstarten ligger före sista ansökningsdag. "
                             "Veckans måndag ger samma veckodagar och längd som ett annat tillfälle "
                             f"({peer.startdatum} – {peer.slutdatum}).", estimated=["startdatum"])
        return None

    if start_ok and start >= end and match[6] and 7 <= (last-first).days <= 27:
        return offer(start, last, "slutdatum", "Slutdatum är samma som eller tidigare än startdatum "
                     "trots flera kursveckor. Sista veckans söndag är en uppskattning.",
                     estimated=["slutdatum"])
    course = courses.get(session.canonical_kurskoder[0]) if len(session.canonical_kurskoder)==1 else None
    days = course.omfattning.dagar if course else None
    if start_ok and not end_ok and days and (end-start).days > days+7:
        for n in range(7):
            candidate = last - timedelta(days=n)
            if (candidate.day == end.day and candidate.year == end.year and
                    abs(candidate.month-end.month) == 1 and
                    days <= (candidate-start).days+1 <= days+2):
                return offer(start, candidate, "slutdatum",
                             f"Tryckt slutdatum ger {(end-start).days+1} kalenderdagar. Kursplanen anger "
                             f"{days:g} utbildningsdagar. Samma dag i en annan månad passar slutveckan.")
    if not derived:
        return None
    # Treat a week label as secondary evidence when both dates are plausible.
    near = first-timedelta(days=7) <= start < first+timedelta(days=14)
    end_near = last-timedelta(days=14) < end <= last+timedelta(days=7)
    if near and (end_near or (start_ok and not match[6])):
        return dict(derived=derived)
    return None


def period_hint(raw, year):
    match = re.search(r"\b(" + "|".join(MONTHS) + r")\w*\s+(\d{4})\b", raw or "", re.I)
    if match:
        return f"{match[2]}-{MONTHS.index(match[1].lower()) + 1:02}"
    return str(year)


def week_window(text, year):
    m = RANGE.fullmatch((text or "").strip())
    if not m or not isinstance(year, int) or not 1900 <= year <= 9999:
        raise ValueError("Vecka eller tillämpligt år saknas.")
    full, digit, start, end_full, end_digit, end = m.groups()
    start, end = int(start), int(end or start)
    end_year = year + (end < start)
    for expected, yyyy, y in ((year, full, digit), (end_year, end_full, end_digit)):
        if (yyyy and int(yyyy) != expected) or (y and int(y) != expected % 10):
            raise ValueError("Kursveckans årtal stämmer inte med schemat.")
    try:
        return date.fromisocalendar(year, start, 1), date.fromisocalendar(end_year, end, 7)
    except ValueError as exc:
        raise ValueError("Ogiltig ISO-vecka.") from exc


def infer_dates(part, year):
    """Return only missing, consistent boundaries and one actionable finding, if any."""
    week = part.get("vecka")
    if not week or not re.search(r"\d", week):
        return {}, None
    if re.search(r"anmäl|ansök|sista dag|\bv\d{3}\s*;\s*v\d{3}\b", part.get("datum_raw") or "", re.I):
        return {}, "Kontrollera om veckan avser ansökan."
    try:
        monday, sunday = week_window(week, year)
        start, end = (parse_date(part.get(k)) for k in ("startdatum", "slutdatum"))
    except ValueError as exc:
        return {}, str(exc)
    if (start and start.isocalendar()[:2] != monday.isocalendar()[:2]) or (
            end and end.isocalendar()[:2] != sunday.isocalendar()[:2]):
        return {}, "Tryckt datum och kursvecka skiljer sig."
    if (start or monday) > (end or sunday):
        return {}, "Omvänd datumordning."
    return {key: value.isoformat() for key, value in (("startdatum", monday), ("slutdatum", sunday))
            if not part.get(key)}, None
