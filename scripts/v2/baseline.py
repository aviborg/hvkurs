"""Translate the two public arrays into review records without inventing PDF evidence."""
from collections import Counter
from hashlib import sha256
import json
import re

from ..build_site import public_catalog
from ..catalog import COURSES, SESSIONS, course_codes, fingerprint, normalize_code
from ..models import Course as SourceCourse, Session as SourceSession
from .contracts import COURSES as COURSE_LIST, SESSIONS as SESSION_LIST, validate
from .publication import project, site_catalog

FILES = (COURSES, SESSIONS)
KINDS = ("courses", "sessions")


def read_files(root):
    paths = [root / "data" / name for name in FILES]
    if not any(path.exists() for path in paths):
        return None
    if not all(path.is_file() for path in paths):
        raise ValueError("Both data/courses.json and data/sessions.json are required.")
    return [path.read_bytes() for path in paths]


def content_digest(files):
    # Git can change line endings without changing the catalog.
    return fingerprint([sha256(data.replace(b"\r\n", b"\n")).hexdigest() for data in files]) if files else None


def read_pair(files):
    if not files:
        return [], []
    raw = [json.loads(data) for data in files]
    if not all(isinstance(rows, list) and all(isinstance(r, dict) for r in rows) for rows in raw):
        raise ValueError("Expected arrays of courses and sessions.")
    if any(rows and key in rows[0] for rows,key in zip(raw, ("canonical_kurskod", "session_id"))):
        # The original flat export predates durable IDs. Give all clones the same
        # starting identities and discard private fields via the public projection.
        courses = [SourceCourse.model_validate(r) for r in raw[0]]
        sessions = [SourceSession.model_validate(r) for r in raw[1]]
        ids = {}
        for row in public_catalog(courses, sessions)["courses"]:
            code = row["canonical_kurskod"]
            family = sorted({code, *row.get("malgruppsalternativ", {})})
            ids[code] = ("c_"+fingerprint(family)[:32], "v_"+fingerprint(code)[:32])
        return project(dict(zip(KINDS, raw)), ids)
    # Older published V2 files contained a cached application status. It is
    # now derived from the deadline and deliberately not carried into the DB.
    for row in raw[1]:
        row.pop("ansokan", None)
    pair = COURSE_LIST.validate_python(raw[0]), SESSION_LIST.validate_python(raw[1])
    validate(*pair)
    return tuple(sorted(rows, key=lambda row:row.id) for rows in pair)


def serialize(pair):
    return {kind: {r.id:r.model_dump() for r in rows} for kind,rows in zip(KINDS,pair)}


def deserialize(data):
    pair = tuple(adapter.validate_python([data[k][key] for key in sorted(data[k])])
                 for k,adapter in zip(KINDS,(COURSE_LIST, SESSION_LIST)))
    validate(*pair)
    return pair


def source_records(pair):
    """Use the same names, references and dates as the site, retaining hidden IDs."""
    courses, sessions = pair
    view = site_catalog(*pair)
    variants = [(c,v) for c in courses for v in c.varianter]
    names = Counter(normalize_code(c.kursbenamning) for c,v in variants)
    codes = {code for _,v in variants for code in [v.kurskod,*v.alternativa_kurskoder] if code}
    keys, identities, metadata = {}, {}, {}
    for position, ((course,variant),row) in enumerate(zip(variants, view["courses"])):
        public = row["canonical_kurskod"]
        key = public
        if not variant.kurskod and not course.komponenter:
            name = normalize_code(course.kursbenamning)
            key = name if names[name]==1 and name not in codes and "|" not in name else variant.id.upper()
        if public in keys:
            raise ValueError(f"Ambiguous published course key {public}")
        keys[public] = key
        metadata[variant.id] = dict(key=key, coded=bool(variant.kurskod), audience=variant.malgrupp,
                                    position=position)
    result = {kind:{} for kind in KINDS}

    def ref(item):
        code = item["canonical_kurskod"]
        return {**item, "canonical_kurskod": keys.get(code, code)}

    for (course,variant),row in zip(variants,view["courses"]):
        key = keys[row["canonical_kurskod"]]
        for alias in [key,*variant.alternativa_kurskoder]:
            identities[alias] = (course.id,variant.id)
        req = row["forkunskaper"]
        for group in req["kurser"]:
            group["alternativ"] = [{k:v for k,v in ref(r).items() if k != "villkor"} for r in group["alternativ"]]
        fields = {k:v for k,v in row.items() if k in SourceCourse.model_fields}
        fields.update(canonical_kurskod=key, raw_kurskoder=[key] if variant.kurskod else [],
                      forkunskapskrav_strukturerad=req,
                      ger_behorighet_till=[ref(r) for r in row["ger_behorighet_till"]])
        result["courses"][variant.id] = SourceCourse.model_validate(fields).model_dump()

    details = {}
    for session,row in zip(sessions,view["sessions"]):
        linked = [k for public in row["canonical_kurskoder"] for k in course_codes(keys[public])]
        # Public sessions omit raw cells and sometimes have only an undated study period.
        anchor = next((p.startdatum or p.slutdatum or p.period for p in session.delar
                       if p.startdatum or p.slutdatum or p.period), None)
        year = row["ar"] or (int(anchor[:4]) if anchor else None)
        if not year and (match := re.match(r"SES-(\d{4})-", session.id)):
            year = int(match[1])
        if not year:
            raise ValueError(f"Missing year for published session {session.id}")
        parts = [{k:p.get(k) for k in ("benamning","dagar","startdatum","slutdatum","vecka")}
                 for p in row["delar"]]
        fields = {k:v for k,v in row.items() if k in SourceSession.model_fields}
        fields.update(ar=year, canonical_kurskoder=linked, canonical_kurskod=next(iter(linked),""),
                      raw_kurskod=" | ".join(session.registreringskoder.values()) or None, delar=parts)
        result["sessions"][session.id] = SourceSession.model_validate(fields).model_dump()
        details[session.id] = [p.model_dump(exclude_none=True) for p in session.delar]
    return result, identities, dict(variants=metadata, parts=details)


def verify_handoff(pair):
    """A staged export must be usable as the sole input on a second machine."""
    records, identities, metadata = source_records(pair)
    snapshot = {kind:list(rows.values()) for kind,rows in records.items()}
    snapshot["shared"] = metadata
    rebuilt = project(snapshot, identities)
    for kind, published, restored in zip(KINDS, pair, rebuilt):
        if published != restored:
            lookup = {row.id:row for row in restored}
            key = next((r.id for r in published if r != lookup.get(r.id)), "unknown")
            raise ValueError(f"Cannot restore {kind} record {key} on another machine. Check the reviewed data.")
