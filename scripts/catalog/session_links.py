"""Separate verified session links from codes waiting for a syllabus."""
import re
from collections import defaultdict

from scripts.catalog.audiences import audience_codes
from scripts.catalog.common import course_codes, normalize_code
from scripts.catalog.models import Course
from scripts.catalog.rules import course_group


TITLE_INSTRUCTIONS = """
Skriv vanliga ord i kursnamn med svensk meningsversalisering. Bevara däremot
förkortningar, egennamn och beteckningar med källans stora och små bokstäver.
Ett namn kan bestå helt av en förkortning och en beteckning, t.ex. FFU N8.
Gör inte om en sådan förkortning till ett ord med bara stor begynnelsebokstav.
Behåll också bindestreck och versaler i sammansatta förkortningar som GU-F.
Efter GK, FK och IK kan även en förkortning med fyra bokstäver och vokaler
stå i versaler. Behåll källans versaler också när ett delnummer följer.
"""


def short_initialism(token):
    # In all-cap headings, preserve unfamiliar initials as well as known acronyms.
    return (token.isalpha() and token.isupper() and (2 <= len(token) <= 3 or
            len(token) == 4 and not re.search("[AEIOUYÅÄÖ]", token))
            and token not in {"AV", "EN", "ETT", "NY", "NYA", "DEL", "OCH", "FÖR", "MED",
                              "PÅ", "ATT", "UR", "TOM", "VID", "OM"})


def course_designation(name):
    """A course type followed by a short subject acronym, possibly with a part label."""
    match = re.match(r"^(GK|FK|IK)\s+([A-ZÅÄÖ]{2,4})(?=$|\s+\(?del\s*\d)", name, re.I)
    if not match or match[2].upper() in {"KURS", "DEL", "FÖR", "MED", "OCH"}:
        return None
    return match[0].upper() + name[match.end():]


def printed_abbreviation(name, excerpt):
    """Recover a short designation from the PDF when extraction changed its case."""
    words = name.split()
    if not words or not short_initialism(words[0].upper()):
        return name
    if not all(re.fullmatch(r"[A-Za-zÅÄÖåäö]*\d+\w*", word) for word in words[1:]):
        return name
    printed = " ".join(words).upper()
    return printed if re.search(r"(?<!\w)" + re.escape(printed) + r"(?!\w)", excerpt) else name


def printed_code(value):
    """Strong format hint. Older codes can still match the catalog exactly."""
    return bool(value and len(value) == 12 and value.isalnum() and any(c.isdigit() for c in value))


def schedule_courses(courses, sessions, headings=None):
    """Create only unambiguous single-code entries from accepted schedule rows."""
    known = {key for course in courses for key in
             (course.canonical_kurskod, *course.alternativa_kurskoder)}
    grouped = defaultdict(list)
    groups = defaultdict(set)
    audiences = {}
    for row in sessions:
        codes = row["canonical_kurskoder"] + row.get("olosta_kurskoder", [])
        if len(codes) != 1:
            continue
        code = normalize_code(codes[0])
        audience = audience_codes(row.get("raw_kurskod")).get(code)
        if audience and audience == row.get("malgrupp"):
            audiences[code] = audience
        # Older printed identifiers can have eleven characters.
        if code in known or (code not in audiences and (
                not re.fullmatch(r"[A-ZÅÄÖ]{3}[A-ZÅÄÖ0-9]{8,9}", code) or not any(c.isdigit() for c in code))):
            continue
        name = row["kursbenamning"].strip()
        short = re.fullmatch(r"(.+?)\s+\(([^()]+)\)", name)
        if short and len(short[2]) < len(short[1]) and not any(c.isdigit() for c in short[2]):
            initials = re.findall(r"\b[A-ZÅÄÖ]", short[2])
            if len(initials) >= 2:
                name = short[1]
        if not name or normalize_code(name) == code:
            continue
        raw = row.get("raw_kurskod")
        grouped[code].append((name, raw if raw and normalize_code(raw) == code else None, row["kallor"]))
        if headings and (heading := headings.get(row["session_id"])):
            groups[code].add(heading)
    additions = []
    for code, candidates in grouped.items():
        name, _, _ = max(candidates, key=lambda x: (bool(x[1]), len(x[0])))
        if code not in audiences and matching_titles(name, courses + additions):
            continue
        group = next(iter(groups[code])) if len(groups[code]) == 1 else "Övrigt"
        additions.append(Course(
            canonical_kurskod=code, kursbenamning=course_title(name), kursgrupp=course_group(code,name,group),
            har_kursplan=False, raw_kurskoder=[code] if code in audiences else sorted({raw for _, raw, _ in candidates if raw}),
            befattningstaggar=[audiences[code]] if code in audiences else [],
            kallor=sorted({source for _, _, files in candidates for source in files}),
        ))
    return additions


def expanded(name):
    words = {"ik":"instruktörskurs", "gk":"grundkurs", "fk":"fortsättningskurs"}
    return re.sub(r"\b(ik|gk|fk)(?=\b|\d)\s*", lambda m: words[m[1]]+" ", name.casefold()).strip()


def title_key(name):
    """Ignore a trailing short abbreviation, but keep the level and specialization."""
    name = " ".join(name.split())
    match = re.fullmatch(r"(.+?)\s+\(([A-ZÅÄÖ]{2,6})\s*(\d{0,2})\)", name)
    if match:
        title, letters, number = match.groups()
        level = re.search(r"\b(\d+)$", title)
        if (number and level and number == level[1]) or (
            not number and not level and "".join(word[0] for word in title.split()).upper() == letters
        ):
            name = title
    return expanded(name)


def name_key(name):
    # Keep separate numeric levels distinct from a single multi-digit level.
    text = re.sub(r"(?<=\d)[\W_]+(?=\d)", " och ", title_key(name))
    return re.sub(r"[\W_]", "", text)


def title_score(name, full):
    """Rank schedule labels without dropping level or specialist qualifiers."""
    key, other = name_key(name), name_key(full)
    if not key or not other:
        return 0
    if key == other:
        return 4
    aliases = re.findall(r"\(([^()]+)\)|,\s*([^,]+)$", full)
    if any(key == name_key(a or b) and len(key) >= 3 for a, b in aliases):
        return 3
    stem = re.sub(r"\s*\([^()]*\)\s*$", "", full)
    if key == name_key(stem) and not re.search(r"\d", full[len(stem):]):
        return 3
    if re.match(r"^gk\s+", name, re.I) and name_key(name[3:]) == name_key(stem):
        return 2
    left = re.findall(r"\w+", title_key(name))
    right = re.findall(r"\w+", title_key(stem))
    if re.findall(r"\d+", key) != re.findall(r"\d+", other):
        return 0
    if len(left) >= 2 and len(right) >= len(left) and len(key) >= 8:
        if right[:len(left)] == left and not set(right[len(left):]) & {"bas", "avancerad", "tillägg"}:
            return 2
        if len(left) == len(right) and left[:-2] == right[:-2] and len(left[-1]) >= 4:
            if left[-2].removesuffix("t") == right[-2] and right[-1].startswith(left[-1]):
                return 1
    return 0


def matching_titles(name, courses):
    full = " ".join(name.casefold().split())
    exact = {c.canonical_kurskod for c in courses if c.canonical_kurskod
             and " ".join(c.kursbenamning.casefold().split()) == full}
    if exact:
        return exact
    ranked = [(title_score(name, c.kursbenamning), c.canonical_kurskod) for c in courses if c.canonical_kurskod]
    best = max((score for score, _ in ranked), default=0)
    return {code for score, code in ranked if score == best and score >= 3}


LEVELS = re.compile(r"(.+?)\s*(\d{1,2})\s*(?:\+|och|&)\s*(\d{1,2})", re.I)


def combined_aliases(name, raw_codes, courses):
    """Pair two distinct levels by unique titles and GK/FK markers, never by row order."""
    levels = LEVELS.fullmatch(name.strip())
    if not levels or len(raw_codes) != 2 or len(set(raw_codes)) != 2:
        return {}
    stem, first, second = levels.groups()
    if first == second or not all(printed_code(code) for code in raw_codes):
        return {}
    targets = {}
    for level in (first, second):
        matches = matching_titles(f"{stem} {level}", courses)
        if len(matches) != 1:
            return {}
        target = next(iter(matches))
        marker = target[3:5]
        if not printed_code(target) or marker not in {"GK", "FK"} or marker in targets:
            return {}
        targets[marker] = target
    owners = SessionLinks(courses).owners
    pairs = {}
    for alias in raw_codes:
        target = targets.get(alias[3:5])
        if not target or target in pairs.values() or (alias in owners and owners[alias] != {target}):
            return {}
        pairs[alias] = target
    return {alias: target for alias, target in pairs.items() if alias not in owners}


def course_title(name, preferred=None):
    """Use reviewed spelling for equivalent titles and sentence case for printed capitals."""
    name = " ".join(name.split())
    if preferred and name.casefold() == " ".join(preferred.split()).casefold():
        # A previously sentence-cased abbreviation must not override the source.
        name = printed_abbreviation(preferred, name)
    if designation := course_designation(name):
        return designation
    name = re.sub(r"^(gk|ik|fk)\b", lambda m: m[0].upper(), name, flags=re.I)
    name = re.sub(r"\b[A-ZÅÄÖ]{2,3}-[a-zåäö]\b", lambda m: m[0].upper(), name)
    heading = re.sub(r"\([^()]*\)", "", name).strip()
    if not heading.isupper():
        return name

    def word(match):
        token = match[0]
        if token.startswith("(") or "-" in token or any(c.isdigit() for c in token):
            return token
        if token in {"HV", "HVSS"}:
            return {"HV": "Hv", "HVSS": "HvSS"}[token]
        if short_initialism(token) or token in {"SERE", "HALVAR", "ODEN"}:
            return token
        return token.capitalize() if match.start() == 0 else token.lower()

    return re.sub(r"\([^()]*\)|\b[A-ZÅÄÖ]{2,4}-[A-ZÅÄÖ]{1,4}\b|\w+", word, name)


class SessionLinks:
    def __init__(self, courses):
        self.owners = defaultdict(set)
        self.combinations = set()
        for course in courses:
            code = course.canonical_kurskod
            if "|" in code:
                self.combinations.add(frozenset(course_codes(code)))
            elif code:
                for alias in (code, *course.alternativa_kurskoder):
                    self.owners[normalize_code(alias)].add(code)

    def split(self, codes):
        """Resolve only exact, unique codes or approved aliases. Keep unknown codes private."""
        resolved = []
        for value in codes:
            code = normalize_code(value)
            # Older review forms could store a picker label instead of its code.
            if " · " in value:
                suffix = normalize_code(value.rsplit(" · ", 1)[1])
                if len(self.owners.get(suffix, ())) == 1:
                    code = suffix
            owners = self.owners.get(code, ())
            resolved.append(next(iter(owners)) if len(owners) == 1 else code)
        resolved = list(dict.fromkeys(resolved))
        if frozenset(resolved) in self.combinations:
            return resolved, []
        linked, pending = [], []
        for code in resolved:
            if len(self.owners.get(code, ())) == 1:
                linked.append(code)
            else:
                pending.append(code)
        return linked, pending

    def update(self, row):
        codes = row["canonical_kurskoder"] + row.get("olosta_kurskoder", [])
        linked, pending = self.split(codes)
        row["canonical_kurskoder"] = linked
        row["canonical_kurskod"] = next(iter(linked), "")
        if pending:
            row["olosta_kurskoder"] = pending
        else:
            row.pop("olosta_kurskoder", None)
