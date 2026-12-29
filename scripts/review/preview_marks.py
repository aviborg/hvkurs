"""Private preview notes and access to confirmed V2 corrections."""
from datetime import datetime, timezone
from uuid import uuid4

from scripts.catalog.common import data_lock, fingerprint


FIELDS = {
    "courses": ["Kursgrupp", "Kursnamn", "Kurskod", "Förkunskapskrav", "Omfattning",
                "Kursplan", "Kurslitteratur", "Målgrupp", "Kopplade tillfällen", "Övrigt"],
    "sessions": ["Datum", "Kursdelar", "Ansökan", "Plats", "Arrangör", "Målgrupp",
                 "Kurskoppling", "Dubblett", "Inställt", "Övrigt"],
}


def targets(catalog):
    result = {}
    for c in catalog["courses"]:
        code = c["canonical_kurskod"]
        result["courses:" + code] = dict(kind="courses", key=code, title=c["kursbenamning"],
                                          context=code + " · " + c["kursgrupp"])
    for s in catalog["sessions"]:
        key = s["session_id"]
        dates = " – ".join(dict.fromkeys(d for d in (s.get("startdatum"),s.get("slutdatum")) if d))
        context = " · ".join(filter(None,[dates or str(s.get("ar") or ""),s["region"],s.get("ort"),
                                          s.get("malgrupp")," | ".join(s["canonical_kurskoder"])]))
        result["sessions:" + key] = dict(kind="sessions",key=key,title=s["kursbenamning"],context=context)
    return result


def state(review):
    catalog = review.preview()
    records = targets(catalog)
    marks = review.read_package(review.folder / "preview-marks.json") or []
    aliases = {"courses:" + alias:"courses:" + c["canonical_kurskod"]
               for c in catalog["courses"] for alias in c["alternativa_kurskoder"]}
    for mark in marks:
        if mark["target"] not in records and mark["target"] in aliases:
            mark["target"] = aliases[mark["target"]]
    return dict(revision=fingerprint([catalog,marks]), fields=FIELDS, targets=records, marks=marks,
                canEdit=hasattr(review,"correct"))


def change(review, request):
    if not isinstance(request,dict):
        raise ValueError("Ogiltig begäran.")
    with data_lock(review.folder):
        data = state(review)
        if request.get("revision") != data["revision"]:
            raise ValueError("Katalogen eller markeringarna har ändrats. Ladda om sidan.")
        marks = data["marks"]
        item = next((m for m in marks if m["id"] == request.get("id")),None)
        action = request.get("action")
        if action in ("edit-form","edit-preview","edit-save") and data["canEdit"]:
            if request.get("id") is not None and not item:
                raise ValueError("Markeringen finns inte längre.")
            return review.correct(data, request, item)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if action == "save":
            target = request.get("target")
            if not isinstance(target,str) or target not in data["targets"]:
                raise ValueError("Posten finns inte längre i katalogen.")
            record = data["targets"][target]
            field, text = request.get("field"), request.get("comment")
            if field not in FIELDS[record["kind"]] or not isinstance(text,str) or not 1 <= len(text.strip()) <= 2000:
                raise ValueError("Välj ett fält och skriv en kommentar på 1–2 000 tecken.")
            if request.get("id") is None:
                item = dict(id=uuid4().hex, created=now, resolved=False, target=target, **record)
                marks.insert(0,item)
            elif not item or item["target"] != target or item["resolved"]:
                raise ValueError("Markeringen kan inte redigeras.")
            item.update(field=field,comment=text.strip(),updated=now)
        elif action in ("resolve","reopen") and item:
            item.update(resolved=action=="resolve",updated=now)
        else:
            raise ValueError("Okänd markering eller åtgärd.")
        review.save_package(review.folder / "preview-marks.json",marks)
        return state(review)
