"""Shortlist reviewed records locally before asking for a comparison."""
from .models import Course
from .references import Directory
from .review_extract import advise
from .review_sessions import review_directory
from .review_rules import settled_fields
from .syllabus import CONTENT, missing


def classify_courses(items, base):
    existing = {c["canonical_kurskod"]: c for c in base["courses"]}
    for item in items:
        if item["kind"] != "courses":
            continue
        row, matches = item["candidate"], item["matches"]
        advice = item.get("advice", {})
        target = advice.get("target") or (matches[0] if len(matches) == 1 else None)
        old = existing.get(target)
        if advice.get("conflicting_fields") or conflicting_facts(row, old):
            category = "conflict"
        elif item.get("repeated_in_document"):
            category = "duplicate"
        elif not matches and not old:
            category = "new"
        elif not old or (row["canonical_kurskod"] != target and not advice.get("match")
                         and row["canonical_kurskod"] not in old["alternativa_kurskoder"]):
            category = "duplicate"
        else:
            settled = settled_fields(row, old, item.get("chapter"))
            fields = (CONTENT - {"katalogdatum"}) | {"kursbenamning", "aktiv", "har_kursplan"}
            category = "update" if any(k not in settled and not missing(row.get(k)) for k in fields) else "unchanged"
        item["category"] = category


def conflicting_facts(row, old):
    """Keep concrete contradictions visible even if the AI is unavailable."""
    if not old:
        return set()
    fields = ("startdatum", "slutdatum", "sista_ansokningsdag", "ort", "installd", "ansvarig_enhet") \
        if "session_id" in row else ("faststallande_datum", "kursansvarig", "genomforande_skola")
    settled = settled_fields(row, old)
    conflicts = {key for key in fields if not missing(row.get(key)) and not missing(old.get(key))
                 and key not in settled}
    if any(row.get("omfattning", {}).get(k) is not None and old.get("omfattning", {}).get(k) is not None
           and row["omfattning"][k] != old["omfattning"][k] for k in ("dagar", "timmar")):
        conflicts.add("omfattning")
    return conflicts


class Comparisons:
    def __init__(self, base, items):
        self.catalog = {
            "courses": {row["canonical_kurskod"]: row for row in base["courses"]},
            "sessions": {row["session_id"]: row for row in base["sessions"]},
        }
        self.courses = review_directory(items, base)
        self.directory = Directory([Course.model_validate(c) for c in base["courses"]], base.get("learning", {}))

    def candidates(self, entry, target):
        catalog = self.catalog[entry["kind"]]
        keys = [target, *entry["matches"][:4]]
        return {key: catalog[key] for key in keys if key in catalog}

    def needed(self, entry):
        if entry.get("part_match"):
            return False  # Compare the complete group locally, never one constituent at a time.
        row = entry["candidate"]
        matches = entry["matches"]
        if len(matches) > 1:
            return True
        if entry["kind"] == "sessions":
            if self.catalog["courses"] and "canonical_kurskoder" in entry["flags"]:
                return True
            if not matches:
                return False
            ignored = {"session_id", "import_keys", "kallor", "review_note", "needs_human_review"}
            fields = set(row) - ignored
        else:
            if self.directory.relevant(row):
                return True
            if not matches:
                return False
            fields = (CONTENT - {"katalogdatum"}) | {"canonical_kurskod", "kursbenamning", "aktiv", "har_kursplan"}
        old = self.catalog[entry["kind"]][matches[0]]
        settled = settled_fields(row, old, entry.get("chapter"))
        return any(key not in settled and not missing(row.get(key)) for key in fields)

    def compare(self, root, entry, target, automatic=False):
        row = entry["candidate"]
        options = self.candidates(entry, target)
        answer = advise(root, entry, options, self.directory.relevant(row), self.courses, target)
        if automatic:
            # A suggestion may select a comparison, never approve a merge.
            exact = row["canonical_kurskod"] if entry["kind"] == "courses" else row["session_id"]
            answer["target"] = answer["match"] or (exact if exact in options else "")
            if answer["target"] != target:
                answer["merges"] = {}
            if options and not answer["match"]:
                answer["uncertain_fields"] = sorted(set(answer["uncertain_fields"]) | {"kursbenamning"})
        old = options.get(answer["target"])
        settled = settled_fields(row, old or {}, entry.get("chapter"))
        answer["uncertain_fields"] = [key for key in answer["uncertain_fields"] if key not in settled]
        conflicts = conflicting_facts(row, old) | set(answer["conflicting_fields"])
        answer["conflicting_fields"] = sorted(conflicts - settled)
        answer["merges"] = {k:v for k,v in answer["merges"].items() if k not in settled}
        answer["automatic"] = automatic
        entry["advice"] = answer


def compare_import(root, base, items, report):
    if not base["courses"] and not base["sessions"]:
        return
    comparisons = Comparisons(base, items)
    pending = [item for item in items if comparisons.needed(item)]
    failures = 0
    for index, entry in enumerate(pending):
        report(f"AI jämför med tidigare granskningar · post {index+1} av {len(pending)}",
               completed=index, total=len(pending))
        target = entry["matches"][0] if entry["matches"] else None
        if failures < 2:
            try:
                comparisons.compare(root, entry, target, automatic=True)
                failures = 0
                continue
            except (ValueError, RuntimeError, OSError):
                # Do not keep calling an unavailable service for every record.
                failures += 1
        old = comparisons.catalog[entry["kind"]].get(target)
        entry["advice"] = dict(automatic=True, unavailable=True, match=None,
                               reason="AI-jämförelsen kunde inte slutföras. Jämför manuellt eller välj AI-bedömning.",
                               conflicting_fields=sorted(conflicting_facts(entry["candidate"], old)),
                               uncertain_fields=["kursbenamning"], merges={}, course_codes=[])
