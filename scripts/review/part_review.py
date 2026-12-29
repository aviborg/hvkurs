"""Reconcile a complete sequence of meetings with previously reviewed sessions."""
from collections import defaultdict

from scripts.catalog.common import fingerprint, parse_date
from scripts.catalog.models import Session
from scripts.catalog.session_parts import identify, merge, part_bounds, source_code, undated_study


def meetings(session):
    return [p for p in session.delar if not undated_study(p)]


def same_dates(before, after):
    if not (before.startdatum and after.startdatum and before.slutdatum == after.slutdatum and after.slutdatum):
        return False
    if before.startdatum == after.startdatum:
        return True
    # A one-day discrepancy is a possible match only with a common end and week.
    if not before.vecka or before.vecka != after.vecka:
        return False
    try:
        return abs((parse_date(before.startdatum) - parse_date(after.startdatum)).days) == 1
    except ValueError:
        return False


def previous_series(session, existing):
    """Require a unique match for the entire sequence, never just one common weekend."""
    dates = meetings(session)
    if len(dates) < 2 or len(session.canonical_kurskoder) != 1:
        return None
    singles = defaultdict(list)
    matches = []
    for old in existing:
        if (old.ar != session.ar or old.region.casefold() != session.region.casefold()
                or old.canonical_kurskoder != session.canonical_kurskoder
                or any(a and b and a.casefold() != b.casefold()
                       for a, b in ((old.ort, session.ort), (old.malgrupp, session.malgrupp)))):
            continue
        if old.delar:
            earlier = meetings(old)
            if (len(earlier) == len(dates) and any(undated_study(p) for p in session.delar)
                    and all(same_dates(a, b) for a, b in zip(earlier, dates))):
                matches.append(([old], old))
        elif label := identify(old):
            number = label[2]
            if number and number <= len(dates) and same_dates(old, dates[number - 1]):
                singles[number].append(old)
    if matches and singles:
        return None
    if all(len(singles[i]) == 1 for i in range(1, len(dates) + 1)):
        rows = [singles[i][0] for i in range(1, len(dates) + 1)]
        if combined := merge(rows, [identify(p) for p in rows]):
            matches.append((rows, combined))
    return matches[0] if len(matches) == 1 else None


def reconcile_parts(entry, session, existing):
    if not session.delar or entry.get("part_match"):
        return
    match = previous_series(session, existing)
    if not match:
        return
    rows, prior = match
    latest = session.model_dump(include={"startdatum", "delar"})
    messages = []
    for index, (old, new) in enumerate(zip(meetings(prior), meetings(session)), 1):
        if old.startdatum == new.startdatum:
            continue
        old_days = (parse_date(old.slutdatum) - parse_date(old.startdatum)).days + 1
        messages.append(f"Del {index} börjar {old.startdatum} i den granskade katalogen och "
                        f"{new.startdatum} i den nya. Slutdatum är {new.slutdatum}.")
        if new.dagar == old_days:
            new.startdatum = old.startdatum
            messages.append(f"Förslaget använder {old.startdatum} eftersom det ger {old_days} dagar.")
    for field in ("malgrupp", "ort", "ansvarig_enhet", "sista_ansokningsdag"):
        if not getattr(session, field):
            setattr(session, field, getattr(prior, field))
    for field, value in part_bounds(session.delar).items():
        setattr(session, field, value)
    entry["part_match"] = dict(ids=[r.session_id for r in rows], before=prior.model_dump(), latest=latest,
                               messages=messages, revision=fingerprint([r.model_dump() for r in rows]))


def draft_groups(items):
    """Offer a fresh preview for older drafts. No saved decision is changed by viewing it."""
    groups = defaultdict(list)
    for item in items:
        decision = item.get("decision", {})
        if item["kind"] != "sessions" or decision.get("action") not in (None, "accept") or decision.get("alias"):
            continue
        row = Session.model_validate(decision.get("row") or item["candidate"])
        label = identify(row)
        if label and label[2] and source_code(row):
            groups[source_code(row), label[0].casefold(), row.region, row.ar].append((label, row, item))
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda triple: triple[0][2])
        labels, rows, entries = zip(*group)
        combined = merge(rows, labels)
        if not combined or not any(undated_study(p) for p in combined.delar):
            continue
        combined.import_keys = sorted({key for row in rows for key in row.import_keys})
        combined.review_note = "\n".join(line for line in (combined.review_note or "").splitlines()
                                         if not line.startswith("delar: Kontrollera om fler delar")) or None
        marks = {key:"Tidigare markerat fält." for item in entries
                 for key in item.get("decision", {}).get("marks", [])}
        combined.needs_human_review = bool(combined.review_note or marks)
        pages = list(dict.fromkeys(i["page"] for i in entries if i.get("page")))
        yield dict(id=entries[0]["id"], kind="sessions", candidate=combined.model_dump(),
                   group_ids=[item["id"] for item in entries], flags=marks, matches=[],
                   page=pages[0] if pages else None, pages=pages,
                   excerpt=" … ".join(dict.fromkeys(i["excerpt"] for i in entries if i.get("excerpt"))))


def fold_previous(entry, decision, table, touched):
    """Apply the exact reviewed match, retaining the first ID and all sources and import keys."""
    match = entry["part_match"]
    ids = match["ids"]
    if not decision.get("confirmed") or decision.get("target") != ids[0]:
        raise ValueError("Bekräfta sammanslagningen av kursdelarna.")
    if any(key not in table or ("sessions", key) in touched for key in ids):
        raise ValueError("Ett tidigare kurstillfälle saknas eller har redan uppdaterats.")
    rows = [Session.model_validate(table[key]) for key in ids]
    if fingerprint([r.model_dump() for r in rows]) != match["revision"]:
        raise ValueError("Tidigare kursdelar har ändrats. Kontrollera sammanslagningen igen.")
    first = table[ids[0]]
    for key in ids[1:]:
        other = table.pop(key)
        for field in ("kallor", "import_keys"):
            first[field] = sorted(set(first[field] + other[field]))
        touched.add(("sessions", key))
