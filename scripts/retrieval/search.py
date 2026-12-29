"""Local semantic index. Only the examples in the supplied baseline are searchable."""
import os
import re
import sqlite3
from contextlib import closing
from functools import lru_cache

from scripts.catalog.common import fingerprint
from scripts.catalog.session_links import name_key, title_key

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


@lru_cache(maxsize=1)
def encoder(model):
    from transformers import AutoModel, AutoTokenizer
    for offline in (True, False):
        try:
            tokenizer = AutoTokenizer.from_pretrained(model, local_files_only=offline)
            network = AutoModel.from_pretrained(model, use_safetensors=True, local_files_only=offline)
            return tokenizer, network.eval()
        except OSError:
            if not offline:
                raise


def embeddings(folder, texts):
    import numpy as np
    import torch

    model = os.getenv("HVKURS_EMBED_MODEL", MODEL)
    keys = [fingerprint([model, text]) for text in texts]
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "embeddings.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS vectors(id TEXT PRIMARY KEY, vec BLOB)")
        vectors = {}
        missing = {}
        for key, text in zip(keys, texts):
            row = db.execute("SELECT vec FROM vectors WHERE id=?", (key,)).fetchone()
            if row:
                vectors[key] = np.frombuffer(row[0], dtype="float32")
            else:
                missing[key] = text
        ids = list(missing)
        for start in range(0, len(ids), 24):
            tokenizer, network = encoder(model)
            batch = ids[start:start+24]
            data = tokenizer([missing[k] for k in batch], padding=True, truncation=True,
                             max_length=128, return_tensors="pt")
            with torch.inference_mode():
                mask = data.attention_mask.unsqueeze(-1)
                pooled = (network(**data).last_hidden_state * mask).sum(dim=1)
                values = torch.nn.functional.normalize(pooled.float(), dim=1).numpy()
            for key, vector in zip(batch, values):
                vectors[key] = vector
                db.execute("INSERT OR REPLACE INTO vectors VALUES(?,?)", (key, vector.tobytes()))
        return np.stack([vectors[k] for k in keys])


def periods(row):
    return [(p["startdatum"], p["slutdatum"]) for p in row.get("delar") or [row]
            if p.get("startdatum") and p.get("slutdatum")]


def period_matches(row, sessions):
    """Retrieve a whole registration even when only one boundary agrees."""
    hits = []
    for old in sessions:
        if not (old.get("delar") or row.get("delar")) or old["region"].casefold() != row["region"].casefold():
            continue
        if not set(old["canonical_kurskoder"]).intersection(row["canonical_kurskoder"]):
            continue
        if any(old.get(k) and row.get(k) and name_key(old[k]) not in name_key(row[k])
               and name_key(row[k]) not in name_key(old[k]) for k in ("ort", "malgrupp")):
            continue
        score = max((int(a == c) + int(b == d) for a,b in periods(row)
                     for c,d in periods(old)), default=0)
        if score:
            hits.append((score, old["session_id"]))
    return [k for _,k in sorted(hits, reverse=True)[:4]]


def description(row):
    return " ".join(str(row.get(k) or "") for k in
                    ("kursbenamning", "kursgrupp", "malgrupp", "syfte", "innehall"))[:750]


def terms(title):
    return set(re.findall(r"\w{4,}", title_key(title)))


class Knowledge:
    def __init__(self, folder, base, history):
        self.folder = folder
        self.examples = []
        self.status = "Ingen tidigare katalog" if not base["courses"] and not history else "Ingen sökning behövdes"
        for name, package in history:
            observations = {obs["id"]: obs for obs in package.get("observations", [])}
            for item in package["items"]:
                decision = item["decision"]
                source = item["candidate"]
                evidence = [observations[k] for k in item.get("observations", []) if k in observations]
                original = evidence[0]["raw"] if len(evidence) == 1 else source
                final = decision.get("row") or source
                code = decision.get("target") or final.get("session_id") or final["canonical_kurskod"]
                self.examples.append(dict(key=code, kind=item["kind"], title=source["kursbenamning"],
                    text=description(original), action=decision["action"], document=name,
                    page=item.get("page"), excerpt=(item.get("excerpt") or "")[:220],
                    changes=[k for k in final if source.get(k) != final[k]][:10],
                    corrections={k:final.get(k) for k in ("kursbenamning", "canonical_kurskod",
                        "canonical_kurskoder", "kursgrupp", "startdatum", "slutdatum", "malgrupp")
                        if final.get(k) != source.get(k) and decision["action"] == "accept"},
                    result=final["kursbenamning"] if decision["action"] == "accept" else None))
        for row in base["courses"]:
            self.examples.append(dict(key=row["canonical_kurskod"], kind="courses",
                title=row["kursbenamning"], text=description(row), action="catalog"))

    def search(self, queries):
        if not self.examples or not queries:
            return [[] for _ in queries]
        texts = [e["text"] for e in self.examples]
        try:
            if os.getenv("HVKURS_EMBED_MODEL") == "off":
                raise ValueError("disabled")
            matrix = embeddings(self.folder, texts + [q[1] for q in queries])
            scores = matrix[len(texts):] @ matrix[:len(texts)].T
            self.status = "Lokal semantisk sökning"
        except (ImportError, OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            self.status = f"Enbart textsökning ({type(exc).__name__})"
            scores = [[0] * len(texts)] * len(queries)
        results = []
        for (kind, query, key), values in zip(queries, scores):
            ranked = []
            query_key = name_key(query)
            for i, (entry, score) in enumerate(zip(self.examples, values)):
                if entry["kind"] != kind:
                    continue
                exact = bool(key and key == entry["key"])
                title = name_key(entry["title"])
                similar = bool(title and title in query_key)
                if exact or similar or score >= 0.78:
                    ranked.append((exact, similar, float(score), i))
            results.append([dict({k:v for k,v in self.examples[i].items() if k != "text"},
                                 similarity=round(score, 3))
                            for _,_,score,i in sorted(ranked, reverse=True)[:3]])
        return results

    def attach(self, items, base):
        pending = [i for i in items if not i.get("reused")]
        queries = [(i["kind"], description(i["candidate"]), i["candidate"]["canonical_kurskod"])
                   for i in pending]
        catalog = {c["canonical_kurskod"] for c in base["courses"]}
        for item, examples in zip(pending, self.search(queries)):
            item["examples"] = examples
            if item["kind"] != "courses":
                continue
            row = item["candidate"]
            for e in examples:
                if e["key"] not in catalog or e["action"] not in ("accept","catalog"):
                    continue
                if re.findall(r"\d+", row["kursbenamning"]) != re.findall(r"\d+", e["title"]):
                    continue
                # A useful worked example need not be the same course.
                if e["similarity"] < 0.94 and not terms(row["kursbenamning"]) & terms(e["title"]):
                    continue
                if e["key"] not in item["retrieved"] and len(item["retrieved"]) < 5:
                    item["retrieved"].append(e["key"])
            if not item["matches"] and item["retrieved"]:
                item["matches"] = item["retrieved"][:]
                item["flags"]["kursbenamning"] = "Möjlig träff i tidigare katalog. Kontrollera identiteten."
