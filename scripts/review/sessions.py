"""Recompute suggested links from original source data after course decisions."""
from collections import defaultdict

from scripts.catalog.audiences import expand_audiences
from scripts.catalog.common import course_codes, normalize_code
from scripts.catalog.session_matching import first_date, link_courses, related
from scripts.catalog.models import Course, Session
from scripts.review.part_review import draft_groups, reconcile_parts
from scripts.catalog.checks import session_checks, suggested_years
from scripts.review.notes import note_flags
from scripts.catalog.session_links import LEVELS, printed_code
from scripts.catalog.dates import schedule_advice


def session_aliases(item, decision):
    """Only save server-proposed pairs for the links the reviewer approved."""
    if not decision.get("alias"):
        return {}
    row = decision["row"]
    linked = row["canonical_kurskoder"]
    pairs = item.get("alias_pairs")
    if pairs:
        if row.get("olosta_kurskoder") or linked != item["candidate"]["canonical_kurskoder"]:
            raise ValueError("Kurskopplingarna har ändrats. Avmarkera förslaget om alias.")
        return pairs
    alias = normalize_code(item["candidate"]["raw_kurskod"] or "")
    if not printed_code(alias) or len(linked) != 1 or row.get("olosta_kurskoder") or linked[0] == alias:
        raise ValueError("Välj en enskild befintlig kurs för aliaset.")
    return {alias: linked[0]}


def review_directory(items, base):
    courses = {c["canonical_kurskod"]: Course.model_validate(c) for c in base["courses"]}
    aliases = defaultdict(set)
    promoted = {}
    for item in items:
        if item["kind"] != "courses":
            continue
        decision = item.get("decision", {})
        if decision.get("action") in {"reject", "keep"}:
            continue
        original = item["candidate"]
        approved = decision.get("action") == "accept"
        row = decision["row"] if approved else original
        code = (decision.get("target") if approved else None) or row["canonical_kurskod"]
        if not code:
            continue
        if not approved and code in courses:
            continue
        course = Course.model_validate(row)
        course.canonical_kurskod = code
        if code in courses:
            course.alternativa_kurskoder = list(set(course.alternativa_kurskoder + courses[code].alternativa_kurskoder))
        courses[code] = course
        if approved and decision.get("promote") and code != row["canonical_kurskod"]:
            promoted[code] = row["canonical_kurskod"]
        if approved and "|" not in code:
            previous = original["canonical_kurskod"]
            if previous and "|" not in previous and previous != code:
                aliases[previous].add(code)
    for item in items:
        decision = item.get("decision", {})
        if item["kind"] == "sessions" and decision.get("action") == "accept" and decision.get("alias"):
            for alias, target in session_aliases(item, decision).items():
                if target in courses and alias not in courses:
                    aliases[alias].add(target)
    # Corrections apply only while the original code has no independent owner.
    for alias, targets in aliases.items():
        if alias not in courses and len(targets) == 1:
            courses[next(iter(targets))].alternativa_kurskoder.append(alias)
    for old, new in promoted.items():
        if new in courses:
            raise ValueError(f"{new} används redan av en annan kurs.")
        course = courses.pop(old)
        course.canonical_kurskod = new
        course.alternativa_kurskoder = sorted((set(course.alternativa_kurskoder) | {old}) - {new})
        courses[new] = course
    return list(courses.values())


def refresh_pending_combinations(items, base):
    """Project new matching rules on older undecided proposals without changing saved edits."""
    pending = {item["id"] for item in items if item["kind"] == "sessions" and not item.get("decision")
               and item["candidate"].get("olosta_kurskoder")
               and LEVELS.fullmatch(item["candidate"]["kursbenamning"].strip())}
    pending.update(expand_audiences(items))
    if pending:
        refresh_sessions(items, base, pending)


def refresh_sessions(items, base, pending=None):
    courses = review_directory(items, base)
    directory = {c.canonical_kurskod: c for c in courses}
    # Compare against this document until the reviewer chooses which syllabus to use.
    for item in items:
        if item["kind"] == "courses" and not item.get("decision"):
            incoming = Course.model_validate(item["candidate"])
            if incoming.omfattning.dagar:
                directory[incoming.canonical_kurskod] = incoming
    existing = [Session.model_validate(s) for s in base["sessions"]]
    combinations = {frozenset(course_codes(c.canonical_kurskod)) for c in courses if "|" in c.canonical_kurskod}
    same_day = defaultdict(list)
    for item in items:
        if item["kind"] != "sessions":
            continue
        decision = item.get("decision", {})
        if decision.get("action") == "reject":
            continue
        if decision or "source_link" not in item or (pending is not None and item["id"] not in pending):
            # A saved override or deferred edit belongs to the reviewer.
            session = Session.model_validate(item["candidate"])
            if decision.get("action") == "accept":
                session = Session.model_validate(decision["row"])
            flags = None
        else:
            row = item["candidate"]
            session = Session.model_validate({**row, **item["source_link"]})
            pairs = link_courses(session, courses, base.get("learning"))
            if pending is not None and not pairs and not item.get("audience"):
                continue
            flags = item["flags"] = dict(item["source_flags"])
            item.pop("alias_pairs", None)
            if pairs:
                item["alias_pairs"] = pairs
                flags["canonical_kurskoder"] = "Kontrollera föreslagna alias för varje kursnivå."
            reconcile_parts(item, session, existing)
            codes = session.canonical_kurskoder
            if not codes and not item.get("audience"):
                flags["canonical_kurskoder"] = "Kontrollera kopplingen till kursplanen."
            elif frozenset(codes) not in combinations and any(
                not c.raw_kurskoder and c.canonical_kurskod in codes
                and normalize_code(c.kursbenamning) == c.canonical_kurskod for c in courses
            ):
                flags["canonical_kurskoder"] = "Kontrollera kurs utan officiell kod."
            updated = session.model_dump()
            flags.update(note_flags(updated, set()))
            calendar = None
            if "calendar" in item:
                calendar = item["calendar"] = schedule_advice(session, directory, existing)
                item.pop("suggested_dates", None)
            session_checks(session, directory, flags, check_weeks=not calendar)
            if dates := suggested_years(session):
                item["suggested_dates"] = dates
            if row["canonical_kurskoder"] != codes:
                item.pop("advice", None)
            item["candidate"] = updated
            if item.get("part_match"):
                item["matches"] = item["part_match"]["ids"]
            else:
                item["matches"] = [s.session_id for s in existing if related(s, session)]
                if not item["matches"] and item.get("schedule_alternatives"):
                    item["matches"] = item["schedule_alternatives"]
            if item["matches"] and not item.get("part_match"):
                flags["startdatum"] = "Kontrollera om detta är ett befintligt tillfälle."
            if calendar and calendar.get("dates"):
                item["suggested_dates"] = calendar["dates"]
                flags[calendar["field"]] = calendar["reason"]
                if calendar.get("candidates"):
                    item["matches"] = list(dict.fromkeys([*calendar["candidates"], *item["matches"]]))
        if start := first_date(session):
            for other, other_flags in same_day[start]:
                if related(other, session):
                    for warnings in (other_flags, flags):
                        if warnings is not None:
                            warnings["startdatum"] = "Möjlig dubblett samma dag i dokumentet."
            same_day[start].append((session, flags))


def part_offers(items, base):
    offers = list(draft_groups(items))
    for offer in offers:
        offer.update(source_link={}, source_flags=offer["flags"])
        refresh_sessions([i for i in items if i["kind"] == "courses"] + [offer], base)
    return offers
