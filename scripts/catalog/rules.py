"""Evidence used both by local review and by AI comparison."""
import re
from datetime import date
from typing import get_args

from scripts.catalog.models import Course

GROUPS = {}
for group in get_args(Course.model_fields["kursgrupp"].annotation):
    GROUPS[group.casefold()] = group
    if group.endswith("utbildningar"):
        GROUPS[group.removesuffix("utbildningar").casefold() + "kurser"] = group
GROUPS["grundläggande militärutbildning"] = "Övrigt"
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


TABLE_HEADER = re.compile(r"\b(?:kurskod\s+(?:kursbenämning|kursnamn)|(?:kursbenämning|kursnamn)\s+kurskod)\b", re.I)
TABLE_GROUP = re.compile(r"\b(" + "|".join(re.escape(k) for k in GROUPS) + r")\s*[:–-]?\s*$", re.I)


def schedule_heading(page, position):
    """Only use the heading immediately above the row's own table on this page."""
    headers = list(TABLE_HEADER.finditer(page, 0, position))
    if headers:
        heading = TABLE_GROUP.search(page, 0, headers[-1].start())
        if heading:
            return GROUPS[heading[1].casefold()]


def chapter_pages(pages):
    """Use section headings above syllabus titles, ignoring dotted table-of-contents entries."""
    result = {}
    current = None
    for number, page in enumerate(pages, 1):
        if "..." in page[:180]:
            continue
        heading = re.sub(r"^\s*(?:\d+\s+)?", "", page).casefold().strip()
        match = re.match(r"([\w-]+(?:utbildningar|kurser)|grundläggande militärutbildning)\b", heading)
        if match and (heading == match[1] or "kurskod:" in heading[:250]):
            current = GROUPS.get(match[1])
        if current and ("kurskod:" in heading or "kursinnehåll och undervisningsformer" in heading):
            result[number] = current
    return result


def past_date(value):
    if not value or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        return date.fromisoformat(value) < date.today()
    except ValueError:
        return False


def normalize_approval(row, old, flags):
    key = "faststallande_datum"
    value = (row[key] or "").strip()
    previous = old.get(key)
    match = re.match(r"^(\d{4}-\d{2}-\d{2})(?:\s|$)", value)
    if match and past_date(match[1]) and not re.search(r"\d{2}-\d{2}-\d{2}", value[10:]):
        row[key] = match[1]
    elif past_date(previous) and re.match(r"^" + re.escape(previous[2:]) + r"(?:\s+[^0-9]*)?$", value):
        row[key] = previous
    elif not value and past_date(previous) and re.search(
            r"(?m)^faststallande_datum:.*(?<!\d)" + previous[2:] + r"\b", row.get("review_note") or ""):
        row[key] = previous
    elif value:
        flags[key] = "Kontrollera fastställelsedatumet. Ange ett passerat datum i formatet ÅÅÅÅ-MM-DD."


def wording(value):
    """Compare equivalent school terms without rewriting the latest source."""
    if isinstance(value, str):
        text = re.sub(r"\b(?:utbildningsgrupp|mr[\s–-]*grupp)(?=\b|(?:en|er|erna)\b)", "mr-grupp", value.casefold())
        return re.sub(r"[\s;]+", " ", text).strip().rstrip(".")
    if isinstance(value, list):
        return [wording(item) for item in value]
    if isinstance(value, dict):
        return {key: wording(item) for key, item in value.items()}
    return value


def settled_fields(row, old, chapter=None):
    fields = {k for k in row if k in old and wording(row[k]) == wording(old[k])}
    if past_date(row.get("faststallande_datum")):
        fields.add("faststallande_datum")
    if chapter or group_rule(row.get("canonical_kurskod"), row.get("kursbenamning")):
        fields.add("kursgrupp")
    return fields
