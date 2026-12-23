"""Keyword search (SQLite FTS5, BM25) over products and wiki sections.

This is the baseline that a vector or hybrid search can be compared with.
"""

import re
import sqlite3
from functools import lru_cache

import yaml

from .db import ROOT

STOPWORDS = set(
    "a an and are as at be by can do does for from how i if in is it my of on or our that the their "
    "this to was we what when where which who will with you your".split()
)


def match_query(text: str) -> str | None:
    """Turn free text into a safe FTS5 query, or None if nothing is searchable."""
    words = re.findall(r"\w+", text.lower())
    words = [w for w in words if w not in STOPWORDS] or words
    return " OR ".join(f'"{w}"' for w in words) or None


@lru_cache(maxsize=1)
def load_wiki() -> dict[str, dict]:
    docs = {}
    for path in sorted((ROOT / "wiki").rglob("*.md")):
        if path.name == "README.md":
            continue
        _, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
        meta = yaml.safe_load(front)
        if meta["id"] in docs:
            raise ValueError(f"Duplicate wiki id {meta['id']}")
        docs[meta["id"]] = {**meta, "path": path.relative_to(ROOT).as_posix(), "body": body.strip()}
    return docs


def sections(doc: dict) -> list[tuple[str, str]]:
    """Split a document at its level-two headings: (heading, text)."""
    parts = re.split(r"^## +(.+)$", doc["body"], flags=re.M)
    intro = re.sub(r"^# .+\n", "", parts[0]).strip()
    found = [("Overview", intro)] if intro else []
    return found + [(h.strip(), t.strip()) for h, t in zip(parts[1::2], parts[2::2])]


@lru_cache(maxsize=1)
def _wiki_rows() -> list[tuple]:
    return [
        (doc["id"], doc["status"], doc["title"], heading, " ".join(doc["tags"]), text)
        for doc in load_wiki().values()
        for heading, text in sections(doc)
    ]


def search_wiki(query: str, limit: int = 5, include_archived: bool = False) -> list[dict]:
    match = match_query(query)
    if not match:
        return []
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE w USING fts5 (id UNINDEXED, status UNINDEXED, title, heading, tags, text,"
            " tokenize = 'porter unicode61')"
        )
        conn.executemany("INSERT INTO w VALUES (?, ?, ?, ?, ?, ?)", _wiki_rows())
        rows = conn.execute(
            "SELECT id, status, title, heading, text, -bm25(w, 0, 0, 4, 3, 2, 1) FROM w"
            " WHERE w MATCH ? AND (? OR status = 'current') ORDER BY 6 DESC LIMIT ?",
            (match, include_archived, limit),
        ).fetchall()
    finally:
        conn.close()
    docs = load_wiki()
    return [
        {"doc_id": r[0], "status": r[1], "title": r[2], "heading": r[3], "text": r[4],
         "score": round(r[5], 3), "path": docs[r[0]]["path"]}
        for r in rows
    ]


def search_products(conn, q=None, category=None, min_price=None, max_price=None, in_stock=False,
                    sort="relevance", limit=20, offset=0) -> dict:
    where, params, source, score = ["1"], [], "products p", "0"
    if q is not None and q.strip():
        match = match_query(q)
        if not match:
            return {"total": 0, "items": []}
        source = "product_fts JOIN products p ON p.sku = product_fts.sku"
        score = "-bm25(product_fts, 0, 6, 4, 2, 1, 1)"
        where.append("product_fts MATCH ?")
        params.append(match)
    for clause, value in (("p.category = ?", category), ("p.price >= ?", min_price), ("p.price <= ?", max_price)):
        if value is not None:
            where.append(clause)
            params.append(value)
    stock = "(SELECT COALESCE(SUM(qty), 0) FROM batches b WHERE b.sku = p.sku AND b.status = 'active'" \
            " AND b.expires_on > date('now'))"
    if in_stock:
        where.append(f"{stock} > 0")
    order = {"relevance": "score DESC, p.name", "price_asc": "p.price, p.name", "price_desc": "p.price DESC, p.name"}
    cond = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM {source} WHERE {cond}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT p.*, {stock} AS stock, {score} AS score FROM {source} WHERE {cond}"
        f" ORDER BY {order[sort]} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return {"total": total, "items": [dict(r) for r in rows]}
