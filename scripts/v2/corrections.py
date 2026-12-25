"""Replay explicit migration decisions at the boundary between the two workspaces."""
from copy import deepcopy


def merged_session(row, peer):
    """Keep the original registration ID. Never discard conflicting details."""
    if (row["session_id"] == peer["session_id"] or row["delar"] or peer["delar"]
            or not row["canonical_kurskoder"] or not row["sista_ansokningsdag"]
            or any(row[k] != peer[k] for k in ("canonical_kurskoder", "startdatum", "slutdatum",
                                              "sista_ansokningsdag", "installd"))):
        raise ValueError("Tillfällena har olika registreringsuppgifter.")
    result = deepcopy(peer)
    for k, v in row.items():
        if k == "session_id":
            continue
        if k in {"kallor", "import_keys", "olosta_kurskoder"}:
            result[k] = sorted(set(peer.get(k, [])) | set(v))
        elif k == "needs_human_review":
            result[k] = v or peer[k]
        elif result.get(k) in (None, "", []):
            result[k] = v
        elif v not in (None, "", []) and result[k] != v:
            if k not in {"region", "ort", "kursbenamning"} or result[k].casefold() != v.casefold():
                raise ValueError(f"Kontrollera motstridiga uppgifter i {k} före sammanslagning.")
    return result


def apply_corrections(rows, migration):
    sessions = {s["session_id"]:s for s in rows["sessions"]}
    courses = {c["canonical_kurskod"]:c for c in rows["courses"]}
    for choice in migration["decisions"]:
        if choice["action"] == "keep":
            continue
        key, field = choice["key"], choice["field"]
        row = (courses if field == "har_kursplan" else sessions).get(key)
        if not row or row.get(field) not in (choice["before"], choice["after"]):
            raise ValueError(f"{key} · {field} har ändrats sedan migreringen. Kontrollera det tidigare beslutet.")
        row[field] = choice["after"]
        if choice["action"] == "merge":
            target = choice["target"]
            if target not in sessions:
                raise ValueError("Det andra kurstillfället saknas efter omgranskningen.")
            sessions[target] = merged_session(row, sessions[target])
            del sessions[key]
    return dict(rows, sessions=list(sessions.values()), migration=migration)
