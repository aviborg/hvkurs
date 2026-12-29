"""Resolve course references against the catalog and explicit reviewer edits."""
import re
from copy import deepcopy
from collections import defaultdict
from difflib import SequenceMatcher

from scripts.catalog.common import course_codes, normalize_code
from scripts.catalog.rules import wording
from scripts.catalog.session_links import name_key, title_key

REQUIRED = "forkunskapskrav_strukturerad"
PROGRESSION = "ger_behorighet_till"


def compact(text):
    return re.sub(r"[\W_]", "", text.casefold())


def level(name):
    # Keep numbered parts and distinguishing short designations, including GK and FK.
    tokens = re.findall(r"\d+|[^\W\d_]+", name.casefold())
    return tuple(t for t in tokens if t.isdigit() or len(t) <= 2 or t in {
        "grundkurs", "fortsättningskurs", "baskurs", "grund", "avancerad", "bas",
        "basförmåga", "spetsförmåga", "tilläggsförmåga", "huvudinstruktör"
    })


def course_matches(row, courses):
    code = normalize_code(row["canonical_kurskod"])
    name = title_key(row["kursbenamning"])
    matches = []
    for c in courses:
        if "|" in code or "|" in c.canonical_kurskod:
            if "|" in code and "|" in c.canonical_kurskod and set(course_codes(code)) == set(course_codes(c.canonical_kurskod)):
                matches.append((2, c.canonical_kurskod))
            continue
        other = title_key(c.kursbenamning)
        if name == other:
            score = 3
        elif code and code in (c.canonical_kurskod, *c.alternativa_kurskoder):
            score = 2
        elif level(name) != level(other):
            continue
        else:
            score = SequenceMatcher(None, compact(name), compact(other)).ratio()
            # A shared abbreviation can disambiguate a longer, slightly revised title.
            abbrev = re.search(r"\((\w{3,})\)\s*$", name)
            if abbrev and c.kursbenamning.casefold().endswith(abbrev[0].strip().casefold()) and score >= 0.8:
                score = max(score, 0.88)
        if score >= 0.88:
            matches.append((score, c.canonical_kurskod))
    return [key for _, key in sorted(matches, reverse=True)[:5]]


def refs(row, field):
    if field == PROGRESSION:
        return row[field]
    return [r for g in row[field]["kurser"] for r in g["alternativ"]]


def ref_code(ref):
    return normalize_code(ref.get("kurskod") or ref.get("canonical_kurskod", ""))


def title_edit(item):
    decision = item.get("decision", {})
    if item["kind"] != "courses" or decision.get("action") != "accept":
        return None
    before, after = item["candidate"], decision["row"]
    code = decision.get("target") or after["canonical_kurskod"]
    if code == before["canonical_kurskod"] and before["kursbenamning"] != after["kursbenamning"]:
        return ("title:" + code + ":" + compact(before["kursbenamning"]), after["kursbenamning"])


def abbreviated_course(name, full):
    """Match two shortened compound stems followed by kurs/kursen, without guessing levels."""
    short = re.fullmatch(r"([a-zåäö]{7,})kurs(?:en)?", compact(name))
    long = re.fullmatch(r"([a-zåäö]+)kurs(?:en)?", compact(full))
    if not short or not long:
        return False
    stem = short[1]
    return any(long[1].startswith(stem[:n]) and long[1].find(stem[n:], n) >= n
               for n in range(3, len(stem)-2))


def learn_edits(items, previous, courses=()):
    """Learn only unambiguous replacements, never infer edits by array position."""
    memory = {key: list(values) for key, values in previous.items()}

    def remember(key, value):
        values = memory.setdefault(key, [])
        if value not in values:
            values.append(value)

    labels = {c["canonical_kurskod"]: name_key(c["kursbenamning"]) for c in courses}
    for item in items:
        decision = item.get("decision", {})
        if decision.get("action") == "keep" and item["kind"] == "courses":
            remember("keep:" + compact(item["candidate"]["kursbenamning"]), decision["target"])
            continue
        if item["kind"] == "sessions" and decision.get("action") == "accept":
            before, after = item["candidate"], decision["row"]
            links = after.get("canonical_kurskoder", [])
            if len(links) == 1 and not after.get("olosta_kurskoder") and not before.get("raw_kurskod"):
                remember("session:" + name_key(before["kursbenamning"]), links[0])
            continue
        if item["kind"] != "courses" or decision.get("action") != "accept":
            continue
        before, after = item["candidate"], decision["row"]
        if edit := title_edit(item):
            remember(*edit)
        code = decision.get("target") or after["canonical_kurskod"]
        original = before["canonical_kurskod"]
        if original and original != code and "|" not in code and "|" not in original:
            remember("code:" + normalize_code(original), code)
        if before["kursgrupp"] != after["kursgrupp"]:
            remember("group:" + code, after["kursgrupp"])
        for field in (REQUIRED, PROGRESSION):
            old, new = refs(before, field), refs(after, field)
            if len(old) != len(new):
                continue
            removed = [r for r in old if r not in new]
            added = [r for r in new if r not in old]
            if len(removed) > 1:
                # Resolve independent anchors first. Reordering AND/OR groups is not
                # evidence that the references at the same positions correspond.
                for ref in list(removed):
                    name = ref.get("kursbenamning", "")
                    if not name or ref_code(ref):
                        continue
                    known = memory.get("name:" + compact(name), [])
                    matches = [r for r in added if ref_code(r) and
                               (labels.get(ref_code(r)) == name_key(name) or known == [ref_code(r)])]
                    if len(matches) == 1:
                        remember("name:" + compact(name), ref_code(matches[0]))
                        removed.remove(ref)
                        added.remove(matches[0])
            if len(removed) == len(added) == 1:
                name = removed[0].get("kursbenamning", "")
                new_code = ref_code(added[0])
                if name and new_code and not ref_code(removed[0]):
                    remember("name:" + compact(name), new_code)
    return memory


class Directory:
    def __init__(self, courses, memory):
        self.by_name = defaultdict(set)
        self.by_code = defaultdict(set)
        self.series = {}
        self.components = defaultdict(set)
        self.memory = memory
        for c in courses:
            code = c.canonical_kurskod
            if not code or (not c.raw_kurskoder and compact(code) == compact(c.kursbenamning)):
                continue
            self.by_name[compact(c.kursbenamning)].add(code)
            numbered = re.fullmatch(r"(.+?)\s+(\d{1,2})", c.kursbenamning.strip())
            if numbered and "|" not in code and not re.search(r"\d\s*(?:\+|och|[-–])$", numbered[1]):
                self.series.setdefault(code, (numbered[1], numbered[2]))
            if "|" in code or len(c.raw_kurskoder) > 1:
                parts = course_codes(code) if "|" in code else c.raw_kurskoder
                for part in [code, *parts]:
                    self.components[normalize_code(part)].add(c.kursbenamning)
            for alias in (code, *c.alternativa_kurskoder):
                self.by_code[normalize_code(alias)].add(code)
        for key, codes in memory.items():
            kind, _, value = key.partition(":")
            if kind in {"name", "code"} and len(codes) == 1:
                index = self.by_name if kind == "name" else self.by_code
                index[value].update(c for c in codes if c in self.by_code)
        self.levels = []
        for code, (stem, number) in self.series.items():
            labels = {stem}
            for key, owners in self.by_name.items():
                if owners == {code} and key.endswith(number) and key != compact(stem + number):
                    labels.add(key[:-len(number)])
            if self.by_name[compact(stem + number)] == {code}:
                label = "|".join(re.escape(s) for s in sorted(labels) if s)
                self.levels.append((code, stem, number, rf"(?<!\w)(?:{label})\s*{number}(?!\w)"))

    def numbered_prerequisite(self, row):
        """Repair an extracted level range. Return None if the range needs review."""
        requirements = row[REQUIRED]
        groups = requirements["kurser"]
        raw = requirements.get("raw_text") or ""
        if len(groups) != 1 or groups[0]["typ"] != "AND" or len(groups[0]["alternativ"]) != 1:
            return False
        ref = groups[0]["alternativ"][0]
        code = ref_code(ref)
        if not raw or (code and code.casefold() in raw.casefold()):
            return False
        found = set()
        names = self.components.get(code, set()) | {ref.get("kursbenamning", "")}
        for first, stem, level_no, prefix in self.levels:
            match = re.search(prefix + r"(?:\s*([-–—+]|och)\s*(\d{1,2})(?!\w))?", raw, re.I)
            if not match:
                continue
            if re.match(r"\s*(?:eller\b|alternativt\b|alt\b|/)", raw[match.end():], re.I):
                return False
            if code != first and not any(re.search(prefix, name, re.I) for name in names):
                continue
            if code in self.by_code and first not in self.by_code[code] and code not in self.components:
                continue
            if not match[2]:
                found.add((first,))
                continue
            start, end = int(level_no), int(match[2])
            if end <= start or re.match(r"\s*[-–—+/]\s*\d", raw[match.end():]):
                return None
            levels = [start, end] if match[1].casefold() in ("+", "och") else range(start, end + 1)
            choices = [self.by_name.get(compact(stem + str(n)), set()) for n in levels]
            if any(len(c) != 1 for c in choices):
                return None
            found.add(tuple(next(iter(c)) for c in choices))
        if len(found) > 1:
            return None
        if not found:
            return False
        replacement = [{"kurskod": c} for c in next(iter(found))]
        if replacement == groups[0]["alternativ"]:
            return False
        groups[0]["alternativ"] = replacement
        return True

    def resolve(self, row, reviewed=None):
        uncertain = set()
        if reviewed and not reviewed.get("needs_human_review"):
            # Identical source requirements can yield different AI groupings. Prefer
            # the reviewed interpretation unless the source supplies a new code.
            raw = row[REQUIRED].get("raw_text")
            previous = reviewed[REQUIRED]
            old_codes = {ref_code(r) for r in refs(reviewed, REQUIRED)}
            if (raw and wording(raw) and wording(raw) == wording(previous.get("raw_text"))
                    and (previous["kurser"] or previous["ovriga_krav"])
                    and all((not ref_code(r) or ref_code(r) in old_codes)
                            and not (self.by_name.get(compact(r.get("kursbenamning", "")), set()) - old_codes)
                            for r in refs(row, REQUIRED))):
                row[REQUIRED] = deepcopy(previous)
        for field in (REQUIRED, PROGRESSION):
            prior_codes = {ref_code(r) for r in refs(reviewed, field) if ref_code(r)} if reviewed else set()
            for ref in refs(row, field):
                code = ref_code(ref)
                name = ref.get("kursbenamning", "").strip()
                by_name = self.by_name.get(compact(name), set())
                by_code = self.by_code.get(code, set())
                if name and (code in {"UNKNOWN_CODE", "-"} or (compact(code) == compact(name) and not by_code)):
                    code = ""
                if (not code and name and not by_name and prior_codes
                        and not self.memory.get("name:" + compact(name))):
                    possible = {owner for full, owners in self.by_name.items()
                                if abbreviated_course(name, full) for owner in owners}
                    if len(possible) == 1 and possible <= prior_codes:
                        by_name = possible
                # Never replace an explicit conflicting code based on the name alone.
                choices = by_code if code else by_name
                resolved = len(choices) == 1 and (not by_name or not code or choices == by_name)
                ref.pop("canonical_kurskod", None)
                ref.pop("kurskod", None)
                ref.pop("kursbenamning", None)
                if resolved:
                    ref["kurskod"] = next(iter(choices))
                else:
                    if code:
                        ref["kurskod"] = code
                    if name:
                        ref["kursbenamning"] = name
                    uncertain.add(field)
            if reviewed and not reviewed.get("needs_human_review") and wording(row[field]) == wording(reviewed[field]):
                if all(not ref_code(ref) or (not ref.get("kursbenamning") and len(self.by_code.get(ref_code(ref), ())) == 1)
                       for ref in refs(row, field)):
                    uncertain.discard(field)
        return uncertain

    def relevant(self, row):
        keys = {"code:" + normalize_code(row.get("raw_kurskod") or row["canonical_kurskod"]),
                "group:" + row["canonical_kurskod"], "name:" + compact(row["kursbenamning"])}
        keys.update("code:" + normalize_code(raw) for raw in row.get("raw_kurskoder", []))
        keys.add("keep:" + compact(row["kursbenamning"]))
        keys.add("session:" + name_key(row["kursbenamning"]))
        if REQUIRED in row:
            for field in (REQUIRED, PROGRESSION):
                for ref in refs(row, field):
                    keys.add("name:" + compact(ref.get("kursbenamning", "")))
                    keys.update(k for k, values in self.memory.items() if ref_code(ref) in values)
        return {key: self.memory[key] for key in sorted(keys) if key in self.memory}
