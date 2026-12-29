"""Separate course codes qualified by the intended participants in one schedule cell."""
import re
from copy import deepcopy

from scripts.catalog.common import fingerprint, normalize_code


def audience_name(label):
    text = " ".join(label.split())
    key = re.sub(r"[\s.]", "", text.casefold())
    if key in {"sjv", "sjukvårdare"}:
        return "Sjukvårdare"
    if key in {"legssk/läkare", "legsjuksköterska/läkare", "legitimeradsjuksköterska/läkare"}:
        return "Legitimerad sjuksköterska/läkare"
    # Other roles need explicit evidence. Parentheses can also indicate levels or parts.
    if re.fullmatch(r"för\s+[^()]+", text, re.I):
        return text[4:5].upper() + text[5:]
    if re.fullmatch(r"[\w -]*(?:chef|läkare|förare|soldat|instruktör|sjuksköterska|personal)", text, re.I):
        return text[:1].upper() + text[1:]
    return None


LABELLED_CODE = re.compile(
    r"[\s,;|/]*(?P<code>[A-ZÅÄÖ][A-ZÅÄÖ0-9-]{1,14}(?:\s+[A-ZÅÄÖ0-9]{3,12})?)"
    r"\s*\((?P<label>[^()]+)\)", re.I)


def audience_codes(raw):
    """Only split a fully accounted-for cell with distinct codes and distinct audiences."""
    text = (raw or "").replace(r"\n", "\n").replace(r"\r", "\r").strip()
    if text.count("(") < 2:
        return {}
    result = {}
    pos = 0
    while pos < len(text):
        match = LABELLED_CODE.match(text, pos)
        if not match:
            return {}
        code = normalize_code(" ".join(match["code"].split()))
        label = audience_name(match["label"])
        if not label or code in result or label in result.values() or not any(c.isdigit() for c in code):
            return {}
        result[code] = label
        pos = match.end()
    return result if len(result) > 1 else {}


def expand_audiences(items):
    """Project fresh and cached undecided proposals identically, retaining the complete PDF cell."""
    expanded = []
    created = set()
    for item in items:
        if item["kind"] != "sessions" or item.get("decision") or item.get("audience"):
            expanded.append(item)
            continue
        row = item["candidate"]
        options = audience_codes(row.get("raw_kurskod"))
        if not options:
            expanded.append(item)
            continue
        # A previous extraction can already have emitted one row per audience.
        selected = audience_name(row.get("malgrupp") or "")
        for code, label in options.items():
            if selected in options.values() and label != selected:
                continue
            entry = deepcopy(item)
            for key in ("advice", "alias_pairs"):
                entry.pop(key, None)
            session = entry["candidate"]
            original = entry.get("source_link", session)
            note = "\n".join(line for line in (original.get("review_note") or "").splitlines()
                             if not re.match(r"canonical_kurskod(?:er)?:\s*(?:två|flera) kurskoder\b", line, re.I))
            entry["source_link"] = dict(canonical_kurskod=code, canonical_kurskoder=[code],
                                        kursbenamning=original["kursbenamning"],
                                        review_note=note or None, needs_human_review=bool(note))
            session.update(entry["source_link"], malgrupp=label)
            session.pop("olosta_kurskoder", None)
            key = fingerprint([row["session_id"], code, label])
            session.update(session_id=f"SES-{session['ar']}-{key[:16]}", import_keys=[key])
            entry["id"] = fingerprint(["sessions", session])
            entry["source_flags"] = dict(item.get("source_flags", {}))
            entry["audience"] = dict(code=code, group=row["session_id"],
                                     alternatives={k:v for k,v in options.items() if k != code})
            expanded.append(entry)
            created.add(entry["id"])
    items[:] = expanded
    return created
