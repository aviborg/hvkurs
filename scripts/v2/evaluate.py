"""Offline comparisons. Read frozen inputs only, never instantiate a live review."""
import json
from collections import Counter, defaultdict
from time import perf_counter

from ..catalog import fingerprint
from ..import_queue import file_hash
from ..review import build_proposals
from ..review_extract import page_text


def read(path):
    return json.loads(path.read_bytes())


def inventory(root):
    folder = root / ".review"
    snapshot = read(folder / "catalog.json")
    result = {"documents": len(snapshot.get("history", [])), "active_draft": (folder / "active.json").exists(),
              "revision": fingerprint(snapshot)}
    for kind in ("courses", "sessions"):
        path = root / "data" / f"{kind}.json"
        rows = snapshot[kind]
        field = "session_id" if kind == "sessions" else "canonical_kurskod"
        published = read(path) if path.exists() else []
        left, right = ({r[field]: r for r in records} for records in (rows, published))
        result[kind] = {"reviewed": len(rows), "exported": len(published),
                        "only_reviewed": sorted(left.keys() - right.keys()),
                        "only_exported": sorted(right.keys() - left.keys()),
                        "changed": sorted(k for k in left.keys() & right.keys() if left[k] != right[k])}
    return result


def historical(root, step, key):
    value = read(root / ".review/history" / (step[key] + ".json"))
    if fingerprint(value) != step[key]:
        raise ValueError(f"History snapshot differs from its ID: {step[key]}")
    return value


def signature(entry):
    r = entry["candidate"]
    return (entry["kind"], r.get("session_id") or r["canonical_kurskod"] or r["kursbenamning"])


def score(items, previous):
    """Match only unique identities. An old decision measures agreement, never accuracy."""
    index = defaultdict(list)
    for entry in items:
        index[signature(entry)].append(entry)
    counts = Counter(signature(i) for i in previous)
    totals = Counter(proposals=len(items), flagged=sum(bool(i["flags"]) for i in items),
                     historical=len(previous))
    for old in previous:
        decision = old.get("decision", {})
        action = decision.get("action", "undecided")
        totals[action] += 1
        key = signature(old)
        if counts[key] != 1 or len(index[key]) != 1:
            totals["unpaired"] += 1
            continue
        entry, = index[key]
        totals["paired"] += 1
        if decision.get("target"):
            totals["historical_targets"] += 1
            totals["target_retrieved"] += int(decision["target"] in entry["matches"])
        if action == "accept":
            ignore = {"review_note", "needs_human_review", "import_keys", "kallor", "session_id"}
            edits = [k for k, v in decision["row"].items()
                     if k not in ignore and old["candidate"].get(k) != v]
            totals["historical_field_edits"] += len(edits)
            totals["edits_reproduced"] += sum(entry["candidate"].get(k) == decision["row"][k] for k in edits)
    return dict(totals)


def replay(root, candidate=None):
    """Rebuild from cached extraction and each pre-document snapshot, without invoking AI."""
    history = read(root / ".review/catalog.json").get("history", [])
    results, totals = [], Counter()
    for pos, step in enumerate(history):
        digest, name = step["sha256"], step["name"]
        before = historical(root, step, "baseline")
        if before["reviewed"] != [h["sha256"] for h in history[:pos]]:
            raise ValueError(f"Unexpected document order before {name}")
        extraction = root / ".cache/extractions" / f"{digest}.json"
        pdf = root / ".review/pdf" / digest / name
        report = {"document": name, "holdout": pos == len(history)-1}
        results.append(report)
        if not extraction.exists():
            report["skipped"] = "missing extraction"
            continue
        if pdf.exists() and file_hash(pdf) != digest:
            raise ValueError(f"PDF hash mismatch for {name}")
        pages = page_text(pdf) if pdf.exists() else []
        raw = read(extraction)
        report.update(pages=len(pages), raw_records=len(raw["courses"])+len(raw["sessions"]))
        start = perf_counter()
        proposals = (candidate or build_proposals)(raw, before, name, pages)
        report["elapsed_ms"] = round((perf_counter()-start)*1000)
        # Load the historical answer only after generating the proposals.
        observed = historical(root, step, "version")
        metrics = score(proposals, observed["items"])
        totals.update(metrics)
        report.update(metrics)
    return {"mode": "offline cached observations", "ai_calls": 0, "tokens": 0,
            "documents": results, "agreement_only": dict(totals)}
