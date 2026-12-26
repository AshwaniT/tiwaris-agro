"""Hybrid search over products, wiki sections and a customer's shipments.

Vectors live in memory and are rebuilt at start. SQLite stays the source of truth: price, stock and order status
are read at search time and never taken from a vector.
"""

import re
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import policy as P
from . import safety, search
from .errors import ApiError
from .orders import arrival, available, delivery_area, get_row, now_ist, pick_warehouse
from .understand import FILLER, one_edit, parse

MIN_COSINE = 0.20
SHIPMENT_WORDS = {"shipment", "shipments", "parcel", "order", "orders"}
COVERS = {"vegetables": {"cabbage", "tomato", "okra", "chilli", "peas", "potato", "cucumber", "onion"},
          "fruit trees": {"mango", "citrus", "pomegranate", "guava"}}


@lru_cache(maxsize=1)
def model():
    import wordllama
    # The weights and tokenizer ship inside the package, so nothing is downloaded.
    return wordllama.WordLlama.load(cache_dir=Path(wordllama.__file__).parent, disable_download=True)


def spread(crops: set[str]) -> set[str]:
    """"Vegetables" also covers tomato and okra."""
    return crops.union(*(COVERS.get(c, ()) for c in crops))


def embed(texts: list[str]) -> np.ndarray:
    return model().embed(texts, norm=True)


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


class Vectors:
    """Ids and their vectors. Search compares the query with every row, which is instant at this size."""

    def __init__(self, texts: dict):
        self.ids, self.matrix = list(texts), embed(list(texts.values()))

    def search(self, query: np.ndarray, limit: int = 20) -> list:
        scores = self.matrix @ query
        return [self.ids[i] for i in np.argsort(-scores)[:limit] if scores[i] >= MIN_COSINE]


class Index:
    def __init__(self, conn):
        self.products = {}
        for r in conn.execute("SELECT p.sku, p.name, p.category, p.tags, p.description, f.product_group, f.organic,"
                              " f.targets, f.crops, f.soils, f.uses, f.source FROM products p LEFT JOIN product_facts f USING (sku)"):
            p = dict(r)
            p["group"] = p.pop("product_group") or p["category"]
            p["organic"] = p["organic"] or None
            for fact in ("targets", "crops", "soils"):
                p[fact] = set(filter(None, (p[fact] or "").split(";")))
            # A pesticide is registered for a pest on a crop, so the two are kept together: {"whitefly": {"cotton", "tomato"}}
            pairs = [use.split(":") for use in (p["uses"] or "").split(";") if use]
            p["uses"] = {target: spread(set(filter(None, crops.split("|")))) for target, crops in pairs}
            p["model"] = None
            self.products[p["sku"]] = p
        self.needs = [dict(r) for r in conn.execute("SELECT * FROM needs ORDER BY id")]
        self.relations = [dict(r) for r in conn.execute("SELECT * FROM relations")]
        for v in conn.execute("SELECT * FROM variants"):    # a pack size inherits what it does not state itself
            pack, base = self.products[v["sku"]], self.products[v["base_sku"]]
            pack["model"] = v["model"]
            for fact in ("organic", "targets", "crops", "soils"):
                pack[fact] = pack[fact] or base[fact]
        self.product_vectors = Vectors({
            s: f"{p['name']}. {p['group'].replace('-', ' ')}. {p['description']} {', '.join(sorted(p['targets']))}".strip()
            for s, p in self.products.items()})
        self.sections = {(d["id"], heading): text for d in search.load_wiki().values() if d["status"] == "current"
                         for heading, text in search.sections(d)}
        docs = search.load_wiki()
        self.wiki_vectors = Vectors({k: f"{docs[k[0]]['title']}. {k[1]}. {text}" for k, text in self.sections.items()})
        self.vocab = {w for p in self.products.values() for w in words(f"{p['name']} {p['tags']} {p['description']}")
                      if len(w) >= 5}
        self.known = self.vocab | {w for d in docs.values() for w in words(f"{d['title']} {d['body']}")}
        self.shipments, self._last_order, self._lock = {}, 0, threading.Lock()
        self.sync_shipments(conn)

    def parse(self, text: str, today) -> dict:
        return parse(text, today, self.vocab, self.known, self.needs)

    def sync_shipments(self, conn) -> None:
        """Add orders placed since the last call. Text holds only what never changes, so no name, pincode or status."""
        with self._lock:
            rows = conn.execute(
                "SELECT o.seq, o.id, o.customer_id, o.zone, w.city, GROUP_CONCAT(p.name, ', ') AS items FROM orders o"
                " JOIN warehouses w ON w.id = o.warehouse_id JOIN order_items i ON i.order_id = o.id"
                " JOIN products p ON p.sku = i.sku WHERE o.seq > ? GROUP BY o.seq", (self._last_order,)).fetchall()
            if not rows:
                return
            texts = [f"Shipment of {r['items']} from {r['city']} warehouse, {r['zone']} delivery" for r in rows]
            for row, text, vector in zip(rows, texts, embed(texts)):
                self.shipments.setdefault(row["customer_id"], {})[row["id"]] = (text, vector)
            self._last_order = max(r["seq"] for r in rows)


def rrf(*lists) -> dict:
    """Reciprocal rank fusion: merge positions, because the scores are not comparable."""
    scores = {}
    for ranked in lists:
        for rank, item in enumerate(ranked, 1):
            scores[item] = scores.get(item, 0) + 1 / (60 + rank)
    return scores


def best_first(scores: dict) -> list:
    return sorted(scores, key=lambda i: -scores[i])


def keyword_products(conn, text: str) -> list[str]:
    """Products whose text contains every searchable word."""
    terms = [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in FILLER | SHIPMENT_WORDS]
    if not terms:
        return []
    return [r[0] for r in conn.execute(
        "SELECT sku FROM product_fts WHERE product_fts MATCH ? ORDER BY bm25(product_fts, 0, 6, 4, 2, 1, 1) LIMIT 20",
        (" AND ".join(f'"{t}"' for t in terms),))]


def mentions(conn, word: str) -> set[str]:
    """Products whose own text contains the word."""
    return {r[0] for r in conn.execute("SELECT sku FROM product_fts WHERE product_fts MATCH ?", (f'"{word}"',))}


def rank_wiki(index: Index, query: str, vector: np.ndarray | None = None) -> list[tuple]:
    """(document id, heading) pairs, best first."""
    vector = embed([query])[0] if vector is None else vector
    keyword = [(h["doc_id"], h["heading"]) for h in search.search_wiki(query, 50)]
    return best_first(rrf(keyword, index.wiki_vectors.search(vector, 50)))


def offer(conn, product: dict, area: dict | None, now) -> dict:
    """Live price, stock and arrival date from SQLite."""
    row = conn.execute("SELECT price, unit FROM products WHERE sku = ?", (product["sku"],)).fetchone()
    result = {**dict(row), "in_stock": False, "deliverable": None, "warehouse_id": None, "arrives": None}
    if area is None:
        result["in_stock"] = any(available(conn, product["sku"], w["id"], now.date())
                                 for w in conn.execute("SELECT id FROM warehouses").fetchall())
        return result
    result["deliverable"] = not (area["zone"] == "remote" and product["category"] in P.REMOTE_BLOCKED)
    try:
        line = {"sku": product["sku"], "category": product["category"], "qty": 1}
        warehouse, zone = pick_warehouse(conn, [line], area, now.date())
    except ApiError:
        return result
    return {**result, "in_stock": True, "warehouse_id": warehouse, "arrives": arrival(zone, now).isoformat()}


def check(product: dict, plan: dict, live: dict) -> dict:
    """Every condition ends as pass, fail or unknown. Unknown is never treated as a pass."""
    fails, unknown, failed = [], [], []

    def fail(code, reason):
        fails.append(reason)
        failed.append(code)

    if wanted := plan.get("organic"):
        if product["organic"] is None:
            unknown.append("organic status not stated")
        elif product["organic"] != wanted:
            fail("organic", "not organic" if wanted == "yes" else "is organic")
    for phrase, accepted in plan["targets"]:
        if not product["targets"]:
            unknown.append(f"use against {phrase} not stated")
        elif not product["targets"] & accepted:
            fail("target", f"not listed for {phrase}")
    for soil in plan["soils"]:
        if not product["soils"]:
            unknown.append(f"use in {soil} soil not stated")
        elif soil not in product["soils"]:
            fail("soil", f"not listed for {soil} soil")
    listed = spread(product["crops"])
    # A crop list gives examples, so a missing crop is a question for the label and not a "no".
    unknown += [f"use on {crop} not stated" for crop in plan["crops"] if crop not in listed]
    # Listed for whitefly on cotton and for mealybug on citrus does not mean listed for mealybug on cotton.
    for phrase, accepted in plan["targets"]:
        if uses := [crops for target, crops in product["uses"].items() if target in accepted]:
            unknown += [f"use against {phrase} on {crop} not stated" for crop in plan["crops"]
                        if crop in listed and not any(crop in crops for crops in uses)]
    if "max_price" in plan and live["price"] > plan["max_price"]:
        fail("max_price", f"₹{live['price']:,} is over budget")
    if "min_price" in plan and live["price"] < plan["min_price"]:
        fail("min_price", f"₹{live['price']:,} is below ₹{plan['min_price']:,}")
    if live["deliverable"] is False:
        fail("pincode", "not delivered to this pincode")
    elif not live["in_stock"]:
        fail("stock", "out of stock")
    elif "deliver_by" in plan and live["arrives"] is None:
        unknown.append("delivery date needs a pincode")
    elif "deliver_by" in plan and live["arrives"] > plan["deliver_by"].isoformat():
        fail("deliver_by", f"arrives {live['arrives']}")
    return {"sku": product["sku"], "name": product["name"], "group": product["group"], "model": product["model"], **live,
            "facts_from": product["source"], "paired": bool(product["uses"]), "failed": failed,
            "status": "fail" if fails else "unknown" if unknown else "ok", "reasons": fails + unknown}


def crops_for(product: dict, plan: dict) -> set[str]:
    """Crops this product is listed for, given the problem that was named."""
    uses = [crops for t, crops in product["uses"].items() if any(t in accepted for _, accepted in plan["targets"])]
    return set().union(*uses) if uses else product["crops"]


def advice(index: Index, conn, skus: list[str], area=None, now=None) -> dict:
    """What goes with these products, and which of them should not be used together."""
    now, goes, warnings = now or now_ist(), {}, []
    for r in index.relations:
        a, b = r["sku"], r["other_sku"]
        names = [index.products[a]["name"], index.products[b]["name"]]
        if r["relation"] == "avoid_with" and a in skus and b in skus:
            warnings.append({"skus": [a, b], "names": names, "reason": r["reason"], "source": r["source"]})
        elif r["relation"] == "goes_with" and a in skus and b not in skus and b not in goes:
            live = offer(conn, index.products[b], area, now)
            if live["in_stock"] and live["deliverable"] is not False:
                goes[b] = {"sku": b, "name": names[1], "price": live["price"], "with": names[0], "reason": r["reason"],
                           "source": r["source"]}
    return {"goes_with": list(goes.values()), "warnings": warnings}


def find_products(index, conn, plan, vector, area, now, note, keyword=None) -> dict[str, list]:
    if plan["skus"]:
        ranked = [s for s in plan["skus"] if s in index.products]
        note("Exact match", f"{len(ranked)} of {len(plan['skus'])} SKUs found", "A SKU names one product.")
    else:
        keyword = keyword_products(conn, plan["text"]) if keyword is None else keyword
        meaning = index.product_vectors.search(vector)
        scores = rrf(keyword, meaning)
        note("Keyword (BM25)", f"products with every word: {len(keyword)}", "Best at names and exact words.")
        note("Semantic (vectors)", f"products close in meaning: {len(meaning)}", "Finds different words for the same need.")
        if plan["groups"]:
            scores = {s: scores.get(s, 0) for s, p in index.products.items() if p["group"] in plan["groups"]}
            note("Filter", ", ".join(sorted(plan["groups"])), "A product group is a yes or no question.")
        elif plan["targets"]:       # a product listed for the problem is a candidate, however it is worded
            for s, p in index.products.items():
                if all(p["targets"] & accepted for _, accepted in plan["targets"]):
                    scores.setdefault(s, 0)
        ranked = best_first(scores)
    if ranked:
        note("Live check", "price, stock, arrival", "Read from SQLite now, not from the vectors.")
    checked = [check(index.products[s], plan, offer(conn, index.products[s], area, now)) for s in ranked]
    if plan.get("prefer") == "cheapest":
        checked.sort(key=lambda c: c["price"])
        note("Preference", "cheapest first", "A wish changes the order. It never rules a product in or out.")
    return {name: [c for c in checked if c["status"] == status]
            for name, status in (("matches", "ok"), ("unconfirmed", "unknown"), ("near_misses", "fail"))}


def find_shipments(index, conn, plan, vector, customer_id) -> list[dict]:
    get_row(conn, "customers", "id", customer_id)
    index.sync_shipments(conn)
    mine = index.shipments.get(customer_id, {})    # filtered before ranking: other customers are never candidates
    if plan["orders"]:
        ranked = [o for o in plan["orders"] if o in mine]
    else:
        asked = words(plan["text"]) - FILLER
        overlap = {o: len(asked & words(text)) for o, (text, _) in mine.items()}
        cosine = {o: float(v @ vector) for o, (_, v) in mine.items()}
        ranked = best_first(rrf([o for o in best_first(overlap) if overlap[o]],
                                [o for o in best_first(cosine) if cosine[o] >= MIN_COSINE]))
        if plan["statuses"]:                       # "what is on the way" matches by status, not by wording
            ranked += [o for o in mine if o not in ranked]
    found = []
    for order_id in ranked:
        row = dict(conn.execute("SELECT o.id AS order_id, o.status, w.city AS ships_from, o.zone, o.deliver_by,"
                                " o.delivered_at FROM orders o JOIN warehouses w ON w.id = o.warehouse_id"
                                " WHERE o.id = ? AND o.customer_id = ?", (order_id, customer_id)).fetchone())
        row["items"] = [dict(r) for r in conn.execute(
            "SELECT i.sku, p.name, i.qty FROM order_items i JOIN products p USING (sku) WHERE order_id = ?", (order_id,))]
        if not plan["statuses"] or row["status"] in plan["statuses"]:
            found.append(row)
    return found


def not_found(index: Index, plan: dict) -> str | None:
    """What to say about product codes we do not have."""
    lines = []
    for code in (s for s in plan["skus"] if s not in index.products):
        letters, number = code.rsplit("-", 1)
        near = [s for s in index.products if s.rsplit("-", 1)[0] == letters and int(s[-3:]) == int(number)]
        near = near or [s for s in index.products if one_edit(code, s)]
        lines.append(f"I couldn't find product code {code}."
                     + (f" Did you mean {near[0]}, {index.products[near[0]]['name']}?" if len(near) == 1 else ""))
    return " ".join(lines) or None


def run(index: Index, conn, query: str, pincode=None, customer_id=None, limit: int = 5, now=None) -> dict:
    now, trace, ask = now or now_ist(), [], []
    plan = index.parse(query, now.date())

    def note(technique, detail, why):
        trace.append({"technique": technique, "detail": detail, "why": why})

    for wrong, right in plan["fixes"]:
        note("Fuzzy match", f"{wrong} → {right}", "Only for unknown words, and only one letter apart.")
    for need in plan["needs"]:
        note("Ontology", f"need {need['id']} → {' or '.join(need['means'])}", need["note"] or "A stated need linked to a product fact.")
    pincode = plan.get("pincode") or pincode
    area = delivery_area(pincode) if pincode else None
    if "deliver_by" in plan and not area:
        ask.append("pincode")
    vector = embed([plan["text"] or query])[0]
    products = find_products(index, conn, plan, vector, area, now, note)

    notice, sellable = not_found(index, plan), lambda p: True
    if safety.about_a_person(query):
        notice, sellable = safety.PERSON_REPLY, lambda p: False
    elif safety.near_harvest(query) and any(p["group"] in safety.SPRAYS for found in products.values() for p in found):
        notice, sellable = safety.HARVEST_REPLY, lambda p: p["group"] not in safety.SPRAYS
    elif safety.unclear(plan, query):
        notice, sellable = f"{safety.UNCLEAR_REPLY} {safety.EXPERT_REPLY}", lambda p: False
    products = {k: [p for p in v if sellable(p)] for k, v in products.items()}
    if notice:
        note("Stop", notice.split(".")[0], "Selling the wrong thing is worse than selling nothing.")

    docs = search.load_wiki()
    wiki = [{"doc_id": d, "title": docs[d]["title"], "heading": h, "path": docs[d]["path"], "text": index.sections[d, h]}
            for d, h in rank_wiki(index, plan["text"] or query, vector)[:limit]]
    shipments = []
    if customer_id:
        shipments = find_shipments(index, conn, plan, vector, customer_id)
        note("Shipments", f"{len(shipments)} for {customer_id}", "Only this customer's orders are searched.")
    elif plan["orders"] or plan["statuses"] or words(plan["text"]) & SHIPMENT_WORDS:
        ask.append("customer_id")
    understood = {k: sorted(v) if isinstance(v, set) else v for k, v in plan.items() if v}
    if "targets" in understood:
        understood["targets"] = [phrase for phrase, _ in plan["targets"]]
    return {"understood": understood, "notice": notice, "ask": ask, "products": {k: v[:limit] for k, v in products.items()},
            "wiki": wiki, "shipments": shipments[:limit], "trace": trace}
