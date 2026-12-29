"""Compare a fresh extraction with the last completed review of the same PDF."""
from collections import defaultdict

from scripts.catalog.common import normalize_code
from scripts.catalog.session_links import name_key


INTERNAL = {"session_id", "import_keys", "kallor", "raw_kurskoder", "needs_human_review"}


def identities(item):
    """Prefer exact proposals, then course codes or dated sessions, then course names."""
    yield 0, item["kind"], item["id"]
    decision = item.get("decision", {})
    rows = [item["candidate"]]
    if decision.get("action") == "accept":
        rows.append(decision["row"])
    for row in rows:
        title = name_key(row["kursbenamning"])
        if item["kind"] == "courses":
            code = normalize_code(row["canonical_kurskod"])
            if code:
                yield 1, "code", code
            if title:
                yield 2, "title", title
        else:
            yield 1, "session", row["session_id"]
            if title and row.get("startdatum"):
                context = tuple(name_key(row.get(k) or "") for k in ("region", "ort", "malgrupp", "del_av_kurs"))
                yield 2, "date", title, row["startdatum"], context, item.get("audience", {}).get("code")


def unique_index(items):
    index = defaultdict(set)
    for i, item in enumerate(items):
        for key in identities(item):
            index[key].add(i)
    return {key: next(iter(ids)) for key, ids in index.items() if len(ids) == 1}


def matched_pairs(new, old):
    """Require a single counterpart in both directions at each priority."""
    fresh, saved = unique_index(new), unique_index(old)
    keys = fresh.keys() & saved.keys()
    matched, used = {}, set()
    for priority in sorted({key[0] for key in keys}):
        # A reviewer may have changed a code or name. If both spellings now
        # occur on separate rows, neither can claim the old decision by that key.
        candidates, owners = defaultdict(set), defaultdict(set)
        for key in keys:
            i, j = fresh[key], saved[key]
            if key[0] == priority and i not in matched and j not in used:
                candidates[i].add(j)
                owners[j].add(i)
        for i, options in candidates.items():
            if len(options) == 1:
                j, = options
                if len(owners[j]) == 1:
                    matched[i] = j
                    used.add(j)
    return matched


def compare_review(package, previous):
    new, old = package["items"], previous["items"]
    pairs = matched_pairs(new, old)
    for i, j in pairs.items():
        item, prior = new[i], old[j]
        decision = prior["decision"]
        hint = item["previous_review"] = dict(action=decision["action"], target=decision.get("target", ""))
        if decision["action"] != "accept":
            continue
        row = item["candidate"]
        accepted = decision["row"]
        if item["kind"] == "sessions" and not hint["target"]:
            # Later reviews and direct edits may reference this session by ID.
            original = prior["candidate"]
            row["session_id"] = original["session_id"]
            row["import_keys"] = sorted(set(row["import_keys"] + original["import_keys"]))
        hint.update(alias=decision.get("alias", False), promote=decision.get("promote", False),
                    cleared=decision.get("cleared", []))
        hint["changes"] = {k:v for k,v in accepted.items() if k in row and k not in INTERNAL
                           and row[k] != v and not (k == "canonical_kurskod" and item["kind"] == "sessions")}

    package["unmatched_reviews"] = []
    used = set(pairs.values())
    for i, item in enumerate(old):
        if i not in used:
            decision = item["decision"]
            row = decision.get("row") or item["candidate"]
            package["unmatched_reviews"].append(dict(name=row["kursbenamning"], page=item.get("page"),
                action=decision["action"], date=row.get("startdatum"), code=row.get("canonical_kurskod")))
