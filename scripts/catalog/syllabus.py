"""Preserve omitted syllabus content without carrying over old review decisions."""
from copy import deepcopy

from scripts.catalog.models import Course

CONTENT = set(Course.model_fields) - {
    "canonical_kurskod", "alternativa_kurskoder", "raw_kurskoder", "kallor",
    "needs_human_review", "review_note", "aktiv", "har_kursplan", "kursbenamning",
}


def missing(value):
    if isinstance(value, dict):
        return all(missing(v) for v in value.values())
    if isinstance(value, str):
        return not value.strip()
    return value is None or value == []


def merge_syllabus(old, incoming, edited, cleared=(), previous_sources=None):
    """Fill absent fields as units. Never splice pieces of different prerequisite rules."""
    previous_sources = previous_sources or {}
    retained = {}
    for key in sorted(CONTENT):
        if key in cleared or missing(old[key]):
            continue
        if missing(incoming[key]) and missing(edited[key]):
            edited[key] = deepcopy(old[key])
        if edited[key] == old[key] and incoming[key] != old[key]:
            retained[key] = previous_sources.get(key, old["kallor"])
    return retained
