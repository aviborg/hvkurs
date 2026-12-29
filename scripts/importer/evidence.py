"""Independent observations and coverage checks before reconciliation."""
import re
from collections import Counter
from copy import deepcopy

from scripts.catalog.common import fingerprint, normalize_code
from scripts.importer.extract import EvidenceIndex, syllabus_headers
from scripts.catalog.session_links import name_key
from scripts.catalog.dates import infer_dates


def facts(document, pages, digest, extractor):
    index = EvidenceIndex(pages)
    observations = []
    prepared = deepcopy(document)
    flags = []
    for kind in ("courses", "sessions"):
        for n, raw in enumerate(document[kind]):
            obs = dict(id=fingerprint([digest, extractor, kind, n, raw]), kind=kind, raw=raw,
                       extractor=extractor, **index.find(raw))
            row = prepared[kind][n]
            if kind == "sessions":
                for pos, part in enumerate(row.get("delar") or [row]):
                    updates, problem = infer_dates(part, row["ar"])
                    if updates:
                        part.update(updates)
                        obs.setdefault("inferred", {})[str(pos)] = updates
                    if problem:
                        obs.setdefault("warnings", []).append(problem)
            if not obs.get("page"):
                flags.append(dict(kind="unlocated", name=row["kursbenamning"]))
            observations.append(obs)
    found = {normalize_code(c["canonical_kurskod"]) for c in document["courses"]}
    for page, code, name in syllabus_headers(pages):
        if normalize_code(code) not in found:
            flags.append(dict(kind="missing_syllabus", name=name, page=page+1))
    # Count explicit timetable lines independently of how the model groups them.
    detected = Counter()
    for page in pages:
        for code in re.findall(r"(?<!\w)([A-ZÅÄÖ]{3}[A-ZÅÄÖ0-9]{8,9})\b(?=[^|]{0,80}?\b20\d\d-\d\d-\d\d)", page):
            if any(c.isdigit() for c in code):
                detected[code] += 1
    extracted = Counter(normalize_code(r.get("raw_kurskod") or "") for r in document["sessions"])
    for code, count in (detected - extracted).items():
        flags.append(dict(kind="check_schedule_count", name=code, count=count))
    return prepared, observations, flags


def attach(items, observations):
    """Keep more than one observation for grouped or audience-specific proposals."""
    linked = Counter()
    titles = {o["id"]:name_key(o["raw"]["kursbenamning"]) for o in observations}
    for item in items:
        row = item["candidate"]
        sessions = item["kind"] == "sessions"
        title = name_key(row["kursbenamning"])
        raw_code = row.get("raw_kurskod") if sessions else row.get("canonical_kurskod")
        periods = item.get("part_match", {}).get("latest", {}).get("delar") or row.get("delar") or [row]
        possible = []
        for obs in observations:
            if item["kind"] != obs["kind"]:
                continue
            raw = obs["raw"]
            source_code = raw.get("raw_kurskod") if sessions else raw.get("canonical_kurskod")
            same_code = raw_code and normalize_code(raw_code) == normalize_code(source_code or "")
            same_name = titles[obs["id"]] == title
            if not (same_code or same_name):
                continue
            if sessions and (raw["ar"] != row["ar"] or raw["region"].casefold() != row["region"].casefold()):
                continue
            for n, part in enumerate(raw.get("delar") or [raw]):
                inferred = obs.get("inferred", {}).get(str(n), {})
                date = part.get("startdatum") or inferred.get("startdatum")
                for j, period in enumerate(periods):
                    if date and period.get("startdatum") != date:
                        continue
                    if not date and part.get("vecka") and part["vecka"] != period.get("vecka"):
                        continue
                    if sessions and not date and raw.get("ort") and row.get("ort") != raw["ort"]:
                        continue
                    possible.append((obs, j, inferred))
                    break
        item["observations"] = list(dict.fromkeys(o["id"] for o, _, _ in possible))
        linked.update(item["observations"])
        for obs, pos, inferred in possible:
            if inferred:
                item.setdefault("inferred", {})[str(pos)] = inferred
                field = "delar" if row.get("delar") else next(iter(inferred))
                note = "Beräknat från kursvecka. Kontrollera datumen."
                item["flags"][field] = item["source_flags"][field] = note
            if obs.get("warnings") and not row.get("startdatum"):
                item["flags"]["vecka"] = item["source_flags"]["vecka"] = obs["warnings"][0]
    return [dict(kind="unpaired", name=o["raw"]["kursbenamning"], page=o.get("page"))
            for o in observations if not linked[o["id"]]]
