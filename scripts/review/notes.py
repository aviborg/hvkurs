"""Separate extraction warnings from decisions made by an older importer."""
import re

from scripts.catalog.common import normalize_code
from scripts.catalog.references import PROGRESSION, REQUIRED, compact

OLD_MATCH = re.compile(
    r"master[\s_-]*directory|enligt regeln för|tilldelats enligt|"
    r"koden har matchats utifrån|normaliserats enligt|referensen använder den första", re.I
)
FOREIGN = re.compile(
    r"\b(het|deze|staan|bij|gezamenlijke|sessie|zijn|dezelfde|volgens|niet|wordt|daarnaast|"
    r"the|this|unknown|missing|unclear|should|matching|could|review required)\b", re.I
)
CHECK = "Kontrollera uppgiften mot PDF-filen."


def refresh_course_notes(items):
    """Recheck extraction-time warnings against resolved links, including old drafts."""
    courses = [i for i in items if i["kind"] == "courses"]
    names = {}
    for item in courses:
        decision = item.get("decision") or {}
        if decision.get("action") in {"reject", "keep"}:
            continue
        row = decision.get("row") or item["candidate"]
        names.setdefault(compact(row["kursbenamning"]), set()).add(row["canonical_kurskod"])
    for item in courses:
        row = item["candidate"]
        note = row.get("review_note")
        if not note or item.get("decision"):
            continue
        refs = {ref.get("kurskod") for group in row[REQUIRED]["kurser"] for ref in group["alternativ"]}
        remaining = []
        for line in note.splitlines():
            missing = re.fullmatch(r"(?:kurs)?kod för (.+?) saknas i utdraget[.;]?(.*)", line, re.I)
            if missing and names.get(compact(missing[1]), set()) & refs:
                line = missing[2].strip()
            raw = row.get("raw_kurskoder", [])
            if (len(raw) == 1 and normalize_code(raw[0]) == row["canonical_kurskod"]
                    and len(row["canonical_kurskod"]) == 12 and row["canonical_kurskod"].isalnum()
                    and re.fullmatch(r"Kurskoden innehåller ett (?:betydelsefullt )?mellanslag i källtexten och har bevarats exakt\.?", line, re.I)):
                continue
            if line:
                remaining.append(line)
        if remaining == note.splitlines():
            continue
        for key, reason in list(item["flags"].items()):
            if reason in note:
                del item["flags"][key]
        row.update(review_note="\n".join(remaining) or None, needs_human_review=bool(remaining))
        item["flags"].update(note_flags(row, set()))


def has_syllabus_evidence(course):
    requirements = course.forkunskapskrav_strukturerad
    goals = course.innehall or course.syfte or course.slutmal or course.delmal
    detail = (course.omfattning.dagar or course.omfattning.timmar or requirements.raw_text
              or requirements.kurser or requirements.ovriga_krav)
    return bool(goals and detail)


def clean_syllabus(course):
    """Keep extraction commentary visible to the reviewer only."""
    for field in ("syfte", "innehall", "slutmal", "examination", "urval_raw", "ovrigt"):
        text = getattr(course, field)
        if not text:
            continue
        sentences = re.split(r"(?<=[.!?])(?=\s+)", text)
        commentary = [s for s in sentences if re.match(
            r"\s*(?:texten|källan|utdraget|dokumentet|pdf-filen)\s+"
            r"(?:innehåller även en upprepad|anger inte|saknar uppgift|är avklippt|verkar|är otydlig)", s, re.I)]
        if commentary:
            setattr(course, field, "".join(s for s in sentences if s not in commentary).strip() or None)
            course.review_note = "\n".join(filter(None, [course.review_note,
                *(field + ": " + s.strip() for s in commentary)]))
            course.needs_human_review = True
    if has_syllabus_evidence(course):
        course.har_kursplan = True


def clean_note(record):
    """Clean machine-generated prose only. Keep independent date and content warnings."""
    if not record.review_note:
        return
    parts = []
    for part in re.split(r"(?<=[.!?])\s+|\n+", record.review_note.strip()):
        if not part:
            continue
        if OLD_MATCH.search(part):
            if re.search(r"motsäg|avvik|konflikt|olika kurser", part, re.I):
                parts.append("canonical_kurskod: Kontrollera att koden och kursnamnet stämmer överens.")
            continue
        if FOREIGN.search(part):
            if OLD_MATCH.search(record.review_note) and not re.search(r"\d{4,}|datum", part):
                continue
            part = CHECK
        if parts and part.casefold().startswith("korrigerat till "):
            parts[-1] += " " + part
            continue
        if part not in parts:
            parts.append(part)
    record.review_note = "\n".join(parts) or None
    record.needs_human_review = bool(parts)


def note_flags(row, unresolved, ignore=()):
    note = row["review_note"] or ""
    if not note:
        return {"review_note": "Källan behöver granskas."} if row["needs_human_review"] else {}
    flags = {}
    for part in note.splitlines():
        field, sep, _ = part.partition(":")
        text = part.casefold()
        if sep and field.strip() in row:
            key = field.strip()
            if "session_id" in row and key == "canonical_kurskod":
                key = "canonical_kurskoder"
        elif "session_id" in row:
            key = "review_note"
            for word, name in (("ansök", "sista_ansokningsdag"), ("slutdatum", "slutdatum"),
                               ("datum", "startdatum"),
                               ("vecka", "vecka"), ("kod", "canonical_kurskoder")):
                if word in text:
                    key = name
                    break
        elif any(t in text for t in ("fortsättningskurs", "behörighet", "progression")):
            key = PROGRESSION
        elif any(t in text for t in ("förkunskap", "utbildningsbakgrund", "kod för ")):
            key = REQUIRED
        elif "kursgrupp" in text:
            key = "kursgrupp"
        elif re.search(r"kurskod(en)? (saknas|framgår inte|anges inte|innehåller|är fel)", text):
            key = "canonical_kurskod"
        else:
            key = "review_note"
        if key in ignore:
            continue
        if key == REQUIRED and key not in unresolved and row[key]["kurser"] and re.fullmatch(
            r"(förkunskapskurs[^.;]+utan kurskod i underlaget|förkunskapskurserna anges utan koder i utdraget"
            r"|kurskoder för de angivna förkunskapskurserna saknas i utdraget"
            r"|(?:kurs)?kod för [^.;]+ saknas i utdraget)\.?", text
        ):
            continue
        flags[key] = "\n".join(filter(None, (flags.get(key), part)))
    if not flags:
        row.update(review_note=None, needs_human_review=False)
    elif ignore:
        row["review_note"] = "\n".join(flags.values())
    return flags
