"""Source units and conservative reuse of approved syllabus sections."""
import re
from collections import Counter

from scripts.catalog.common import file_hash, fingerprint, normalize_code
from scripts.importer.pdf_reader import syllabus_starts
from scripts.importer.schedule_tables import schedule_columns
from scripts.importer.syllabus_pages import syllabus_pages
from scripts.retrieval.search import Knowledge

# Only independent fields may be patched without reading the whole syllabus.
FIELDS = {"kursens syfte":"syfte", "kursens slutmål":"slutmal", "kursens delmål":"delmal",
          "kurslitteratur och övriga läromedel (obligatoriska)":"kurslitteratur",
          "genomförande skola":"genomforande_skola", "övrigt":"ovrigt",
          "kunskapskontroll och examinationsbestämmelser":"examination",
          "kursens innehåll och undervisningsformer":"innehall",
          "kursinnehåll och undervisningsformer":"innehall"}


def forms_from_pdf(path):
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(path) as pdf:
        return syllabus_pages(pdf)


def units(forms):
    """Stop at a gap (a non-form page), keeping the running chapter."""
    chapter = ""
    result = []
    previous = -1
    for page, text in forms.items():
        starts = list(syllabus_starts(text))
        if page != previous + 1:
            chapter = ""
        if not starts and result and page == previous + 1:
            result[-1]["text"] += "\n\n" + text
            result[-1]["end"] = page
        for n, (start, pos) in enumerate(starts):
            end = starts[n+1][0] if n+1 < len(starts) else len(text)
            part = text[start:end].strip()
            if part.startswith("# "):
                chapter = part.splitlines()[0]
            title = re.search(r"(?m)^## (.+)", part)
            header = text[pos:end].splitlines()
            if not title:
                continue
            if header[0].startswith("|") and len(header) > 2:
                code = header[2].split("|")[1] if header[2].startswith("|") else ""
            else:
                code = header[0].partition(":")[2]
            result.append(dict(text=part, code=normalize_code(code.strip()), title=title[1],
                               chapter=chapter, page=page, end=page))
        previous = page
    for u in result:
        body = u["text"].removeprefix(u["chapter"]).strip()
        sections = re.split(r"(?m)(?=^### )", body)
        u["sections"] = sections
        u["hashes"] = [fingerprint(" ".join(s.split())) for s in sections]
        u["digest"] = fingerprint([u["chapter"], u["hashes"]])
    return result


def schedule_rows(text):
    """Index each printed row with its table header and surrounding context."""
    context = ""
    header = ""
    for line in text.splitlines():
        if not line.startswith("|"):
            header = ""
            if line.strip():
                context = line
        elif schedule_columns([c.strip() for c in line.split("|")[1:-1]]):
            header = line
        elif header and not re.fullmatch(r"[ |:\-]+", line):
            yield dict(header=header, context=context, row=line,
                       digest=fingerprint([context, header, " ".join(line.split())]))


def eligible_row(item, current):
    decision = item["decision"]
    old = decision.get("row", {})
    return (decision["action"] == "accept" and not decision.get("marks")
            and current and current.get("aktiv") and current.get("har_kursplan")
            and not current.get("needs_human_review") and not current.get("review_note")
            and all(current.get(k) == v for k,v in old.items() if k != "kallor"))


def changes(old, new):
    if old["chapter"] != new["chapter"] or len(old["hashes"]) != len(new["hashes"]):
        return None
    changed = {}
    headings = [s.splitlines()[0].removeprefix("### ").casefold() for s in new["sections"]]
    for i, (a,b) in enumerate(zip(old["hashes"], new["hashes"])):
        if a == b:
            continue
        label = headings[i]
        key = FIELDS.get(label)
        lines = new["sections"][i].splitlines()
        if (not i or not key or headings.count(label) != 1 or key in changed
                or lines[0] != old["sections"][i].splitlines()[0] or not any(lines[1:])):
            return None
        changed[key] = new["sections"][i]
    return changed


def row_matches(line, row):
    """Only self-contained, dated, single-registration rows can be reused."""
    code = row.get("raw_kurskod")
    cells = [c.strip() for c in line.split("|")]
    return (bool(code) and code.isalnum() and code in cells and row.get("canonical_kurskoder") == [code]
            and row["kursbenamning"] in cells and row.get("region") in cells
            and row.get("startdatum") in cells and row.get("slutdatum") in cells
            and not any(row.get(k) for k in ("delar", "del_av_kurs", "malgrupp", "olosta_kurskoder",
                                              "needs_human_review", "review_note", "installd")))


def session_index(package, sessions):
    approved = []
    for item in package["items"]:
        d = item["decision"]
        if item["kind"] != "sessions" or d["action"] != "accept" or d.get("marks"):
            continue
        row = d["row"]
        key = d.get("target") or item["candidate"]["session_id"]
        current = sessions.get(key)
        if current and all(current.get(k) == v for k,v in row.items()
                           if k not in ("session_id", "kallor", "import_keys")):
            approved.append(current)
    for record in package.get("schedule_rows", []):
        hits = [r for r in approved if row_matches(record["row"], r)]
        if len(hits) == 1:
            yield record["digest"], hits[0]


class Plan:
    def __init__(self, folder, base, history, *, fresh=False):
        self.knowledge = Knowledge(folder, base, history)
        self.catalog = {r["canonical_kurskod"]:r for r in base["courses"]}
        self.prior = {}
        self.sessions = {r["session_id"]:r for r in base["sessions"]}
        self.rows = {}
        self.fresh = fresh
        for name, package in history:
            for record in package.get("schedule_rows", []):
                self.rows.pop(record["digest"], None)
            self.rows.update(session_index(package, self.sessions))
            source = package.get("units")
            if source is None:
                pdf = folder / "pdf" / package["sha256"] / name
                source = units(forms_from_pdf(pdf)) if pdf.is_file() and file_hash(pdf) == package["sha256"] else []
                for unit in source:
                    unit["reconstructed"] = True
            by_code = {u["code"]:u for u in source}
            counts = Counter(u["code"] for u in source)
            candidates = Counter(i["candidate"]["canonical_kurskod"] for i in package["items"] if i["kind"] == "courses")
            for item in package["items"]:
                if item["kind"] != "courses":
                    continue
                code = item["candidate"]["canonical_kurskod"]
                u = by_code.get(code)
                if item.get("reused") and item["decision"]["action"] == "keep" and item["decision"]["target"] == code:
                    continue
                self.prior.pop(code, None)
                if (u and counts[code] == candidates[code] == 1 and item.get("page") == u["page"]
                        and eligible_row(item, self.catalog.get(code))):
                    self.prior[code] = (name, u)

    def plan(self, text, forms):
        source = units(forms)
        counts = Counter(u["code"] for u in source)
        rows = list(schedule_rows(text))
        meta = dict(units=source, schedule_rows=rows, reuse={}, delta={}, saved_chars=0)
        remaining = []
        offset = 0
        for u in source:
            code = u["code"]
            start = text.find(u["text"], offset)
            if start < 0:
                continue
            end = start + len(u["text"])
            remaining.append(text[offset:start])
            offset = end
            old = self.prior.get(code)
            patch = None
            if (old and not self.fresh and counts[code] == 1 and code.isalnum()
                    and u["chapter"] and len(u["sections"]) > 1 and not list(schedule_rows(u["text"]))):
                patch = changes(old[1], u)
            if patch is None:
                remaining.append(u["text"])
                continue
            info = dict(document=old[0], page=old[1]["page"], digest=u["digest"], reconstructed=old[1].get("reconstructed", False))
            if not patch:
                meta["reuse"][code] = info
                # Preserve the heading for any following new course.
                if u["text"].startswith("# "):
                    remaining.append(u["chapter"])
                meta["saved_chars"] += len(u["text"])
            else:
                context = u["chapter"] + "\n\n" + u["sections"][0] + "\n\n".join(patch.values())
                if len(context) >= min(18000, len(u["text"])):
                    remaining.append(u["text"])
                    continue
                meta["delta"][code] = dict(info, fields=list(patch), context=context, full=u["text"])
                meta["saved_chars"] += len(u["text"]) - len(context)
        remaining.append(text[offset:])
        text = "".join(remaining)
        omit = set()
        meta["session_reuse"] = []
        for record in rows:
            row = self.rows.get(record["digest"])
            if (self.fresh or not row or text.count(record["row"]) != 1
                    or sum(row_matches(r["row"], row) for r in rows) != 1):
                continue
            omit.add(record["row"])
            meta["session_reuse"].append(row["session_id"])
            meta["saved_chars"] += len(record["row"])
        return "".join(l for l in text.splitlines(keepends=True) if l.strip() not in omit), meta

    def annotate(self, items, document):
        for item in items:
            if item["kind"] == "sessions":
                for key in document.get("session_reuse", []):
                    current = self.sessions[key]
                    if item["matches"] == [key] and all(
                            current.get(k) == v for k,v in item["candidate"].items()
                            if k not in ("session_id","kallor","import_keys")):
                        item["reuse_source"] = dict(document=", ".join(current["kallor"]), page=None)
                        if not (item["flags"].keys() - {"startdatum"}) and not item.get("calendar"):
                            item["reused"] = True
                            item["decision"] = dict(action="accept", target=key, row=dict(current), marks=[])
                continue
            code = item["candidate"]["canonical_kurskod"]
            if code in document.get("delta", {}):
                item["changed_sections"] = document["delta"][code]["fields"]
                item["flags"][item["changed_sections"][0]] = "Kontrollera ändrade avsnitt och återanvända värden."
            if code not in document.get("reuse", {}):
                continue
            item["reuse_source"] = document["reuse"][code]
            current = self.catalog[code]
            if item["reuse_source"]["reconstructed"]:
                item["flags"]["kursbenamning"] = "Identisk PDF-text. Kontrollera tidigare granskning utan sparat fingeravtryck."
            elif (item["matches"] == [code] and not item["flags"] and not item.get("repeated_in_document")
                    and all(current.get(k) == v for k,v in item["candidate"].items()
                            if k not in ("kallor", "alternativa_kurskoder"))):
                item["reused"] = True
                item["decision"] = dict(action="keep", target=code, marks=[])
            else:
                item["flags"]["kursbenamning"] = "Oförändrad källa men kopplingen behöver kontrolleras."
