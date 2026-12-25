"""Compare projections in memory. An explicit trial always creates a new, isolated directory."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..build_site import public_catalog
from ..catalog import fingerprint, normalize_code, write_json
from ..models import Course, Session
from .evaluate import historical, inventory, read
from .publication import project, site_catalog
from .store import EMPTY, backup, commit, connection, load_public, verify_backup
from .workspace import SQLiteReview


def compare(rows, pair):
    original = public_catalog([Course.model_validate(c) for c in rows["courses"]],
                              [Session.model_validate(s) for s in rows["sessions"]])
    projected = site_catalog(*pair)
    # Preview IDs for unnamed codes are allocated afresh in memory. Compare
    # those links by their legacy keys, including references in prerequisites.
    uncoded = {c.id:normalize_code(c.kursbenamning) for c in pair[0]
               if not c.komponenter and not c.varianter[0].kurskod}
    for row in projected["courses"]:
        refs = [r for g in row["forkunskaper"]["kurser"] for r in g["alternativ"]]
        for ref in [row, *refs, *row["ger_behorighet_till"]]:
            key = ref["canonical_kurskod"]
            ref["canonical_kurskod"] = uncoded.get(key,key)
    for row in projected["sessions"]:
        row["canonical_kurskoder"] = [uncoded.get(k,k) for k in row["canonical_kurskoder"]]
    result = dict(identities=len(pair[0]), variants=sum(len(c.varianter) for c in pair[0]),
                  shared=sorted(([v.kurskod for v in c.varianter] for c in pair[0] if len(c.varianter)>1),key=str))
    for kind, field in (("courses", "canonical_kurskod"), ("sessions", "session_id")):
        left, right = ({r[field]:r for r in v[kind]} for v in (original,projected))
        if len(left) != len(original[kind]) or len(right) != len(projected[kind]):
            raise ValueError(f"Duplicate {kind} in site projection")
        changed = {}
        for key in sorted(left.keys() & right.keys()):
            old, new = left[key], right[key]
            delta = {}
            for k, v in old.items():
                if k in {"needs_human_review", "vecka"}:
                    continue
                other = new.get(k)
                if k == "ansokningsstatus" and v == "open" and other == "unknown" and old.get("sista_ansokningsdag"):
                    continue
                if k == "delar":
                    fields = ("benamning","dagar","startdatum","slutdatum")
                    v, other = ([{f:p.get(f) for f in fields} for p in parts] for parts in (v,other))
                if k == "forkunskaper":
                    v = {field:value for field,value in v.items() if field!="raw_text"}
                    for group in other["kurser"]:
                        for ref in group["alternativ"]:
                            if not ref.get("villkor"):
                                ref.pop("villkor",None)
                if v != other:
                    delta[k] = dict(before=v,after=other)
            if delta:
                changed[key] = dict(name=old["kursbenamning"], fields=delta)
        result[kind] = dict(before=len(left),after=len(right),removed=sorted(left.keys()-right.keys()),
                            added=sorted(right.keys()-left.keys()),changed=changed)
    return result


def inspect(root):
    rows = read(root / ".review/catalog.json")
    return compare(rows,project(rows,{}))


def trial(root, destination):
    """Import historical snapshots verbatim, without rerunning decisions or copying PDFs."""
    status = inventory(root)
    if status["active_draft"] or any(status[k][f] for k in ("courses","sessions")
                                     for f in ("changed","only_exported","only_reviewed")):
        raise ValueError("Resolve the open draft or export differences before a trial.")
    rows = read(root / ".review/catalog.json")
    if fingerprint(rows) != status["revision"]:
        raise ValueError("Catalog changed during inventory")
    steps = rows.get("history", [])
    if not steps:
        raise ValueError("No reviewed document history")
    if [h["sha256"] for h in steps] != rows["reviewed"]:
        raise ValueError("Unexpected history order")
    versions = {s["version"]:historical(root,s,"version") for s in steps}
    bases = [historical(root,s,"baseline") for s in steps]
    for n, base in enumerate(bases):
        if base["reviewed"] != rows["reviewed"][:n]:
            raise ValueError("Unexpected revision order")
    destination.mkdir(parents=True,exist_ok=False)
    review = SQLiteReview(destination)
    expected = fingerprint(EMPTY)
    for n, step in enumerate(steps,1):
        review.snapshot(versions[step["version"]])
        review.snapshot(bases[n-1])
        snapshot = dict(bases[n],history=steps[:n]) if n<len(steps) else rows
        commit(review.path,snapshot,versions,expected)
        expected = fingerprint(snapshot)
    with connection(review.path, readonly=True) as db:
        pair = load_public(db)
    report = compare(rows,pair)
    saved = backup(review.path,review.backups)
    with TemporaryDirectory() as temp:
        if verify_backup(saved,Path(temp)/"restored.sqlite3") != pair or review.base()!=rows:
            raise ValueError("Trial verification failed")
    if status != inventory(root):
        raise ValueError("The original changed during the trial. Discard the trial.")
    report.update(verified=True, source_revision=expected, documents=len(steps), pdfs_copied=False)
    write_json(destination/"comparison.json",report)
    return report
