"""Plan reviewed corrections in memory and install a verified, separate v2 workspace."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from ..catalog import data_lock, fingerprint, write_json
from .audit import findings, summary
from .corrections import apply_corrections, merged_session
from .evaluate import inventory, read
from .publication import project
from .store import backup, commit, connection, load_public, verify_backup
from .trial import compare, trial
from .workspace import SQLiteReview, database


def source(root):
    if database(root).parent.exists():
        raise ValueError("En v2-arbetskatalog finns redan. Ingen katalog skrivs över.")
    status = inventory(root)
    if status["active_draft"]:
        raise ValueError("Slutför eller stäng den öppna granskningen före migrering.")
    for kind in ("courses", "sessions"):
        info = status[kind]
        if (info["reviewed"] != info["exported"] or info["changed"] or
                info["only_reviewed"] or info["only_exported"]):
            raise ValueError("Exporten skiljer sig från granskningen. Kontrollera skillnaderna före migrering.")
    rows = read(root / ".review/catalog.json")
    if fingerprint(rows) != status["revision"] or not rows.get("history"):
        raise ValueError("Katalogen ändrades eller saknar dokumenthistorik.")
    return rows


def proposals(root, rows):
    sessions = {r["session_id"]:r for r in rows["sessions"]}
    result = []
    for issue in findings(rows, root):
        if issue["priority"] != 1:
            continue
        key, field, proposed = issue["key"], issue["field"], issue["proposal"]
        item = dict(issue, actions=["keep"])
        if issue["kind"] == "description" and field == "har_kursplan" and proposed is True:
            item["after"] = True
        elif issue["kind"] == "dates" and field == "ar" and isinstance(proposed, int):
            item["after"] = proposed
        elif (issue["kind"] == "dates" and field in ("startdatum","slutdatum")
              and isinstance(proposed,dict) and proposed.get(field)):
            item["after"] = proposed[field]
        if "after" in item:
            item["actions"].append("accept")
            candidates = issue.get("candidates") or []
            if field in ("startdatum","slutdatum") and len(candidates)==1:
                peer = sessions[candidates[0]]
                try:
                    combined = merged_session({**sessions[key], field:item["after"]}, peer)
                except ValueError as exc:
                    item["merge_warning"] = str(exc)
                else:
                    item["actions"].append("merge")
                    item["combined"] = {k:combined.get(k) for k in (
                        "session_id","startdatum","slutdatum","sista_ansokningsdag","region","ort",
                        "ansvarig_enhet","malgrupp","ovrigt","kallor","canonical_kurskoder")}
        result.append(item)
    return dict(revision=fingerprint(rows), documents=len(rows["history"]), courses=len(rows["courses"]),
                sessions=len(rows["sessions"]), issues=result)


def prepare(root):
    return proposals(root, source(root))


def decisions_for(plan, choices):
    if not isinstance(choices,dict) or set(choices) != {i["id"] for i in plan["issues"]}:
        raise ValueError("Ta ställning till varje förslag. Ladda om sidan om underlaget ändrats.")
    decisions = []
    for issue in plan["issues"]:
        action = choices[issue["id"]]
        if action not in issue["actions"]:
            raise ValueError("Ogiltigt beslut.")
        decisions.append(dict(id=issue["id"], key=issue["key"], field=issue["field"],
                              before=issue["value"], after=issue.get("after"), action=action,
                              target=issue["combined"]["session_id"] if action=="merge" else None,
                              estimated=issue["field"] in (issue.get("estimated") or []),
                              reason=issue["reason"], evidence=issue.get("evidence", [])))
    return dict(source_revision=plan["revision"], documents=plan["documents"], decisions=decisions)


def preview(root, revision, choices):
    original = source(root)
    plan = proposals(root, original)
    if plan["revision"] != revision:
        raise ValueError("Katalogen har ändrats. Ladda om sidan.")
    decisions = decisions_for(plan, choices)
    updated = apply_corrections(deepcopy(original), decisions)
    diff = compare(original, project(updated, {}))
    report = dict(comparison=diff, remaining=summary(findings(updated)),
                  approved=sum(d["action"] != "keep" for d in decisions["decisions"]),
                  merged=sum(d["action"] == "merge" for d in decisions["decisions"]))
    return updated, dict(report, token=fingerprint([updated,report]))


def install(root, revision, choices, token):
    """Only invoked after explicit confirmation. Rename into a previously absent directory."""
    with data_lock(root / ".review"):
        updated, report = preview(root, revision, choices)
        if token != report["token"]:
            raise ValueError("Förhandsgranskningen har ändrats. Kontrollera resultatet igen.")
        destination = database(root).parent
        with TemporaryDirectory(dir=destination.parent, prefix="migration-") as tmp:
            staging = Path(tmp) / "trial"
            original = trial(root, staging)
            if original["source_revision"] != revision:
                raise ValueError("Underlaget har ändrats.")
            review = SQLiteReview(staging)
            versions = {s["version"]:review.read_version(s["version"]) for s in updated["history"]}
            rev = commit(review.path, updated, versions, revision)
            with connection(review.path, readonly=True) as db:
                pair = load_public(db)
            saved = backup(review.path, review.backups)
            restored = verify_backup(saved, Path(tmp)/"restored.sqlite3")
            if restored != pair or review.base()!=updated:
                raise ValueError("Kontrollen av säkerhetskopian misslyckades.")
            rows = source(root)
            if fingerprint(rows) != revision or compare(rows,pair) != report["comparison"]:
                raise ValueError("Katalogen eller jämförelsen har ändrats.")
            result = dict(report, verified=True, revision=rev, source_revision=revision)
            write_json(review.folder / "migration.json", dict(result, approval=updated["migration"]))
            if destination.exists():
                raise ValueError("V2-katalogen finns redan.")
            review.folder.rename(destination)
            return result
