"""Recover fields split by the original line-based review importer, without API calls."""
import re
from itertools import accumulate

from .catalog import normalize_code
from .pdf_reader import line_chunks, syllabus_starts
from .syllabus import CONTENT, missing


# Only read labelled fields that reach into the next chunk. The previous
# extraction already contains the earlier fields, including structured rules.
LABELS = {
    "Kursens syfte och lärandemål": "syfte",
    "Kursens syfte": "syfte",
    "Kursens slutmål": "slutmal",
    "Mål": "slutmal",
    "Kursens delmål": "delmal",
    "Deltagaren skall efter genomförd utbildning ha": "slutmal",
    "Kunskap och förståelse": "delmal",
    "Färdighet och förmåga": "delmal",
    "Kursens innehåll och undervisningsformer": "innehall",
    "Kursinnehåll och undervisningsformer": "innehall",
    "Urval": "urval_raw",
    "Förkunskapskrav": None,
    "Kursansvarig skola/centra/förband": "kursansvarig",
    "Kursansvarig skola": None,
    "Genomförande skola/centra/förband": "genomforande_skola",
    "Genomförande skola": "genomforande_skola",
    "Certifikat och behörighet": None,
    "Examination": "examination",
    "Kunskapskontroll och examinationsbestämmelser": "examination",
    "Kurslitteratur och övriga läromedel": "kurslitteratur",
    "Övrigt": "ovrigt",
    "Noter": "ovrigt",
}
FIELDS = {label.casefold(): key for label, key in LABELS.items()}
HEADING = re.compile(
    r"^(" + "|".join(map(re.escape, LABELS)) + r")\b(?: \(obligatoriska\))?[:.]?[ \t]*",
    re.I | re.M,
)


def sections(text, cut):
    labels = list(HEADING.finditer(text))
    for label, end in zip(labels, [m.start() for m in labels[1:]] + [len(text)]):
        key = FIELDS[label[1].casefold()]
        if not key or end <= cut:
            continue
        value = re.sub(r"(?m)^\d{1,4}$", "", text[label.end():end]).strip()
        if value:
            yield key, value, label.start() < cut


def join_fragment(row, following, tail):
    """Require both an explicit orphan warning and matching source text."""
    if following.get("canonical_kurskod") or following.get("raw_kurskoder"):
        return False
    if not re.search("börjar mitt i kursplanen", following.get("review_note") or "", re.I):
        return False
    evidence = following.get("urval_raw") or following.get("innehall") or ""
    if len(evidence) < 20 or evidence[:20].casefold() not in " ".join(tail.split()).casefold():
        return False
    for key in CONTENT:
        if missing(row.get(key)) and not missing(following.get(key)):
            row[key] = following[key]
    return True


def restore_fields(row, text, cut):
    changed = []
    for key, value, crosses in sections(text, cut):
        old = row.get(key)
        if old and not crosses and key not in ("ovrigt", "delmal"):
            continue
        if key == "delmal":
            parts = re.split(r"[•]|\n+(?=[A-ZÅÄÖ])", value)
            values = [" ".join(p.split()) for p in parts if p.strip()]
            row[key] = list(dict.fromkeys((old or []) + values))
        elif key == "kurslitteratur":
            row[key] = [" ".join(s.split()) for s in re.split(r"\n+(?=[A-ZÅÄÖ])", value) if s.strip()]
        else:
            clean = " ".join(value.split())
            if old and key == "ovrigt":
                if clean in old:
                    continue
                if not clean.startswith(old.rstrip(".")):
                    clean = old + "\n" + clean
            row[key] = clean
        if row[key] != old:
            changed.append(key)
    return changed


def repair_legacy(document, text):
    """Use the original offsets to restrict repairs to unambiguously split courses."""
    cuts = list(accumulate(len(part) for part in line_chunks(text, 18000)))[:-1]
    starts = list(syllabus_starts(text))
    courses = document["courses"]
    for (_, header), end in zip(starts, [s for s, _ in starts[1:]] + [len(text)]):
        cut = next((p for p in cuts if header < p < end), None)
        if cut is None:
            continue
        code = re.match(r"Kurskod:\s*(?:Kursbenämning:\s*)?([^\n]+)", text[header:cut], re.I)
        if not code:
            continue
        matches = [i for i, c in enumerate(courses)
                   if normalize_code(c["canonical_kurskod"]) == normalize_code(code[1])]
        if len(matches) != 1:
            continue
        index = matches[0]
        row = courses[index]
        joined = index+1 < len(courses) and join_fragment(row, courses[index+1], text[cut:end])
        if joined:
            courses.pop(index+1)
        fields = [] if joined else restore_fields(row, text[header:end], cut-header)
        if joined or fields:
            notes = [line for line in (row.get("review_note") or "").splitlines()
                     if not re.search(r"(?:utdraget|källtexten) (?:slutar|avbryts)", line, re.I)]
            key = "innehall" if joined else fields[0]
            notes.append(f"{key}: Kontrollera uppgifter som återställts från nästa textdel.")
            row.update(review_note="\n".join(notes), needs_human_review=True)
