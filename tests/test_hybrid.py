import csv
from datetime import date

import pytest

from app import hybrid
from app.db import ROOT, connect
from app.understand import CROPS, GROUPS, SOILS, TARGETS, parse

TODAY = date(2026, 12, 26)  # a Saturday
FACTS = list(csv.DictReader((ROOT / "data/product_facts.csv").open(encoding="utf-8", newline="")))


def find(client, q, **params):
    r = client.get("/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return r.json()


def skus(result, kind="matches"):
    return [p["sku"] for p in result["products"][kind]]


def test_shopper_words_point_at_real_facts():
    values = lambda key: {v for f in FACTS for v in f[key].split(";") if v}
    # We sell nothing for mites. The word is known so that the shop can say so.
    assert set().union(*TARGETS.values()) - {"mites"} <= values("targets")
    assert set(SOILS.values()) <= values("soils")
    assert {f["product_group"] for f in FACTS} <= set().union(*GROUPS.values())
    assert set(CROPS.values()) <= values("crops")


@pytest.mark.parametrize("query, expected", [
    ("manure under ₹300", {"max_price": 300}), ("manure 300 or less", {"max_price": 300}),
    ("budget 2k mulch", {"max_price": 2000}), ("between 200 and 500", {"min_price": 200, "max_price": 500}),
    ("within 3 days", {"deliver_by": date(2026, 12, 29)}), ("by saturday", {"deliver_by": date(2027, 1, 2)}),
    ("deliver to 226010", {"pincode": "226010"}), ("not organic", {"organic": "no"}),
])
def test_conditions(query, expected):
    plan = parse(query, TODAY)
    assert {k: plan.get(k) for k in expected} == expected


def test_words_that_are_not_conditions():
    assert "max_price" not in parse("deliver in under 3 days", TODAY)
    assert "max_price" not in parse("npk 19:19:19 under 5 kg", TODAY)
    assert "organic" not in parse("i don't need organic manure", TODAY)
    assert parse("wheat", TODAY)["crops"] == []
    assert parse("wheat seed", TODAY)["crops"] == ["wheat"]
    assert "purple" in parse("purple manure", TODAY)["unchecked"]


def test_every_match_meets_every_condition(client):
    r = find(client, "organic insecticide for whitefly on cotton under 500", limit=20)
    assert skus(r) == ["CRP-VER-001"]
    assert "CRP-NEO-001" in skus(r, "near_misses")  # ₹520
    soap = next(p for p in r["products"]["unconfirmed"] if p["sku"] == "CRP-SOP-001")
    assert "organic status not stated" in soap["reasons"]


def test_shop_page_loads(client):
    r = client.get("/")
    assert r.status_code == 200 and "Tiwari's Agro" in r.text


def test_typo_and_exact_sku(client):
    assert skus(find(client, "tumeric"))[0] == "SPC-TUR-001"
    assert skus(find(client, "IRR-HYD-001")) == ["IRR-HYD-001"]


def test_delivery_is_checked_live(client):
    assert find(client, "neem oil within 5 days")["ask"] == ["pincode"]
    near = find(client, "neem oil", pincode="795001")["products"]["near_misses"]
    assert "not delivered to this pincode" in next(p for p in near if p["sku"] == "CRP-NEO-001")["reasons"]
    local = find(client, "neem oil within 5 days", pincode="226010")["products"]["matches"][0]
    assert (local["sku"], local["warehouse_id"]) == ("CRP-NEO-001", "LKO") and local["arrives"]
    assert client.get("/search", params={"q": "neem", "pincode": "12"}).status_code == 422


def test_price_and_stock_come_from_sqlite_not_vectors(client):
    with connect(write=True) as conn:
        conn.execute("UPDATE products SET price = 5000 WHERE sku = 'IRR-COC-001'")
        conn.execute("UPDATE batches SET qty = 0 WHERE sku = 'IRR-HYD-001'")
    r = find(client, "water retention for sandy soil under 1000", limit=20)
    assert not {"IRR-COC-001", "IRR-HYD-001"} & set(skus(r))


def test_wiki_and_archive(client):
    r = find(client, "how many days to return a tool", limit=20)
    assert "KB-019" in [w["doc_id"] for w in r["wiki"][:5]]
    assert "KB-054" not in [w["doc_id"] for w in r["wiki"]]


def test_shipments_need_a_customer_and_never_leak(client):
    r = find(client, "where is order TA-1002")
    assert r["shipments"] == [] and r["ask"] == ["customer_id"]
    assert find(client, "where is order TA-1002", customer_id="CUST-001")["shipments"] == []
    mine = find(client, "where is my drip kit", customer_id="CUST-002", limit=20)["shipments"]
    assert mine[0]["order_id"] == "TA-1002" and mine[0]["status"] == "shipped"
    assert {s["order_id"] for s in mine} <= {"TA-1002", "TA-1007"}
    assert not {"pincode", "payment", "total", "customer_id"} & mine[0].keys()
    assert client.get("/search", params={"q": "x", "customer_id": "nope"}).status_code == 404


def test_new_order_and_new_status_show_at_once(client):
    order = client.post("/orders", json={"customer_id": "CUST-003", "payment": "upi",
                                         "items": [{"sku": "IRR-COC-001", "qty": 2}]}).json()
    ask = lambda q: [s["order_id"] for s in find(client, q, customer_id="CUST-003")["shipments"]]
    assert ask("cocopeat order")[0] == order["id"]
    assert "IRR-COC-001" in skus(find(client, "cocopeat order"))
    assert order["id"] not in ask("what is on the way")
    for status in ("packed", "shipped"):
        client.post(f"/admin/orders/{order['id']}/status", headers={"X-Admin-Key": "test-key"}, json={"status": status})
    assert ask("what is on the way") == [order["id"]]


def test_vectors_hold_no_personal_data(client):
    with connect() as conn:
        texts = " ".join(t for mine in hybrid.Index(conn).shipments.values() for t, _ in mine.values())
        for r in conn.execute("SELECT name, pincode FROM customers"):
            assert r["name"] not in texts and r["pincode"] not in texts


@pytest.mark.parametrize("query", ['"', "a* NEAR(", "!!!", "गोबर", "under", "not"])
def test_odd_input(client, query):
    find(client, query, customer_id="CUST-001")


def test_uses_agree_with_targets_and_crops():
    for f in filter(lambda f: f["uses"], FACTS):
        uses = [u.split(":") for u in f["uses"].split(";")]
        assert {t for t, _ in uses} == set(f["targets"].split(";")), f["sku"]
        assert {c for _, crops in uses for c in crops.split("|") if c} == set(filter(None, f["crops"].split(";"))), f["sku"]


def test_a_pest_and_a_crop_must_be_listed_together(client):
    # Verticillium is listed for mealybug on citrus and for whitefly on cotton, but not for mealybug on cotton.
    assert "CRP-VER-001" in skus(find(client, "mealybug on citrus", limit=20))
    r = find(client, "mealybug on cotton", limit=20)
    assert "CRP-VER-001" not in skus(r)
    reasons = next(p for p in r["products"]["unconfirmed"] if p["sku"] == "CRP-VER-001")["reasons"]
    assert reasons == ["use against mealybug on cotton not stated"]


@pytest.mark.parametrize("query, phrase", [("white fly", "whitefly"), ("mealy bugs", "mealybugs"), ("leafspot", "leaf spot")])
def test_spacing(query, phrase):
    assert [p for p, _ in parse(query, TODAY)["targets"]] == [phrase]


def test_search_also_stops(client):
    for q in ("can I drink neem oil", "my crop is dying", "black spots on tomato leaves"):
        r = find(client, q)
        assert r["notice"] and not any(r["products"].values()), q
    r = find(client, "aphids on tomato, harvest is tomorrow", limit=20)
    groups = {p["group"] for found in r["products"].values() for p in found}
    assert r["notice"] and "traps-covers" in groups and not groups & {"insecticides", "pesticides"}
    assert find(client, "neem oil")["notice"] is None


def test_requests_at_the_same_time(client):
    """FastAPI moves a request between threads when it is busy. SQLite must allow that."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: client.get("/search", params={"q": "neem oil"}).status_code, range(24)))
    assert set(codes) == {200}
