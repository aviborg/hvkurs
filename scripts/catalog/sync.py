"""Three-way comparison against the last published catalog known to this workspace."""
from copy import deepcopy
import json

from scripts.catalog.common import data_lock, fingerprint
from scripts.catalog.baseline import KINDS, content_digest, deserialize, read_files, read_pair, serialize, source_records
from scripts.catalog.store import connection, encode, latest, load_public, registry

BASELINE = "published.json"
KEY = {"courses":"canonical_kurskod", "sessions":"session_id"}


def baseline(db):
    value = db.execute("SELECT payload FROM workspace WHERE key=?", (BASELINE,)).fetchone()
    return json.loads(value[0]) if value else None


def remember(db, state):
    db.execute("INSERT OR REPLACE INTO workspace VALUES(?,?)", (BASELINE, encode(state)))


def check_current(root, path):
    with connection(path, readonly=True) as db:
        state = baseline(db)
    if not state or state["digest"] != content_digest(read_files(root)):
        raise ValueError("Published files changed since the last sync. Open the review server to synchronize first.")
    return state


def merge(base, local, incoming, choices):
    """Lists (including variants, dates and prerequisites) are indivisible decisions."""
    conflicts = []
    result = {}
    for kind in KINDS:
        result[kind] = {}
        for key in sorted(base[kind].keys() | local[kind].keys() | incoming[kind].keys()):
            old, ours, theirs = (source[kind].get(key) for source in (base,local,incoming))

            def choose(a,b,c,path):
                if b == c or c == a:
                    return b
                if b == a and (path or c is not None):
                    return c
                if all(isinstance(v,dict) for v in (a,b,c)) and a.keys()==b.keys()==c.keys():
                    return {k:choose(a[k],b[k],c[k],path+[k]) for k in sorted(a)}
                token = fingerprint([kind,key,path])
                title = (ours or theirs or old).get("kursbenamning") or key
                conflicts.append(dict(id=token,kind=kind,key=key,title=title,field=" · ".join(path),
                                      previous=a,local=b,published=c))
                return c if choices.get(token) == "published" else b

            resolved = choose(old,ours,theirs,[])
            if resolved is not None:
                result[kind][key] = resolved
    return result,conflicts


def apply_sync(rows, event):
    """Replay the accepted delta at its original boundary when re-reviewing a PDF."""
    for kind in KINDS:
        table = {r[KEY[kind]]:r for r in rows[kind]}
        for key, before, after in event[kind]:
            row = table.get(key)
            if row == after:
                continue
            if row == before:
                if after is None:
                    del table[key]
                else:
                    table[key] = deepcopy(after)
            elif row and before and after:
                for field,value in after.items():
                    if before.get(field) == value:
                        continue
                    if row.get(field) not in (value,before.get(field)):
                        raise ValueError(f"{key} · {field} krockar med en synkroniserad ändring.")
                    row[field] = deepcopy(value)
            else:
                raise ValueError(f"{key} krockar med en synkroniserad ändring.")
        rows[kind] = list(table.values())
    rows["shared"] = event["shared"]


def update_snapshot(snapshot, local, merged, ids):
    """Update changed public fields only, retaining the local source and review trail."""
    previous, _, _ = source_records(local)
    proposed, incoming_ids, metadata = source_records(merged)
    event = dict(shared=metadata)
    for kind in KINDS:
        changes = event[kind] = []
        existing = {ids[r[KEY[kind]]][1] if kind=="courses" else r[KEY[kind]]:r
                    for r in snapshot[kind] if kind=="sessions" or r["aktiv"]}
        for identity in sorted(previous[kind].keys() | proposed[kind].keys()):
            a,b = previous[kind].get(identity), proposed[kind].get(identity)
            if a == b:
                continue
            original = existing.get(identity)
            if original and b and a:
                b = {**original, **{k:v for k,v in b.items() if a.get(k) != v}}
            old_key = original[KEY[kind]] if original else None
            if original and (not b or b[KEY[kind]] != old_key):
                changes.append([old_key, original, None])
                original = None
            if b:
                changes.append([b[KEY[kind]],original,b])
    updated = deepcopy(snapshot)
    updated.setdefault("history",[])
    apply_sync(updated,event)
    if updated["history"] or updated.get("direct_edits"):
        updated.setdefault("direct_edits",[]).append(dict(documents=len(updated["history"]),
                                                        changes=[], sync=event))
    return updated, incoming_ids


def pending(review, choices=None):
    files = read_files(review.root)
    digest = content_digest(files)
    with connection(review.path, readonly=True) as db:
        db.execute("BEGIN")
        state = baseline(db)
        if state and state["digest"] == digest:
            return None
        if state and state["digest"] and not files:
            raise ValueError("All published catalog files disappeared. Restore the catalog before continuing.")
        snapshot = latest(db)
        local = load_public(db) if db.execute("SELECT 1 FROM revision LIMIT 1").fetchone() else ([],[])
        ids = registry(db)
    incoming = serialize(read_pair(files))
    original = state["base"] if state else serialize(([],[]))
    ours = serialize(local)
    merged,conflicts = merge(original,ours,incoming,choices or {})
    info = dict(token=fingerprint([digest,snapshot,state]), conflicts=conflicts)
    return info,snapshot,local,ids,merged,dict(digest=digest,base=incoming,empty=False)


def synchronize(review, *, empty=False, request=None):
    with data_lock(review.folder):
        if empty:
            with connection(review.path) as db:
                if db.execute("SELECT 1 FROM revision UNION ALL SELECT 1 FROM workspace LIMIT 1").fetchone():
                    raise ValueError("--empty only starts a new workspace. Existing work was left intact.")
                digest = content_digest(read_files(review.root))
                remember(db,dict(digest=digest,base=serialize(([],[])),empty=True))
            return
        if review.read_package(review.active):
            if request:
                raise ValueError("Slutför eller stäng utkastet först.")
            return
        choices = request.get("choices",{}) if request else {}
        if not isinstance(choices,dict):
            raise ValueError("Ogiltigt val.")
        plan = pending(review,choices)
        if not plan:
            return
        info,snapshot,local,ids,merged,state = plan
        if not request and info["conflicts"]:
            return
        if request and (request.get("token") != info["token"] or any(
                choices.get(c["id"]) not in ("local","published") for c in info["conflicts"])):
            raise ValueError("Granska ändringarna på nytt och välj ett värde för varje konflikt.")
        if merged == serialize(local):
            with connection(review.path) as db:
                remember(db,state)
            return
        pair = deserialize(merged)
        updated, identities = update_snapshot(snapshot,local,pair,ids)
        review.publish_revision(snapshot, updated, synchronization=(state,identities,pair))
