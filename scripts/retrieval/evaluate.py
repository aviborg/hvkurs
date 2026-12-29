"""Offline walk-forward evaluation using saved extraction inputs, never the active draft."""
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from scripts.catalog.models import Course, Session
from scripts.catalog.dates import schedule_advice
from scripts.catalog.session_matching import related
from scripts.catalog.common import file_hash, fingerprint
from scripts.importer.incremental import Plan, forms_from_pdf
from scripts.retrieval.candidates import shortlist
from scripts.catalog.store import connection, latest


def evaluate(folder, work):
    start = monotonic()
    history = []
    counts = Counter(courses_extra_candidates_on_new=0, sessions_extra_candidates_on_new=0)
    with connection(folder / "catalog.sqlite3", readonly=True) as db:
        def load(key):
            row = db.execute("SELECT payload FROM workspace WHERE key=?", (f"history/{key}.json",)).fetchone()
            value = json.loads(row[0])
            if fingerprint(value) != key:
                raise ValueError("Invalid snapshot")
            return value

        for step in latest(db).get("history", []):
            base = load(step["baseline"])
            name = step["name"]
            path = folder / "pdf" / step["sha256"] / name
            forms = forms_from_pdf(path) if path.exists() and file_hash(path) == step["sha256"] else {}
            plan = Plan(work, base, history)
            text = "\n\n".join(forms.values())
            _, meta = plan.plan(text, forms)
            counts.update(documents=1, forms=len(meta["units"]), characters=len(text),
                          unchanged=len(meta["reuse"]), partial=len(meta["delta"]),
                          potential_saved_chars=meta["saved_chars"])
            package = load(step["version"])
            counts.update(proposals=len(package["items"]), observations=len(package.get("observations", [])))
            # Retain saved proposals as inputs, but withhold decisions and match lists.
            items = [dict(kind=i["kind"], candidate=i["candidate"], flags={}, matches=[])
                     for i in package["items"]]
            directory = {r["canonical_kurskod"]:Course.model_validate(r) for r in base["courses"]}
            sessions = [Session.model_validate(row) for row in base["sessions"]]
            for item in items:
                if item["kind"] == "sessions":
                    candidate = Session.model_validate(item["candidate"])
                    item["matches"] = [s.session_id for s in sessions if related(s, candidate)]
                    calendar = schedule_advice(candidate, directory, sessions)
                    if calendar:
                        item["matches"].extend(calendar.get("candidates", []))
            shortlist(items, base)
            plan.knowledge.attach(items, base)
            print(name, len(items), plan.knowledge.status)
            for item, original in zip(items, package["items"]):
                decision = original["decision"]
                key = decision.get("target")
                kind = item["kind"]
                if key and decision["action"] in ("accept","keep"):
                    counts[kind+"_links"] += 1
                    counts[kind+"_saved_hits"] += key in original["matches"]
                    counts[kind+"_retrieved_hits"] += key in item["matches"]
                    counts[kind+"_first_choice"] += key in item["matches"][:1]
                elif decision["action"] == "accept" and not original["matches"] and item["matches"]:
                    counts[kind+"_extra_candidates_on_new"] += 1
                if kind == "courses" and item["candidate"]["canonical_kurskod"] in meta["reuse"]:
                    prev = plan.catalog[item["candidate"]["canonical_kurskod"]]
                    counts["different_approved_values"] += (decision["action"] == "accept" and any(
                        prev.get(k) != v for k,v in decision["row"].items() if k != "kallor"))
            if "units" not in package:
                package["units"] = [dict(u,reconstructed=True) for u in meta["units"]]
            history.append((name,package))
    return dict(counts, seconds=round(monotonic()-start,2))


def main():
    with TemporaryDirectory() as temp:
        print(json.dumps(evaluate(Path(".review/v2"), Path(temp)), indent=2))


if __name__ == "__main__":
    main()
