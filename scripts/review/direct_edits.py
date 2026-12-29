"""Preview explicit, typed corrections and replay them at their original document boundary."""
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from typing import get_args

from scripts.catalog.audiences import audience_codes
from scripts.catalog.common import fingerprint
from scripts.catalog.models import Course, Session
from scripts.catalog.rules import group_rule
from scripts.catalog.session_parts import part_bounds
from scripts.publication.projection import project
from scripts.catalog.store import connection, registry


COURSE_FIELDS = {
    "Kursgrupp": [("kursgrupp", "Kursgrupp", "group")],
    "Kursnamn": [("kursbenamning", "Kursnamn", "required")],
    "Omfattning": [("omfattning.dagar", "Dagar", "number"), ("omfattning.timmar", "Timmar", "number")],
    "Kurslitteratur": [("kurslitteratur", "Kurslitteratur", "lines")],
    "Målgrupp": [("befattningstaggar", "Befattningar", "lines"), ("urval_raw", "Urval", "text")],
    "Förkunskapskrav": [("forkunskapskrav_strukturerad.ovriga_krav", "Övriga krav", "lines")],
    "Kursplan": [("har_kursplan", "Kursplan finns", "bool"), ("syfte", "Syfte", "text"),
                 ("innehall", "Innehåll", "text"), ("slutmal", "Slutmål", "text"),
                 ("delmal", "Delmål", "lines"), ("genomforande_skola", "Genomförande", "text"),
                 ("examination", "Examination", "text"), ("kursansvarig", "Kursansvarig", "text"),
                 ("faststallande_datum", "Fastställd", "date")],
    "Övrigt": [("ovrigt", "Övrigt", "text")],
}
SESSION_FIELDS = {
    "Datum": [("startdatum", "Startdatum", "date"), ("slutdatum", "Slutdatum", "date")],
    "Ansökan": [("sista_ansokningsdag", "Sista ansökningsdag", "date")],
    "Plats": [("ort", "Ort", "text"), ("region", "Region", "required")],
    "Arrangör": [("ansvarig_enhet", "Ansvarig enhet", "text")],
    "Målgrupp": [("malgrupp", "Målgrupp", "text")],
    "Inställt": [("installd", "Inställt", "bool")],
    "Kursnamn": [("kursbenamning", "Namn för tillfället", "required")],
}
GROUPS = get_args(Course.model_fields["kursgrupp"].annotation)


def locate(snapshot, ids, kind, key):
    if kind == "sessions":
        return [r for r in snapshot[kind] if r["session_id"] == key]
    # The public key of a course without a printed code is its opaque ID.
    identity = ids.get(key, (key,))[0]
    return [r for r in snapshot["courses"] if r["aktiv"] and
            ids.get(r["canonical_kurskod"], (None,))[0] == identity]


def controls(kind, rows):
    if kind == "courses":
        groups = dict(COURSE_FIELDS)
        if any(group_rule(r["canonical_kurskod"],r["kursbenamning"]) for r in rows):
            groups.pop("Kursgrupp")
        if len(rows)>1:
            # Audience-specific tags must not be copied between variants.
            groups.pop("Målgrupp")
        return groups
    groups = dict(SESSION_FIELDS)
    row = rows[0]
    if row["delar"]:
        groups.pop("Datum")
        groups["Kursdelar"] = [
            (f"delar.{index}.{key}", f"Del {index+1} · {label}", typ)
            for index in range(len(row["delar"]))
            for key, label, typ in [("benamning","Benämning","text"),("dagar","Dagar","integer"),
                                    ("startdatum","Startdatum","date"),("slutdatum","Slutdatum","date")]]
    if audience_codes(row.get("raw_kurskod")):
        groups.pop("Målgrupp",None)
    return groups


def parent(row, path):
    *parts, key = path.split(".")
    for p in parts:
        row = row[int(p)] if isinstance(row,list) else row[p]
    return row,key


def parse(value, typ):
    if not isinstance(value,str) or len(value)>50000:
        raise ValueError("Ogiltigt fältvärde.")
    value = value.strip()
    if typ=="bool":
        if value not in ("true","false"):
            raise ValueError("Välj ja eller nej.")
        return value=="true"
    if typ=="group" and value not in GROUPS:
        raise ValueError("Välj en giltig kursgrupp.")
    if typ=="required" and not value:
        raise ValueError("Ett obligatoriskt fält är tomt.")
    if typ=="lines":
        return [s.strip() for s in value.splitlines() if s.strip()]
    if typ in ("integer","number") and value:
        number = int(value) if typ=="integer" else float(value.replace(",","."))
        if number<=0 or not isfinite(number):
            raise ValueError("Ange ett positivt antal.")
        return number
    return value or None


def form_for(kind, rows, mark):
    sections = {}
    for name, fields in controls(kind,rows).items():
        controls_for_field = []
        for path,label,typ in fields:
            values = [obj.get(k) for obj,k in (parent(r,path) for r in rows)]
            if any(v != values[0] for v in values[1:]) and name!="Kursgrupp":
                continue
            controls_for_field.append(dict(path=path,label=label,type=typ,value=values[0]))
        if controls_for_field:
            sections[name] = controls_for_field
    selected = mark["field"] if mark else None
    if selected=="Datum" and "Kursdelar" in sections:
        selected="Kursdelar"
    if mark and selected not in sections:
        raise ValueError("Denna uppgift styrs av kurskod, namn eller kopplingar. Använd Granska igen för att ändra underlaget.")
    return dict(sections=sections,selected=selected,groups=GROUPS,
                variants=[r["canonical_kurskod"] for r in rows] if kind=="courses" else [])


def make_changes(rows, kind, section, submitted):
    specs = controls(kind,rows).get(section,[])
    if not specs or not isinstance(submitted,dict) or not submitted or not submitted.keys() <= {s[0] for s in specs}:
        raise ValueError("Välj uppgifter att rätta.")
    changes = []
    for row in rows:
        key = row["session_id"] if kind=="sessions" else row["canonical_kurskod"]
        original = deepcopy(row)
        labels = {}
        for path,label,typ in specs:
            if path not in submitted:
                continue
            obj,k = parent(row,path)
            obj[k] = parse(submitted[path],typ)
            labels[path.split(".")[0]] = section if "." in path else label
        if kind=="sessions":
            if row["delar"] and section=="Kursdelar":
                bounds = part_bounds(Session.model_validate(row).delar)
                for k in ("startdatum","slutdatum"):
                    row[k] = bounds.get(k)
                    labels[k] = "Startdatum" if k=="startdatum" else "Slutdatum"
            if section in ("Datum", "Kursdelar") and row["startdatum"]:
                row["ar"] = int(row["startdatum"][:4])
                labels["ar"]="År"
        elif section=="Kursnamn":
            rule = group_rule(key,row["kursbenamning"])
            if rule:
                row["kursgrupp"] = rule["group"]
                labels["kursgrupp"]="Kursgrupp"
        for field,label in labels.items():
            if original.get(field)!=row.get(field):
                changes.append(dict(kind=kind,key=key,field=field,label=label,
                                    before=original.get(field),after=row.get(field)))
    if not changes:
        raise ValueError("Inga värden har ändrats.")
    return changes


def correct(review, data, request, mark):
    if review.read_package(review.active):
        raise ValueError("Slutför eller stäng den öppna dokumentgranskningen före rättelsen.")
    target = mark["target"] if mark else request.get("target")
    record = data["targets"].get(target) if isinstance(target,str) else None
    if not record or (mark and mark["resolved"]):
        raise ValueError("Posten eller den öppna markeringen saknas.")
    current = review.base()
    updated = deepcopy(current)
    with connection(review.path,readonly=True) as db:
        ids = registry(db)
    rows = locate(updated,ids,record["kind"],record["key"])
    if not rows:
        raise ValueError("Posten finns inte längre.")
    form = form_for(record["kind"],rows,mark)
    if request["action"]=="edit-form":
        return form
    section = request.get("section")
    if not isinstance(section,str) or section not in form["sections"] or (mark and form["selected"]!=section):
        raise ValueError("Fel fält för markeringen.")
    values = request.get("values")
    if not isinstance(values,dict) or not values.keys()<={f["path"] for f in form["sections"][section]}:
        raise ValueError("Ogiltiga fält.")
    changes = make_changes(rows,record["kind"],section,values)
    project(updated,ids)
    resolved = [mark] if mark else []
    # Only include sibling reports when they explicitly request this very same group.
    if section=="Kursgrupp":
        keys = {"courses:"+code for code in form["variants"]}
        resolved.extend(m for m in data["marks"] if not m["resolved"] and m!=mark and m["target"] in keys
                        and m["field"]==section and m["comment"].strip().casefold()==rows[0]["kursgrupp"].casefold())
    event = dict(documents=len(current["history"]), changes=changes, reports=[m["id"] for m in resolved])
    token = fingerprint([data["revision"],current,event,target,section])
    if request["action"]=="edit-preview":
        return dict(token=token,changes=changes,resolves=len(resolved))
    if request.get("token")!=token or request.get("confirmed") is not True:
        raise ValueError("Kontrollera och bekräfta rättelsen på nytt.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for m in resolved:
        m.update(resolved=True,updated=now)
    updated.setdefault("direct_edits",[]).append(dict(event,created=now))
    review.publish_revision(current,updated,marks=data["marks"])
    return dict(saved=True,warning=review.warning)


def current_corrections(base):
    """Keep only corrections that a later review has not superseded."""
    records = {r["canonical_kurskod"]: r for r in base["courses"]}
    records.update({r["session_id"]: r for r in base["sessions"]})
    latest = {}
    for event in base.get("direct_edits", []):
        for change in event["changes"]:
            latest[change["key"], change["field"]] = change["after"]
    for (key, field), value in latest.items():
        if key in records and records[key].get(field) == value:
            yield key, field, value


def replay_edits(rows, current):
    count = len(rows["reviewed"])
    edits = [e for e in current.get("direct_edits",[]) if e["documents"]<=count]
    for event in edits:
        if event["documents"]!=count:
            continue
        if "sync" in event:
            from scripts.catalog.sync import apply_sync
            apply_sync(rows, event["sync"])
            continue
        for change in event["changes"]:
            kind,key,field = change["kind"],change["key"],change["field"]
            id_field = "session_id" if kind=="sessions" else "canonical_kurskod"
            row = next((r for r in rows[kind] if r[id_field]==key),None)
            if not row or row.get(field) not in (change["before"],change["after"]):
                raise ValueError(f"{key} · {field} krockar med en tidigare rättelse. Kontrollera omgranskningen.")
            row[field] = deepcopy(change["after"])
    if edits:
        rows["direct_edits"] = edits
    return rows
