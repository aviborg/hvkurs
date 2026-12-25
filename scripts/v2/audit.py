"""Advisory findings only. A past approval or rejection is not a truth label."""
import re
from collections import defaultdict, Counter

from ..catalog import normalize_code, fingerprint
from ..models import Course, Session
from ..document_review import session_checks
from ..session_parts import part_bounds
from ..session_links import name_key
from ..review_notes import has_syllabus_evidence
from .dates import infer_dates, schedule_advice
from .evaluate import historical


def findings(rows, root=None, version=None):
    results = []
    courses = {r["canonical_kurskod"]: Course.model_validate(r) for r in rows["courses"]}
    aliases, seen, owners = defaultdict(set), defaultdict(list), defaultdict(set)
    def add(level, kind, key, reason, row, field, proposed=None, **extra):
        evidence = row.get("kallor", [])
        record = dict(priority=level, kind=kind, key=key, field=field,
                      title=row.get("kursbenamning"), reason=reason, sources=evidence,
                      value=row.get(field), proposal=proposed, **extra)
        results.append(dict(id=fingerprint(record), **record))

    for row in rows["courses"]:
        key = row["canonical_kurskod"]
        if not row["har_kursplan"]:
            if has_syllabus_evidence(courses[key]):
                add(1, "description", key, "Mål eller innehåll tillsammans med omfattning eller förkunskapskrav "
                    "tyder på en kursplan. Kontrollera mot källan.", row, "har_kursplan", True)
            elif any(row.get(k) for k in ("syfte", "innehall", "slutmal")):
                add(2, "description", key, "Kontrollera om beskrivningen är en kursplan.", row, "har_kursplan")
        for code in [key, *row["alternativa_kurskoder"]]:
            aliases[normalize_code(code)].add(key)
        for code in row["raw_kurskoder"]:
            if "|" not in key:
                owners[normalize_code(code)].add(key)
        prereqs = row["forkunskapskrav_strukturerad"]
        references = [r for g in prereqs["kurser"] for r in g["alternativ"]]
        for field, refs in (("forkunskapskrav_strukturerad", references),
                            ("ger_behorighet_till", row["ger_behorighet_till"])):
            for ref in refs:
                target = ref.get("kurskod") or ref.get("canonical_kurskod")
                if target == key or target not in courses:
                    add(2 if target else 3, "reference", key, "Kontrollera kursreferensen.", row, field, reference=ref)
        if row.get("needs_human_review"):
            add(2, "marked", key, "Tidigare markerad kurs.", row, "review_note")
    for code, keys in owners.items():
        if code and len(keys | aliases[code]) > 1:
            add(1, "code", code, "Flera kurser använder samma källkod.", {}, "raw_kurskoder",
                candidates=sorted(keys | aliases[code]))
    sessions = [Session.model_validate(row) for row in rows["sessions"]]
    for row, record in zip(rows["sessions"], sessions):
        key = row["session_id"]
        parts = row["delar"] or [row]
        for index, part in enumerate(parts):
            changes, problem = infer_dates(part, row["ar"])
            if changes:
                add(2, "week", key, "Datum kan uppskattas från kursveckan.", row, "vecka", changes,
                    part=index+1, printed=part.get("vecka"))
            elif problem and not (part.get("startdatum") and part.get("slutdatum")):
                add(2, "week", key, problem, row, "vecka", part=index+1)
        flags = {}
        bounds = part_bounds(record.delar)
        session_checks(record.model_copy(update=bounds), courses, flags)
        advice = schedule_advice(record, courses, sessions)
        if advice and "dates" in advice:
            add(1, "dates", key, advice["reason"], row, advice["field"], advice["dates"],
                dates=[record.startdatum,record.slutdatum], deadline=record.sista_ansokningsdag,
                printed=record.vecka, derived=advice["derived"], candidates=advice.get("candidates"),
                related_sources=advice.get("sources"), estimated=advice.get("estimated"))
            flags.pop(advice["field"],None)
            if advice["field"] == "startdatum":
                flags.pop("sista_ansokningsdag",None)
        elif advice:
            add(3, "printed_week", key, "Behåll datumen och beräkna kursveckan från dem.",
                row, "vecka", advice["derived"], dates=[record.startdatum,record.slutdatum])
            flags = {key:value for key,value in flags.items() if "kursvecka" not in value}
        for field, value in bounds.items():
            if row.get(field) != value:
                add(1, "bounds", key, "Datumet avviker från kursdelarna.", row, field, value)
        for field, warning in flags.items():
            start_only = (field == "slutdatum" and "kursvecka" in warning and "startdatum" not in flags
                          and not re.search("[-–—]", row.get("vecka") or ""))
            add(2 if start_only or field == "delar" or "dagar" in warning else 1,
                "dates", key, warning, row, field,
                int(row["startdatum"][:4]) if field=="ar" and row.get("startdatum") else None,
                dates=[row.get("startdatum"),row.get("slutdatum")],
                printed=row.get("vecka"))
        if row.get("olosta_kurskoder") or not row["canonical_kurskoder"]:
            add(2, "unresolved", key, "Kontrollera kurskopplingen.", row, "raw_kurskod")
        if row.get("needs_human_review"):
            add(2, "marked", key, "Tidigare markerat tillfälle.", row, "review_note")
        if row.get("startdatum"):
            identity = (tuple(sorted(row["canonical_kurskoder"])) or name_key(row["kursbenamning"]),
                        row["region"].casefold(), row.get("ort"), row.get("malgrupp"),
                        row["startdatum"], row.get("slutdatum"))
            seen[identity].append(row)
    for group in seen.values():
        if len(group) > 1:
            add(1, "duplicate", group[0]["session_id"], "Möjlig dubblett samma dag.", group[0],
                "startdatum", candidates=[r["session_id"] for r in group])
    if root or version:
        sources = defaultdict(list)
        for step in rows.get("history", []):
            package = version(step["version"]) if version else historical(root, step, "version")
            for item in package["items"]:
                decision = item.get("decision", {})
                if decision.get("action") == "accept":
                    r = decision["row"]
                    key = decision.get("target") or r.get("session_id") or r["canonical_kurskod"]
                    source = dict(document=step["name"], page=item.get("page"), excerpt=item.get("excerpt"))
                    if item["kind"] == "sessions":
                        source["extracted"] = {k:v for k,v in item["candidate"].items() if v and k in
                                              {"startdatum","slutdatum","vecka","sista_ansokningsdag"}}
                    sources[key].append(source)
                if decision.get("action") == "reject":
                    add(3, "rejected", item["id"], "Kontrollera tidigare avvisat förslag.", item["candidate"],
                        "kursbenamning", page=item.get("page"), document=step["name"], excerpt=item.get("excerpt"))
        for issue in results:
            issue["evidence"] = [s for key in dict.fromkeys([issue["key"], *(issue.get("candidates") or [])])
                                 for s in sources.get(key, [])]
    return sorted(results, key=lambda x:(x["priority"], x["kind"], x["key"]))


def summary(issues):
    return {"by_type": dict(Counter(i["kind"] for i in issues)),
            "by_priority": dict(Counter(i["priority"] for i in issues))}
