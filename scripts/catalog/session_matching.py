"""Match extracted sessions to reviewed courses and earlier sessions."""
import re
from collections import defaultdict

from scripts.catalog.audiences import audience_codes
from scripts.catalog.common import course_codes, normalize_code
from scripts.catalog.session_links import (SessionLinks, combined_aliases, course_title, matching_titles,
                            name_key, printed_code, title_key, title_score)

SOURCE_FIELDS = {"session_id", "import_keys", "kallor", "needs_human_review", "review_note", "olosta_kurskoder"}


def flag(session, note):
    session.needs_human_review = True
    if note not in (session.review_note or ""):
        session.review_note = " ".join(filter(None, (session.review_note, note)))


def normalized_name(value):
    return " ".join(value.casefold().split())


def link_courses(session, courses, memory=None):
    # Explicit audience codes take precedence over a shared title, even when only
    # one variant has a syllabus. Do not infer aliases between the variants.
    for code, label in audience_codes(session.raw_kurskod).items():
        if label == session.malgrupp:
            linked, pending = SessionLinks(courses).split([code])
            session.canonical_kurskoder = linked
            session.canonical_kurskod = linked[0] if linked else ""
            session.olosta_kurskoder = pending
            session.kursbenamning = course_title(session.kursbenamning)
            return {}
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
    if not raw:
        learned = (memory or {}).get("session:" + name_key(session.kursbenamning), [])
        if learned:
            owners = {resolve(code) for code in learned}
            by_name = owners if None not in owners and len(owners) == 1 and not by_name - owners else set()
        elif not by_name:
            by_name = {c.canonical_kurskod for c in courses
                       if name_key(c.canonical_kurskod) == name_key(session.kursbenamning)
                       or title_score(session.kursbenamning, c.kursbenamning) >= 2}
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
    if first_date(old) and first_date(new) and not same_time and audience_codes(new.raw_kurskod):
        return False
    same_place = bool(old.ort and new.ort and normalized_name(old.ort) == normalized_name(new.ort))
    same_unit = bool(old.ansvarig_enhet and new.ansvarig_enhet and normalized_name(old.ansvarig_enhet) == normalized_name(new.ansvarig_enhet))
    shared_source = bool(set(old.kallor).intersection(new.kallor))
    return same_time or (same_name and (same_place or same_unit or shared_source))
