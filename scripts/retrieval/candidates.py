"""Find candidate courses and registrations before asking for AI comparison."""
import re
import sqlite3
from contextlib import closing
from difflib import SequenceMatcher

from scripts.catalog.session_links import name_key, title_key
from scripts.retrieval.search import period_matches


def schedule_alternatives(row, existing):
    """Same place in the calendar and a near-identical title warrant a comparison only."""
    if not row.get("startdatum") or not row.get("slutdatum"):
        return []
    title = name_key(row["kursbenamning"])
    result = []
    for old in existing:
        if any(old[k] != row[k] for k in ("startdatum", "slutdatum")):
            continue
        if old["region"].casefold() != row["region"].casefold():
            continue
        if any(old.get(k) and row.get(k) and old[k].casefold()!=row[k].casefold() for k in ("malgrupp","ort")):
            continue
        other = name_key(old["kursbenamning"])
        if not title or re.findall(r"\d+",title) != re.findall(r"\d+",other):
            continue
        if SequenceMatcher(None,title,other).ratio() >= 0.92:
            result.append(old["session_id"])
    return result


def shortlist(items, base):
    """Exact codes and reviewed aliases first. Fuzzy results never authorize a merge."""
    courses = base["courses"]
    keys = [name_key(c["kursbenamning"]) for c in courses]
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            db.execute("CREATE VIRTUAL TABLE names USING fts5(title, tokenize='unicode61 remove_diacritics 0')")
            db.executemany("INSERT INTO names(rowid,title) VALUES(?,?)",
                           [(i,title_key(c["kursbenamning"])) for i,c in enumerate(courses,1)])
            fts = True
        except sqlite3.OperationalError:
            fts = False
        for item in items:
            row = item["candidate"]
            name = row["kursbenamning"]
            tokens = re.findall(r"\w+", title_key(name))
            hits = set()
            if tokens and fts:
                query = " OR ".join('"' + t + '"' for t in tokens[:12])
                hits = {r[0] for r in db.execute("SELECT rowid FROM names WHERE names MATCH ? ORDER BY rank LIMIT 8",
                                                (query,))}
            codes = {row["canonical_kurskod"], *(row.get("canonical_kurskoder") or []),
                     *(row.get("olosta_kurskoder") or [])} - {""}
            ranked = []
            key = name_key(name)
            for i, c in enumerate(courses, 1):
                code = c["canonical_kurskod"]
                if codes.intersection([code, *c["alternativa_kurskoder"]]):
                    score = 2
                else:
                    other = keys[i-1]
                    if re.findall(r"\d+", key) != re.findall(r"\d+", other):
                        continue
                    score = SequenceMatcher(None, key, other).ratio()
                    if score < (0.75 if i in hits else 0.88):
                        continue
                ranked.append((score,code))
            item["retrieved"] = [code for _, code in sorted(ranked, reverse=True)[:5]]
            if item["kind"] == "sessions" and not item["matches"] and not item.get("part_match"):
                peers = period_matches(row, base["sessions"]) or schedule_alternatives(row, base["sessions"])
                if peers:
                    item["schedule_alternatives"] = peers
                    item["matches"] = peers
                    item["flags"]["startdatum"] = "Möjligt befintligt tillfälle. Kontrollera datum, alla delperioder och målgrupp."
            if item["kind"] == "courses" and not item["matches"] and ranked:
                item["matches"] = item["retrieved"][:]
                item["flags"]["canonical_kurskod"] = "Liknande tidigare kurs. Kontrollera identiteten."
