"""Read the public JSON files and prepare display records for the browser."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .common import PUBLIC_FILES, parse_date
from .contracts import COURSES, SESSIONS, Syllabus, validate
from .relationships import join_courses, progressions

ASSETS = (
    "googleaf21eb2c32c617b2.html",
    "index.html", "favicon.svg", "sitemap.xml", "styles.css", "app.js", "report.js", "issue.js",
    "application.js", "blankett.js", "kursansokan.pdf", "pdf-lib.min.js", "pdf-lib.LICENSE.txt",
)

GROUP_RULES = [
    dict(field="canonical_kurskod", prefix="FMUS", group="Musikutbildningar", hint="Från kurskoden FMUS"),
    dict(field="kursbenamning", prefix="IK", group="Instruktörsutbildningar", hint="Från kursnamnet IK"),
]


def group_rule(code, name):
    """A registration code takes precedence over a name prefix, then the chapter."""
    fields = dict(canonical_kurskod=code, kursbenamning=name)
    return next((rule for rule in GROUP_RULES
                 if (fields[rule["field"]] or "").lstrip().upper().startswith(rule["prefix"])), None)


def course_group(code, name, fallback):
    rule = group_rule(code, name)
    return rule["group"] if rule else fallback


def display_weeks(start, end):
    """Derive YWW from the ISO week-year, including dates on either side of New Year."""
    def label(value):
        year, week, _ = value.isocalendar()
        return f"{year % 10}{week:02}"

    if not start or not end or start > end:
        return None
    return label(start) if start.isocalendar()[:2] == end.isocalendar()[:2] else f"{label(start)}–{label(end)}"


def site_catalog(courses, sessions, *, derive_progression=True):
    """Compatibility layer for existing URLs and filters. No private database needed."""
    validate(courses, sessions)
    onward = progressions(courses) if derive_progression else {}
    variant = {v.id:(c, v) for c in courses for v in c.varianter}
    primary = {c.id:c.varianter[0].kurskod or c.id for c in courses}

    def key(c, v):
        if c.komponenter and not v.kurskod:
            return " | ".join(primary[k] for k in c.komponenter)
        return v.kurskod or c.id

    def ref(r):
        if not r.variant_id:
            return dict(canonical_kurskod="", kursbenamning=r.kursbenamning, villkor=r.villkor)
        c, v = variant[r.variant_id]
        return dict(canonical_kurskod=key(c, v), kursbenamning=c.kursbenamning, villkor=r.villkor)

    website = []
    for c, v in variant.values():
        content = c.kursplan or Syllabus()
        row = content.model_dump()
        row.update(canonical_kurskod=key(c, v), kursbenamning=c.kursbenamning,
                   alternativa_kurskoder=v.alternativa_kurskoder,
                   kursgrupp=course_group(v.kurskod, c.kursbenamning, c.kursgrupp),
                   befattningstaggar=[*c.befattningstaggar, *([v.malgrupp] if v.malgrupp and
                                      v.malgrupp not in c.befattningstaggar else [])],
                   har_kursplan=c.kursplan is not None and content.typ=="kursplan",
                   urval_raw=content.urval, malgrupp=v.malgrupp,
                   ger_behorighet_till=[ref(r) for r in onward.get(v.id, content.ger_behorighet_till)])
        if c.komponenter:
            row["delkurser"] = [primary[k] for k in c.komponenter]
        if v.malgrupp:
            row["malgruppsalternativ"] = {key(c, other):other.malgrupp for other in c.varianter
                                           if other != v and other.malgrupp}
        row["forkunskaper"]["kurser"] = [
            dict(typ=g.typ, alternativ=[ref(r) for r in g.alternativ]) for g in content.forkunskaper.kurser]
        website.append(row)
    combined = {frozenset(c["delkurser"]):c["canonical_kurskod"] for c in website if "delkurser" in c}
    lookup = {r["canonical_kurskod"]:r for r in website}
    schedule = []
    for s in sessions:
        keys = [key(*variant[k]) for k in s.variant_ids]
        linked = lookup.get(keys[0], {}) if len(keys) == 1 else {}
        row = s.flat()
        for part in row["delar"]:
            week = display_weeks(parse_date(part["startdatum"]), parse_date(part["slutdatum"]))
            if week:
                part["vecka"] = week
        row.update(session_id=s.id, canonical_kurskoder=keys, kombinerad_kurskod=combined.get(frozenset(keys)),
                   kursbenamning=s.kursbenamning or linked["kursbenamning"],
                   ansokningsstatus=("passed" if s.sista_ansokningsdag and
                                     s.sista_ansokningsdag < datetime.now(ZoneInfo("Europe/Stockholm")).date().isoformat()
                                     else "open" if s.sista_ansokningsdag else "unknown"),
                   malgrupp=s.malgrupp or linked.get("malgrupp"),
                   malgruppsalternativ=linked.get("malgruppsalternativ"))
        scheduled = [p for p in row["delar"] if p["startdatum"] or p["slutdatum"] or p["period"] or not p["dagar"]]
        for field, choose in (("startdatum", min), ("slutdatum", max)):
            dates = [p[field] for p in scheduled]
            row[field] = choose(dates) if dates and all(dates) else None
        anchor = next((value for p in scheduled for value in (p["startdatum"], p["slutdatum"], p["period"])
                       if value), None)
        row["ar"] = int((row["startdatum"] or anchor)[:4]) if anchor else None
        if len(s.delar) == 1 and not (s.delar[0].benamning or s.delar[0].dagar):
            row.update(row["delar"][0])
            row["delar"] = []
        schedule.append(row)
    return {"courses":website, "sessions":schedule}


def read_files(directory):
    paths = [directory / name for name in PUBLIC_FILES]
    if not all(path.is_file() for path in paths[:2]):
        raise ValueError("Both data/courses.json and data/sessions.json are required.")
    return [path.read_bytes() for path in paths if path.is_file()]


def decode_public(files):
    records, sessions, *relationships = [json.loads(data) for data in files]
    if not all(isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
               for rows in (records, sessions)):
        raise ValueError("Expected arrays of courses and sessions.")
    for row in sessions:
        row.pop("ansokan", None)
    if relationships:
        courses = join_courses(records, relationships[0])
    else:
        # Legacy exports embedded both fields. Never silently lose a missing graph.
        for record in records:
            plan = record.get("kursplan")
            if (isinstance(plan, dict) and "ger_behorighet_till" not in plan
                    and "kurser" not in (plan.get("forkunskaper") or {})):
                raise ValueError("Missing data/relationships.json")
        courses = COURSES.validate_python(records)
    pair = courses, SESSIONS.validate_python(sessions, context={"legacy_dates": True})
    validate(*pair)
    return pair


def read_public(directory):
    return decode_public(read_files(directory))


def read_catalog(directory):
    """Load the published catalog and validate its cross-references."""
    return site_catalog(*read_public(directory))
