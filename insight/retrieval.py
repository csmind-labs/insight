"""Hybrid document search: BM25 and vectors, fused, then reranked.

Access rules are applied before scoring. Filtering afterwards would let hidden
documents push visible ones out of the candidate list and leak that they exist.
"""
import json
import re
import threading
from bisect import bisect_left
from dataclasses import dataclass, field

import numpy as np

from insight import access, models

CANDIDATES = 20
RRF_K = 60
# A passage is dropped only when both models find it irrelevant. The reranker alone
# scores some correct paraphrases near zero ("markdown" for "discount").
MIN_RELEVANCE, MIN_SIMILARITY = 0.01, 0.35
MODES = ("bm25", "dense", "hybrid", "rerank")
STOP = set("a an and are as at be by did do does for from had has have how in is it of on or our the to was we were what "
           "when which who why with about across me tell show".split())


@dataclass
class Index:
    ids: list
    rows: list
    vectors: np.ndarray
    masks: dict = field(default_factory=dict)      # which rows each kind of reader may see


_cache, _lock = {}, threading.Lock()


def index(path):
    """Chunks and vectors of one snapshot, kept while it is current."""
    with _lock:
        if str(path) not in _cache:
            db = access.trusted(path)
            records = db.execute("""SELECT c.chunk_id, c.doc_id, d.title, d.type, d.region, d.effective_date, d.superseded, d.roles,
                c.section, c.page, c.text, c.vector FROM chunks c JOIN documents d USING(doc_id) ORDER BY 1""").fetchall()
            db.close()
            names = ("chunk_id", "doc_id", "title", "type", "region", "date", "superseded", "roles", "section", "page", "text")
            rows = [dict(zip(names, r[:-1])) for r in records]
            for row in rows:
                row["roles"] = set(json.loads(row["roles"]))
            vectors = np.array([np.frombuffer(r[-1], np.float32) for r in records]).reshape(len(records), -1 if records else 0)
            _cache.clear()
            _cache[str(path)] = Index([r["chunk_id"] for r in rows], rows, vectors)
        return _cache[str(path)]


def visible(row, who, superseded):
    return (bool(row["roles"] & who.document_roles) and (row["region"] == "ALL" or row["region"] in who.regions)
            and (superseded or not row["superseded"]))


def mask(data, who, superseded):
    key = (who.role, who.regions, superseded)
    if key not in data.masks:
        data.masks[key] = np.array([visible(row, who, superseded) for row in data.rows], bool)
    return data.masks[key]


def words(path, who):
    """Every word in the documents this person may read. Used to recognise names."""
    text = " ".join(f"{r['title']} {r['section']} {r['text']}" for r in index(path).rows if visible(r, who, True))
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def terms(query):
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOP]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def search(path, query, who, limit=5, mode="rerank", superseded=False):
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    data = index(path)
    allowed = mask(data, who, superseded)
    if not allowed.any():
        return []
    lexical, dense, similarity = [], [], {}
    if mode != "dense" and terms(query):
        db = access.trusted(path)
        # One JSON parameter: a list of "?" passes SQLite's variable limit in a large library.
        some, test = (allowed, "IN") if allowed.sum() * 2 < len(allowed) else (~allowed, "NOT IN")
        found = db.execute(f"""SELECT rowid FROM chunk_text WHERE chunk_text MATCH ? AND rowid {test} (SELECT value FROM json_each(?))
            ORDER BY bm25(chunk_text, 3.0, 2.0, 1.0) LIMIT {CANDIDATES}""", (terms(query), json.dumps([data.ids[n] for n in np.flatnonzero(some)]))).fetchall()
        db.close()
        lexical = [bisect_left(data.ids, r[0]) for r in found]
    if mode != "bm25":
        similarity = np.where(allowed, data.vectors @ models.embed([query])[0], -np.inf)
        dense = [int(n) for n in np.argsort(-similarity, kind="stable")[:min(CANDIDATES, allowed.sum())]]
    fused = {}
    for ranking in (lexical, dense):
        for place, n in enumerate(ranking, 1):
            fused[n] = fused.get(n, 0) + 1 / (RRF_K + place)
    ranked = sorted(fused, key=lambda n: -fused[n])[:CANDIDATES]
    scores = fused
    if mode == "rerank" and ranked:
        judged = models.rerank(query, [f"{data.rows[n]['title']} - {data.rows[n]['section']}\n{data.rows[n]['text']}" for n in ranked])
        scores = dict(zip(ranked, (float(s) for s in judged)))
        ranked = [n for n in sorted(ranked, key=lambda n: -scores[n]) if scores[n] >= MIN_RELEVANCE or similarity[n] >= MIN_SIMILARITY]
    return [{k: v for k, v in data.rows[n].items() if k not in ("roles", "superseded")} | {"score": round(float(scores[n]), 4)}
            for n in ranked[:limit]]
