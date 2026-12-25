"""Stage changes and commit one reviewed document as a single local snapshot."""
import json
import re
from time import monotonic
from collections import Counter
from copy import deepcopy

from .audiences import expand_audiences
from .catalog import course_codes, data_lock, fingerprint, normalize_code, write_json
from .comparisons import Comparisons, classify_courses, compare_import
from .document_review import schedule_codes
from .import_queue import file_hash, load_queue
from .session_matching import SOURCE_FIELDS
from .models import Course, Session
from .part_review import fold_previous
from .references import Directory, REQUIRED, compact, course_matches, learn_edits
from .review_extract import EvidenceIndex, extract_document, page_text, suggest_parts, suggest_schedule
from .review_notes import clean_note, clean_syllabus, note_flags
from .review_rules import chapter_pages, course_group, group_rule, normalize_approval, past_date, wording
from .review_sessions import refresh_pending_combinations, refresh_sessions, review_directory, session_aliases
from .session_links import SessionLinks, course_title, printed_abbreviation, printed_code, schedule_courses
from .session_parts import combine_parts, part_bounds
from .syllabus import CONTENT, merge_syllabus
from .validate import check_dates, require_valid

MODELS = {"courses": Course, "sessions": Session}
KEYS = {"courses": "canonical_kurskod", "sessions": "session_id"}


def validate(rows):
    courses = [Course.model_validate(c) for c in rows["courses"]]
    sessions = [Session.model_validate(s) for s in rows["sessions"]]
    require_valid(courses, sessions)


def eligible(item):
    return not (item.get("decision") or item["flags"] or item["matches"] or item.get("advice")
                or item["candidate"]["needs_human_review"])


def normalize_decision(kind, decision, courses):
    """Keep a combined syllabus independent of each component, even for cached proposals."""
    row = decision["row"]
    if kind == "sessions":
        codes = row["canonical_kurskoder"]
        row["canonical_kurskoder"] = course_codes("|".join(codes)) if codes else []
        if row.get("olosta_kurskoder"):
            row["olosta_kurskoder"] = course_codes("|".join(row["olosta_kurskoder"]))
        row["canonical_kurskod"] = next(iter(row["canonical_kurskoder"]), "")
        return
    code = normalize_code(row.get("canonical_kurskod") or "")
    row["canonical_kurskod"] = code
    target = decision.get("target") or ""
    if decision.get("promote"):
        if not code or not target or "|" in code or "|" in target:
            raise ValueError("Välj en enskild kurs och ange dess nya huvudkod.")
        if any(c["canonical_kurskod"] != target and code in
               (c["canonical_kurskod"], *c["alternativa_kurskoder"]) for c in courses):
            raise ValueError(f"{code} används redan av en annan kurs.")
    if "|" not in code:
        if "|" in target:
            raise ValueError("En enskild kurs kan inte ersätta en kombinerad kurs.")
        return
    aliases = {normalize_code(a): c["canonical_kurskod"] for c in courses for a in c["alternativa_kurskoder"]}
    parts = [aliases.get(part, part) for part in course_codes(code)]
    if len(set(parts)) != len(parts):
        raise ValueError("En kurs och dess alternativa kod kan inte kombineras.")
    if row["alternativa_kurskoder"]:
        raise ValueError("Lämna Alternativa koder tomt för en kombinerad kurs.")
    existing = next((c["canonical_kurskod"] for c in courses if "|" in c["canonical_kurskod"]
                     and set(course_codes(c["canonical_kurskod"])) == set(parts)), None)
    if existing and target != existing:
        raise ValueError(f"Kombinationen finns redan. Välj {existing} för att jämföra.")
    row["canonical_kurskod"] = existing or " | ".join(parts)
    decision["target"] = existing or ""


def reconcile_catalog(rows, memory):
    directory = [Course.model_validate(c) for c in rows["courses"]]
    references = Directory(directory, memory)
    for row in rows["courses"]:
        unresolved = references.resolve(row)
        if row.get("review_note"):
            note_flags(row, unresolved)
    rows["learning"] = memory
    return directory


def build_proposals(document, base, filename, pages, suggest=None, match_schedule=None, *, calendar_review=False):
    evidence = EvidenceIndex(pages)
    chapters = chapter_pages(pages)
    approved = {c["canonical_kurskod"]: c for c in base["courses"]}
    reviewed_titles = set()
    courses = [Course.model_validate(c) for c in base["courses"]]
    incoming = [Course.model_validate(c).model_copy(deep=True) for c in document["courses"]]
    sessions = combine_parts(document["sessions"], suggest)
    schedule = schedule_codes(incoming, sessions, courses, match_schedule)
    memory = base.get("learning", {})
    known = Directory(courses, memory)
    combinations = {frozenset(course_codes(c.canonical_kurskod)): c.canonical_kurskod
                    for c in courses if "|" in c.canonical_kurskod}
    for record in incoming:
        clean_syllabus(record)
        clean_note(record)
        code = normalize_code(record.canonical_kurskod)
        if not code and len(record.raw_kurskoder) == 1:
            printed = normalize_code(record.raw_kurskoder[0])
            if printed_code(printed):
                code = printed
        if not code and record.kursbenamning.strip():
            code = normalize_code(record.kursbenamning)
        raw = frozenset(normalize_code(s) for s in record.raw_kurskoder if s.strip())
        if code in raw and raw in combinations:
            code = combinations[raw]
        learned = known.by_code.get(code, set())
        if len(learned) == 1 and "code:" + code in memory:
            if not record.raw_kurskoder and record.canonical_kurskod:
                record.raw_kurskoder = [record.canonical_kurskod]
            code = next(iter(learned))
        record.canonical_kurskod = code
        record.kursbenamning = course_title(record.kursbenamning, approved.get(code, {}).get("kursbenamning"))
        edited = memory.get("title:" + code + ":" + compact(record.kursbenamning), [])
        if len(edited) == 1 and approved.get(code, {}).get("kursbenamning") == edited[0]:
            record.kursbenamning = edited[0]
            reviewed_titles.add((code, edited[0]))
        groups = memory.get("group:" + code, [])
        if record.kursgrupp == "Övrigt" and len(groups) == 1:
            record.kursgrupp = groups[0]
        record.alternativa_kurskoder = []
    directory = courses + incoming
    references = Directory(directory, memory)
    counts = Counter(c.canonical_kurskod for c in incoming)
    names = Counter(compact(c.kursbenamning) for c in incoming)
    proposals = {}
    for kind, records in (("courses", incoming), ("sessions", sessions)):
        for index, record in enumerate(records):
            flags = {}
            unresolved = set()
            if kind == "courses":
                row = record.model_dump()
                source = evidence.find(row)
                chapter = chapters.get(source.get("page"))
                group = group_rule(row["canonical_kurskod"], row["kursbenamning"])
                if group:
                    source["fallback_group"] = chapter or row["kursgrupp"]
                    row["kursgrupp"] = group["group"]
                    source["group_rule"] = group["hint"]
                elif chapter:
                    row["kursgrupp"] = source["chapter"] = chapter
                matches = course_matches(row, courses)
                kept = memory.get("keep:" + compact(row["kursbenamning"]), [])
                if len(kept) == 1 and kept[0] in approved and kept[0] not in matches:
                    matches.append(kept[0])
                prior = approved.get(record.canonical_kurskod)
                if not prior and len(matches) == 1:
                    candidate = approved[matches[0]]
                    if (record.canonical_kurskod in candidate["alternativa_kurskoder"]
                            or compact(record.kursbenamning) == compact(candidate["kursbenamning"])):
                        prior = candidate
                if references.numbered_prerequisite(row) is None:
                    unresolved.add(REQUIRED)
                unresolved.update(references.resolve(row, prior))
                for key in unresolved:
                    flags[key] = "Kontrollera kursreferensen."
                normalize_approval(row, prior or {}, flags)
                if row["katalogdatum"] and len(row["katalogdatum"]) > 10:
                    flags["katalogdatum"] = row["katalogdatum"]
                    row["katalogdatum"] = row["katalogdatum"][:10]
                code = record.canonical_kurskod
                if (code and counts[code] > 1) or names[compact(record.kursbenamning)] > 1:
                    source["repeated_in_document"] = True
                if not code or (not record.raw_kurskoder and compact(code) == compact(record.kursbenamning)):
                    flags["canonical_kurskod"] = "Kurskod saknas i källan."
                elif "|" in code:
                    flags["canonical_kurskod"] = "Kontrollera delkurserna i den kombinerade kursplanen."
                elif counts[code] > 1 or len(set(record.raw_kurskoder)) > 1:
                    flags["canonical_kurskod"] = "Koden återkommer eller flera koder anges i källan."
                elif not printed_code(code) and not record.raw_kurskoder and not matches and not any(c.isdigit() for c in code):
                    flags["canonical_kurskod"] = "Kontrollera om detta är ett namn eller en äldre kurskod."
                elif names[compact(record.kursbenamning)] > 1:
                    flags["canonical_kurskod"] = "Samma kursnamn har flera koder i dokumentet."
                elif matches:
                    prior = next(c for c in courses if c.canonical_kurskod == matches[0])
                    if code not in (prior.canonical_kurskod, *prior.alternativa_kurskoder):
                        flags["canonical_kurskod"] = "Liknande kurs med en annan kod."
                    elif compact(wording(prior.kursbenamning)) != compact(wording(record.kursbenamning)):
                        flags["kursbenamning"] = "Kursnamnet skiljer sig från den granskade kursen."
            else:
                session = Session.model_validate(record)
                clean_note(session)
                session.kallor = [filename]
                if (session.vecka and not session.delar and not session.startdatum and not session.slutdatum
                        and not any((session.ort, session.ansvarig_enhet, session.raw_kurskod))):
                    flags["vecka"] = ("Ofullständig schemarad. Kursdatum, ort, ansvarig enhet och kurskod "
                                      "saknas. Kontrollera om detta är ett eget kurstillfälle innan du godkänner.")
                identity = fingerprint([filename, session.model_dump(exclude=SOURCE_FIELDS)])
                session.session_id = f"SES-{session.ar}-{identity[:16]}"
                session.import_keys = [identity]
                matches = []
                row = session.model_dump()
                if not session.startdatum and not session.delar and "vecka" not in flags:
                    flags["startdatum"] = session.datum_raw or "Exakt startdatum saknas."
            row["kallor"] = [filename]
            if kind == "courses":
                ignore = {"kursgrupp"} if chapter or group else set()
                if (record.canonical_kurskod, record.kursbenamning) in reviewed_titles:
                    ignore.add("kursbenamning")
                if past_date(row["faststallande_datum"]):
                    ignore.add("faststallande_datum")
                flags.update(note_flags(row, unresolved, ignore))
                if index in schedule:
                    message, uncertain = schedule[index]
                    source["schedule_evidence"] = message
                    if uncertain:
                        flags["canonical_kurskod"] = message
            else:
                source = evidence.find(row)
                if "vecka" in flags and row["datum_raw"] and not row["ansokan_raw"]:
                    weeks = re.fullmatch(r"(v\d{3})\s*;\s*(v\d{3})", row["datum_raw"], re.I)
                    if weeks and " ".join(weeks.groups()).casefold() in source.get("excerpt", "").casefold():
                        row["ansokan_raw"] = row["datum_raw"]
                        row["datum_raw"] = None
                        flags["ansokan_raw"] = "Kontrollera anmälningsveckorna för enskild elev och MR-grupp."
                if session.delar:
                    hits = [evidence.find({**row, "startdatum": part.startdatum})
                            for part in session.delar]
                    pages_found = list(dict.fromkeys(hit["page"] for hit in hits if hit))
                    if pages_found:
                        source = {**next(hit for hit in hits if hit), "pages": pages_found}
            if source.get("excerpt") and (kind == "sessions" or (record.canonical_kurskod, record.kursbenamning) not in reviewed_titles):
                row["kursbenamning"] = printed_abbreviation(row["kursbenamning"], source["excerpt"])
            if not source.get("excerpt"):
                flags["kursbenamning"] = "Kontrollera mot PDF-filen. Ingen säker sidträff."
            pid = fingerprint([kind, row])
            if pid in proposals:
                proposals[pid]["flags"]["kursbenamning"] = "Identiska poster i samma dokument. Kontrollera antalet tillfällen."
                continue
            proposals[pid] = dict(id=pid, kind=kind, candidate=row, matches=matches,
                                  flags=flags, **source)
            if kind == "sessions":
                keys = ("canonical_kurskod", "canonical_kurskoder", "kursbenamning", "review_note", "needs_human_review")
                proposals[pid].update(source_link={k: row[k] for k in keys}, source_flags=flags)
    items = list(proposals.values())
    expand_audiences(items)
    if calendar_review:
        for item in items:
            if item["kind"] == "sessions":
                item["calendar"] = None
    refresh_sessions(items, base)
    classify_courses(items, base)
    return items


def promote_codes(rows, memory, changes):
    """Rename after all merges so decisions can still use their original targets."""
    for course in rows["courses"]:
        old = course["canonical_kurskod"]
        if "|" in old:
            new = " | ".join(changes.get(part, part) for part in course_codes(old))
            if new != old:
                changes[old] = new
        elif old in changes:
            course["alternativa_kurskoder"] = sorted(
                (set(course["alternativa_kurskoder"]) | {old}) - {changes[old]})
        course["canonical_kurskod"] = changes.get(old, old)
    retained = rows.get("retained", {})
    for old, new in changes.items():
        if old in retained:
            retained[new] = retained.pop(old)
    updated = {}
    for key, values in memory.items():
        kind, _, suffix = key.partition(":")
        if kind in {"code", "name", "session", "keep"}:
            values = [changes.get(value, value) for value in values]
            if kind == "code" and values == [suffix]:
                continue
        elif kind in {"group", "title"}:
            code, sep, rest = suffix.partition(":")
            key = kind + ":" + changes.get(code, code) + sep + rest
        updated[key] = list(dict.fromkeys(updated.get(key, []) + values))
    for old, new in changes.items():
        if "|" not in old:
            updated["code:" + old] = [new]
    return updated


def apply_decisions(base, package):
    base = deepcopy(base)
    retained = base.get("retained", {})
    package = deepcopy(package)
    tables = {kind: {r[KEYS[kind]]: r for r in base[kind]} for kind in MODELS}
    touched = set()
    changes = {}
    headings = {}
    aliases = {a: c["canonical_kurskod"] for c in base["courses"] for a in c["alternativa_kurskoder"]}
    for item in package["items"]:
        decision = item.get("decision", {})
        if decision.get("action") == "keep":
            if item["kind"] != "courses" or decision.get("target") not in tables["courses"]:
                raise ValueError("Kursen som ska behållas finns inte längre. Välj en befintlig kursplan.")
            continue
        if decision.get("action") == "reject":
            continue
        if decision.get("action") != "accept":
            raise ValueError("Granska alla poster först.")
        kind = item["kind"]
        if kind == "courses" and decision.get("target") in aliases:
            decision["target"] = aliases[decision["target"]]
        normalize_decision(kind, decision, base["courses"])
        key = KEYS[kind]
        table = tables[kind]
        target = decision.get("target")
        row = MODELS[kind].model_validate(decision["row"]).model_dump()
        if kind == "courses" and not target and row["har_kursplan"]:
            # Replaying an older review may now encounter a schedule-only entry.
            if row[key] in table and not table[row[key]]["har_kursplan"]:
                target = row[key]
        original = item["candidate"]
        row["kallor"] = original["kallor"]
        if kind == "sessions":
            row["raw_kurskod"] = original["raw_kurskod"]
            if item.get("part_match"):
                fold_previous(item, decision, table, touched)
            for alias, owner in session_aliases(item, decision).items():
                if owner not in tables["courses"] or alias in tables["courses"] or aliases.get(alias, owner) != owner:
                    raise ValueError(f"Koden {alias} kan inte sparas som alias för {owner}.")
                aliases[alias] = owner
                approved = tables["courses"][owner]["alternativa_kurskoder"]
                if alias not in approved:
                    approved.append(alias)
            row["session_id"] = original["session_id"]
            row["import_keys"] = original["import_keys"]
        if target:
            if target not in table:
                raise ValueError(f"Okänd post: {target}")
            old = table[target]
            row["kallor"] = sorted(set(old["kallor"] + row["kallor"]))
            if kind == "courses":
                if decision.get("promote") and row[key] != target:
                    changes[target] = row[key]
                sources = merge_syllabus(old, original, row, decision.get("cleared", []), retained.get(target))
                if sources:
                    retained[target] = sources
                else:
                    retained.pop(target, None)
                row["alternativa_kurskoder"] = [] if "|" in target else sorted(
                    (set(old["alternativa_kurskoder"] + row["alternativa_kurskoder"])
                     | {original[key], row[key]}) - {target, ""}
                )
                row["raw_kurskoder"] = sorted(set(old["raw_kurskoder"] + original["raw_kurskoder"]))
            else:
                row["import_keys"] = sorted(set(old["import_keys"] + row["import_keys"]))
            row[key] = target
        elif row[key] in table:
            raise ValueError(f"{row[key]} finns redan. Välj en befintlig post eller avvisa förslaget.")
        if (kind, row[key]) in touched:
            raise ValueError(f"Flera godkända förslag för {row[key]}. Välj en version.")
        touched.add((kind, row[key]))
        if kind == "sessions" and item.get("schedule_group"):
            headings[row[key]] = item["schedule_group"]
        if not row["kursbenamning"].strip():
            raise ValueError("Kursbenämning saknas.")
        table[row[key]] = row

    rows = {kind: list(table.values()) for kind, table in tables.items()}
    if retained:
        rows["retained"] = retained
    learning = learn_edits(package["items"], base.get("learning", {}), rows["courses"])
    if changes:
        learning = promote_codes(rows, learning, changes)
    accepted = [s for s in rows["sessions"] if ("sessions", s["session_id"]) in touched]
    directory = [Course.model_validate(c) for c in rows["courses"]]
    rows["courses"].extend(c.model_dump() for c in schedule_courses(directory, accepted, headings))
    directory = reconcile_catalog(rows, learning)
    links = SessionLinks(directory)
    for row in rows["sessions"]:
        if changes or row.get("olosta_kurskoder") or ("sessions", row["session_id"]) in touched:
            links.update(row)
    validate(rows)
    return rows


class Review:
    def save_package(self, path, package):
        write_json(path, package)

    def prepare_package(self, item, pdf, pages, report, base):
        doc = extract_document(self.root, pdf, item["sha256"], pages, report)
        report("Jämför kursplaner med schemat i dokumentet", records=doc)
        if file_hash(pdf) != item["sha256"]:
            raise ValueError("PDF-filen ändrades under importen.")
        items = build_proposals(doc, base, pdf.name, pages, suggest_parts(self.root, report),
                                suggest_schedule(self.root, report))
        compare_import(self.root, base, items, report)
        classify_courses(items, base)
        return {"items": items, "origin": doc["origin"], "sha256": item["sha256"]}

    def __init__(self, root, fresh=False):
        self.progress = None
        self.root = root
        self.folder = root / ".review"
        self.path = self.folder / "catalog.json"
        if not self.path.exists():
            rows = {k: [] if fresh else json.loads((root / "data" / f"{k}.json").read_bytes())
                    for k in MODELS}
            validate(rows)
            write_json(self.path, {**rows, "reviewed": []})

    def base(self):
        return json.loads(self.path.read_bytes())

    def package_path(self, item, base):
        return self.folder / "documents" / (fingerprint([item["sha256"], base]) + ".json")

    def finish(self, base, item, package):
        rows = apply_decisions(base, package)
        write_json(self.path, {**rows, "reviewed": [*base["reviewed"], item["sha256"]]})

    def state(self):
        base = self.base()
        queue = load_queue(self.root)["documents"]
        item = next((d for d in queue if d["status"] == "pending"), None)
        package = None
        if item:
            path = self.package_path(item, base)
            if path.exists():
                package = json.loads(path.read_bytes())
                refresh_pending_combinations(package["items"], base)
        return dict(queue=queue, current=item, package=package, catalog=base, combinedCourses=True,
                    syllabusFields=sorted(CONTENT), sessionLinkPicker=True,
                    revision=fingerprint([base, item, package]))

    def prepare(self, item, base, path):
        started = monotonic()

        def report(stage, completed=None, total=None, records=None):
            # Publish one snapshot so the HTTP reader never waits for the catalog lock.
            self.progress = dict(draft=item.get("draft", item["sha256"]), started=started, stage=stage,
                                 completed=completed, total=total,
                                 courses=len(records["courses"]) if records else None,
                                 sessions=len(records["sessions"]) if records else None)

        try:
            pdf = self.root / item["path"]
            report("Öppnar PDF-filen")
            pages = page_text(pdf, report)
            package = self.prepare_package(item, pdf, pages, report, base)
            report("Sparar granskningsförslag")
            self.save_package(path, package)
        finally:
            self.progress = None

    def change(self, request):
        with data_lock(self.folder):
            state = self.state()
            if state["revision"] != request.get("revision"):
                raise ValueError("Underlaget har ändrats. Ladda om sidan.")
            item, base, package = state["current"], state["catalog"], state["package"]
            if not item:
                raise ValueError("Inga dokument i kön.")
            path = self.package_path(item, base)
            action = request["action"]
            if action == "prepare" and not package:
                return self.prepare(item, base, path)
            elif not package:
                raise ValueError("Läs in dokumentet först.")
            elif action == "bulk":
                ids = set(request["ids"])
                allowed = {i["id"]: i for i in package["items"] if eligible(i)}
                if not ids or not ids <= allowed.keys():
                    raise ValueError("Urvalet innehåller poster som kräver enskild granskning.")
                for pid in ids:
                    entry = allowed[pid]
                    row = entry["candidate"]
                    if entry["kind"] == "sessions" and row.get("delar"):
                        row = {**row, **part_bounds(Session.model_validate(row).delar)}
                    entry["decision"] = {"action": "accept", "row": row, "marks": []}
            elif action == "finish":
                self.finish(base, item, package)
                return
            elif action in {"save", "advise"}:
                if action == "save" and request.get("groupParts"):
                    offer = next((o for o in state.get("partOffers", []) if o["id"] == request["id"]), None)
                    if not offer or request["decision"].get("action") != "accept" or not request["decision"].get("confirmed"):
                        raise ValueError("Granska och bekräfta de föreslagna kursdelarna.")
                    ids = offer.pop("group_ids")
                    package["items"] = [offer if p["id"] == ids[0] else p for p in package["items"]
                                        if p["id"] not in ids[1:]]
                entry = next((p for p in package["items"] if p["id"] == request["id"]), None)
                if not entry:
                    raise ValueError("Förslaget saknas.")
                kind = entry["kind"]
                if action == "advise":
                    Comparisons(base, package["items"]).compare(getattr(self, "cache_root", self.root), entry, request.get("target"))
                    classify_courses([entry], base)
                else:
                    decision = request["decision"]
                    if decision["action"] not in {"accept", "reject", "later", "keep"}:
                        raise ValueError("Okänt beslut.")
                    if decision["action"] == "keep":
                        target = decision.get("target")
                        if kind != "courses" or not any(c["canonical_kurskod"] == target for c in base["courses"]):
                            raise ValueError("Välj en befintlig kursplan att behålla.")
                        decision = dict(action="keep", target=target, marks=[])
                    if kind == "sessions" and decision["action"] != "reject":
                        row = decision["row"]
                        if row.get("raw_kurskod") != entry["candidate"]["raw_kurskod"]:
                            raise ValueError("Kod i källan är skrivskyddad. Ändra Kopplade kurskoder i stället.")
                        normalize_decision(kind, decision, base["courses"])
                        directory = review_directory(package["items"], base)
                        SessionLinks(directory).update(row)
                        for alias, owner in session_aliases(entry, decision).items():
                            if any(alias in (c.canonical_kurskod,*c.alternativa_kurskoder) and c.canonical_kurskod!=owner
                                   for c in directory):
                                raise ValueError("Koden används redan av en annan kurs.")
                    if decision["action"] == "accept":
                        if entry.get("part_match") and (not decision.get("confirmed") or
                                decision.get("target") != entry["part_match"]["ids"][0]):
                            raise ValueError("Bekräfta vilka kurstillfällen som ska slås ihop.")
                        if kind == "sessions" and (entry.get("part_match") or request.get("groupParts")):
                            if len(row["delar"]) < 2:
                                raise ValueError("Kontrollera att alla kursdelar finns kvar.")
                        if (entry.get("advice", {}).get("conflicting_fields") or
                                (entry.get("calendar") or {}).get("field")) and decision.get("confirmed") is not True:
                            raise ValueError("Granska motsägelserna och bekräfta vilka uppgifter som ska sparas.")
                        if kind == "courses":
                            normalize_decision(kind, decision, base["courses"])
                            course = decision["row"]
                            code = (decision.get("target") if not decision.get("promote") else None) or course["canonical_kurskod"]
                            course["kursgrupp"] = course_group(code, course["kursbenamning"], course["kursgrupp"])
                        row = decision["row"]
                        if not decision.get("marks") and row.get("review_note") == entry["candidate"]["review_note"]:
                            row["review_note"] = None
                        row["needs_human_review"] = bool(decision.get("marks") or row.get("review_note"))
                        record = MODELS[kind].model_validate(row)
                        fields = ["startdatum", "slutdatum", "sista_ansokningsdag"] if kind == "sessions" else [
                            "faststallande_datum", "katalogdatum"]
                        errors = []
                        if kind == "sessions" and record.delar:
                            for index, part in enumerate(record.delar, 1):
                                check_dates(part, f"Del {index}", ["startdatum", "slutdatum"], errors)
                            bounds = part_bounds(record.delar)
                            row.update(bounds)
                            record = record.model_copy(update=bounds)
                        check_dates(record, record.kursbenamning, fields, errors)
                        if errors:
                            raise ValueError("\n".join(errors))
                        if kind == "sessions" and record.startdatum:
                            row["ar"] = int(record.startdatum[:4])
                    entry["decision"] = decision
            else:
                raise ValueError("Okänd åtgärd.")
            if action in {"bulk","save"}:
                refresh_sessions(package["items"], base)
            self.save_package(path, package)
