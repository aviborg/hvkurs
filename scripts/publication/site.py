"""Build the display records used for publication and local previews."""
from scripts.catalog.audiences import audience_codes
from scripts.catalog.common import course_codes
from scripts.catalog.rules import course_group
from scripts.catalog.session_links import SessionLinks
from scripts.catalog.session_parts import part_bounds


ASSETS = (
    "googleaf21eb2c32c617b2.html",
    "index.html", "favicon.svg", "sitemap.xml", "styles.css", "app.js", "report.js", "issue.js",
    "application.js", "blankett.js", "kursansokan.pdf", "pdf-lib.min.js", "pdf-lib.LICENSE.txt",
)
COURSE_FIELDS = {
    "canonical_kurskod", "alternativa_kurskoder", "kursbenamning", "kursgrupp",
    "har_kursplan", "befattningstaggar", "omfattning", "kursansvarig",
    "syfte", "faststallande_datum", "needs_human_review",
    "innehall", "urval_raw", "genomforande_skola", "examination",
    "kurslitteratur", "slutmal", "delmal", "ovrigt",
}
SESSION_FIELDS = {
    "session_id", "installd", "canonical_kurskoder", "kursbenamning", "ar",
    "region", "ansvarig_enhet", "ort", "vecka", "startdatum", "slutdatum",
    "del_av_kurs", "delar", "malgrupp", "sista_ansokningsdag", "ansokningsstatus",
    "needs_human_review",
}


def public_catalog(courses, sessions):
    active = {course.canonical_kurskod for course in courses if course.aktiv}
    combinations = {frozenset(course_codes(key)): key for key in active if "|" in key}
    names = {course.canonical_kurskod: course.kursbenamning for course in courses}

    def display_ref(ref):
        code = ref.canonical_kurskod
        return {"canonical_kurskod": code, "kursbenamning": names.get(code) or ref.kursbenamning or code}

    public_courses = []
    for course in courses:
        if not course.aktiv:
            continue
        row = course.model_dump(include=COURSE_FIELDS)
        row["kursgrupp"] = course_group(course.canonical_kurskod, course.kursbenamning, course.kursgrupp)
        if "|" in course.canonical_kurskod:
            row["delkurser"] = course_codes(course.canonical_kurskod)
        duration = course.omfattning
        row["omfattning"] = {"dagar": duration.dagar, "timmar": duration.timmar}
        prerequisites = course.forkunskapskrav_strukturerad
        row["forkunskaper"] = {
            "kurser": [{"typ": group.typ, "alternativ": [display_ref(ref) for ref in group.alternativ]}
                       for group in prerequisites.kurser],
            "ovriga_krav": prerequisites.ovriga_krav,
        }
        row["ger_behorighet_till"] = [
            {**display_ref(ref), "villkor": ref.villkor}
            for ref in course.ger_behorighet_till
        ]
        row["forkunskaper"]["raw_text"] = prerequisites.raw_text
        public_courses.append(row)
    public_sessions = []
    links = SessionLinks(courses)
    by_code = {c["canonical_kurskod"]: c for c in public_courses}
    for session in sessions:
        codes = session.canonical_kurskoder
        if session.olosta_kurskoder:
            codes, _ = links.split(codes + session.olosta_kurskoder)
        combined = combinations.get(frozenset(codes))
        if codes and not combined and active.isdisjoint(codes):
            continue
        row = session.model_dump(include=SESSION_FIELDS)
        row.update(part_bounds(session.delar))
        row["canonical_kurskoder"] = [code for code in codes if code in active]
        if session.malgrupp and len(codes) == 1 and codes[0] in active:
            # Resolve the source's audience mapping against live codes, including promoted aliases.
            variants = {}
            for printed, label in audience_codes(session.raw_kurskod).items():
                linked, _ = links.split([printed])
                if linked and linked[0] in active:
                    variants[linked[0]] = label
            code = codes[0]
            if variants.pop(code, None) == session.malgrupp and variants:
                row["malgruppsalternativ"] = variants
                course = by_code[code]
                course["malgrupp"] = session.malgrupp
                course.setdefault("malgruppsalternativ", {}).update(variants)
        if combined:
            row["kombinerad_kurskod"] = combined
        row["delar"] = [part.model_dump(exclude={"datum_raw"}) for part in session.delar]
        public_sessions.append(row)
    return {"courses": public_courses, "sessions": public_sessions}
