"""The wiki must agree with the data and the rules, or RAG answers cannot be checked."""

import csv
import json
import re

import pytest

from app import policy as P
from app.db import ROOT
from app.search import load_wiki, search_wiki
from eval.run_retrieval import load_questions

DOCS = load_wiki()
CURRENT = {k: d for k, d in DOCS.items() if d["status"] == "current"}
PRODUCTS = {p["sku"]: p for p in csv.DictReader((ROOT / "data/products.csv").open(encoding="utf-8", newline=""))}
NETWORK = json.loads((ROOT / "data/network.json").read_text(encoding="utf-8"))


def has(doc_id, *texts):
    for text in texts:
        assert text in DOCS[doc_id]["body"], f"{doc_id} should contain {text!r}"


def test_structure():
    assert len(CURRENT) >= 50
    index = (ROOT / "wiki/README.md").read_text(encoding="utf-8")
    for doc in DOCS.values():
        assert set(doc["related"]) <= DOCS.keys(), doc["id"]
        assert set(re.findall(r"KB-\d{3}", doc["body"])) <= DOCS.keys()
        assert doc["path"].removeprefix("wiki/") in index, f"{doc['id']} is missing from wiki/README.md"


def test_skus_and_prices_match_catalogue():
    seen = set()
    for doc in CURRENT.values():
        for line in doc["body"].splitlines():
            found = re.findall(r"\b[A-Z]{3}-[A-Z]{3}-\d{3}\b", line)
            assert set(found) <= PRODUCTS.keys(), (doc["id"], line)
            if doc["area"] == "catalogue" and len(found) == 1 and "₹" in line:
                price = int(re.search(r"₹([\d,]+)", line)[1].replace(",", ""))
                assert price == int(PRODUCTS[found[0]]["price"]), line
                seen.add(found[0])
    assert seen == PRODUCTS.keys(), PRODUCTS.keys() - seen


def test_network_facts():
    for w in NETWORK["warehouses"]:
        cold = f"{w['cold_t']} tonnes" if w["cold_t"] else "None"
        has("KB-039", f"| {w['id']} | {w['name']} | {w['capacity_t']:,} tonnes | {cold} |")
    for c in NETWORK["collection_centres"]:
        has("KB-030", f"| {c['id']} | {c['town']} |")
    for s in NETWORK["suppliers"]:
        has("KB-035", f"| {s['name']} | {s['lead_days']} |")


def test_policy_numbers():
    has("KB-015", f"₹{P.MIN_ORDER}", f"{P.DISPATCH_CUTOFF_HOUR}:00")
    has("KB-018", f"₹{P.CANCEL_FEE_AFTER_PACKING}")
    has("KB-016", *(f"₹{fee}" for _, fee in P.SHIPPING_SLABS), f"₹{P.SHIPPING_PER_KG_ABOVE_SLABS:.2f} per kg",
        f"₹{P.REMOTE_SURCHARGE}", f"₹{P.FREE_SHIPPING_MIN:,}", f"{P.FREE_SHIPPING_MAX_KG} kg or less")
    for zone, days in P.DELIVERY_DAYS.items():
        assert re.search(rf"\| {zone.title()} \|.*\| {days} days? \|", DOCS["KB-017"]["body"])
    has("KB-017", *P.REMOTE_PREFIXES, *P.LOCAL_PREFIX.values())
    has("KB-022", f"₹{P.COD_MAX:,}", f"₹{P.COD_FEE} per order")
    names = {"upi": "UPI", "card": "Card", "netbanking": "Net banking", "cod": "Cash on delivery",
             "credit": "Business credit"}
    for method, days in P.REFUND_DAYS.items():
        has("KB-020", f"| {names[method]} | {days} business day")
    has("KB-026", f"{P.CREDIT_DAYS} days after the invoice")
    has("KB-040", f"{P.MIN_SHELF_LIFE_LEFT:.0%}")
    has("KB-021", f"{P.CLAIM_HOURS} hours", f"{P.CLAIM_HOURS_FRESH} hours")
    has("KB-024", f"minimum redemption is {P.POINTS_MIN_REDEEM}", f"up to {P.POINTS_MAX_SHARE:.0%}",
        *(f"{m}x" for m in P.POINTS_MULTIPLIER.values()))


def test_return_windows():
    labels = {"seeds": "Seeds", "fertilisers": "Fertilisers", "crop-protection": "Crop protection", "tools": "Tools",
              "irrigation": "Irrigation", "grains-pulses": "Grains and pulses", "spices": "Spices",
              "fresh-produce": "Fresh produce", "livestock-feed": "Livestock feed"}
    for category, days in P.RETURN_DAYS.items():
        has("KB-019", f"| {labels[category]} | {f'{days} days' if days else 'Not returnable'} |")
    has("KB-019", f"₹{P.RETURN_PICKUP_FEE}")


def test_coupons():
    for code, rule in P.COUPONS.items():
        row = next(l for l in DOCS["KB-023"]["body"].splitlines() if l.startswith(f"| {code} "))
        for key in ("cap", "min", "flat"):
            assert key not in rule or f"₹{rule[key]:,}" in row
        assert "percent" not in rule or f"{rule['percent']}%" in row


@pytest.mark.parametrize("q", load_questions(), ids=lambda q: q["id"])
def test_eval_answers_are_in_their_documents(q):
    assert set(q.get("docs", [])) <= CURRENT.keys()
    assert all(DOCS[d]["status"] == "archived" for d in q.get("avoid_docs", []))
    text = " ".join(DOCS[d]["body"] for d in q.get("docs", []))
    for fact in q.get("facts", []):
        assert fact in text


def test_live_questions_have_working_endpoints(client):
    for q in load_questions():
        if q["type"] == "live_data":
            assert client.get(q["api"].removeprefix("GET ")).status_code == 200


def test_archived_page_is_hidden_by_default():
    query = "superseded 2024 returns policy tools 30 days"
    assert "KB-054" not in {h["doc_id"] for h in search_wiki(query, 50)}
    assert "KB-054" in {h["doc_id"] for h in search_wiki(query, 50, include_archived=True)}
