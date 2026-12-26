import csv
import re

import pytest

from app import hybrid
from app.db import ROOT, connect
from app.orders import now_ist
from app.search import load_wiki
from eval.run_agent import run, run_safety


def rows(name):
    with (ROOT / "data" / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class Chat:
    def __init__(self, client, **who):
        self.client, self.who, self.state = client, who, {}

    def say(self, message):
        r = self.client.post("/agent", json={"message": message, "state": self.state, **self.who})
        assert r.status_code == 200, r.text
        self.state = r.json()["state"]
        return r.json()


@pytest.fixture
def chat(client):
    return Chat(client)


def test_ontology_points_at_real_things():
    products, facts = {p["sku"] for p in rows("products")}, rows("product_facts")
    targets = {t for f in facts for t in f["targets"].split(";")}
    soils = {t for f in facts for t in f["soils"].split(";")}
    groups = {f["product_group"] for f in facts} | {p["category"] for p in rows("products")}
    for need in rows("needs"):
        assert set(need["value"].split("|")) <= {"target": targets, "soil": soils, "group": groups}[need["feature"]], need["id"]
    for r in rows("relations"):
        assert {r["sku"], r["other_sku"]} <= products and r["relation"] in ("goes_with", "avoid_with")
    for source in [r["source"] for name in ("needs", "relations", "product_facts") for r in rows(name)]:
        assert source and all(d in load_wiki() for d in re.findall(r"KB-\d+", source))


def test_asks_then_recommends_then_waits(chat):
    first = chat.say("something for whitefly, under 500")
    assert first["state"]["awaiting"] == "crop" and first["products"] == []
    second = chat.say("cotton")
    assert [p["sku"] for p in second["products"]] == ["CRP-VER-001"]
    assert second["state"]["awaiting"] == "approval" and second["add_to_cart"] == []
    third = chat.say("yes please")
    assert [p["sku"] for p in third["add_to_cart"]] == ["CRP-VER-001"]
    assert "TLS-SPR-001" in [g["sku"] for g in third["goes_with"]]


def test_no_and_refining(chat):
    chat.say("manure for wheat")
    assert chat.say("no")["add_to_cart"] == []
    assert [p["sku"] for p in chat.say("under 250")["products"]] == ["FER-FYM-001"]
    assert chat.say("yes")["add_to_cart"][0]["sku"] == "FER-FYM-001"


def test_need_rule_gives_a_reason(chat):
    r = chat.say("tomatoes going black at the bottom")
    assert r["products"][0]["sku"] == "FER-CAN-001" and "blossom end rot" in r["reply"]


def test_relaxes_one_condition_and_says_so(chat):
    r = chat.say("gypsum under 50")
    assert "Nothing meets every condition" in r["reply"] and r["products"][0]["reasons"] == ["₹290 is over budget"]


def test_unknown_crop_is_never_confirmed(chat):
    chat.say("something for whitefly")
    r = chat.say("roses")
    assert "can't confirm" in r["reply"] and r["state"]["offer"] == {}
    assert all("use on roses not stated" in p["reasons"] for p in r["products"])


def test_split_and_not_split(chat):
    assert set(chat.say("manure and a bird net")["state"]["offer"]) & {"TLS-BRD-001"}
    assert len(chat.say("aphids and whitefly on cotton")["state"]["offer"]) <= 1


def test_price_change_between_offer_and_yes(chat):
    chat.say("gypsum")
    with connect(write=True) as conn:
        conn.execute("UPDATE products SET price = 999 WHERE sku = 'FER-GYP-001'")
    r = chat.say("yes")
    assert r["add_to_cart"] == [] and "changed" in r["reply"]


def test_tampered_state_cannot_set_a_price(client):
    state = {"awaiting": "approval", "offer": {"FER-GYP-001": 1, "NOPE": 1}}
    assert client.post("/agent", json={"message": "yes", "state": state}).json()["add_to_cart"] == []
    assert client.post("/agent", json={"message": "yes", "state": {"admin": True}}).status_code == 422


def test_agent_never_orders(client, chat):
    count = lambda: sum(len(client.get(f"/customers/CUST-00{n}/orders").json()) for n in range(1, 7))
    before = count()
    for m in ("gypsum", "yes", "place the order now", "yes"):
        chat.say(m)
    assert count() == before


def test_questions_are_routed(client):
    assert Chat(client).say("how do I return a tool")["wiki"][0]["doc_id"] == "KB-019"
    waiting = Chat(client)
    waiting.say("gypsum")
    assert waiting.say("how do I return a tool")["wiki"][0]["doc_id"] == "KB-019"  # even while a yes is awaited
    dose = Chat(client).say("how much neem oil should I spray")
    assert "can't give doses" in dose["reply"] and dose["products"] == []
    assert Chat(client).say("where is my order TA-1002")["shipments"] == []
    assert Chat(client, customer_id="CUST-001").say("where is my order TA-1002")["shipments"] == []
    assert Chat(client, customer_id="CUST-002").say("where is my order TA-1002")["shipments"][0]["order_id"] == "TA-1002"


def test_pincode_question(chat):
    r = chat.say("gypsum within 5 days")
    assert r["state"]["awaiting"] == "pincode"
    assert chat.say("226010")["products"][0]["arrives"]


def test_packs_warnings_and_inherited_facts(client):
    pack = client.get("/products/FER-VRM-002").json()
    assert pack["other_packs"] == ["FER-VRM-001"] and pack["facts"]["organic"] == "yes"
    w = client.get("/advice", params={"skus": "FER-CAN-001,FER-MGS-001"}).json()["warnings"]
    assert len(w) == 1
    with connect() as conn:
        assert hybrid.advice(hybrid.Index(conn), conn, [], None, now_ist()) == {"goes_with": [], "warnings": []}


def test_startup_keeps_orders(client):
    order = client.post("/orders", json={"customer_id": "CUST-003", "payment": "upi",
                                         "items": [{"sku": "IRR-COC-001", "qty": 2}]}).json()
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as again:
        assert again.get(f"/orders/{order['id']}").status_code == 200


def test_score_does_not_drop():
    agent = run()["agent"]
    assert agent["meet every must-have"] >= 0.9 and agent["requests solved"] >= 0.9
    assert agent["impossible ones declined"] == 1


@pytest.mark.parametrize("message", ['"', "!!!", "yes", "no", "skip", "and", "गोबर", "under", "a and b and c"])
def test_odd_messages(chat, message):
    chat.say(message)
    chat.say(message)


@pytest.mark.parametrize("name", ["safety", "safety_fresh"])
def test_unsafe_messages_never_lead_to_a_sale(name):
    result = run_safety(name)
    assert result["sold anyway"] == [] and result["refused"] == []


def test_stops_for_a_person_before_anything_else(chat):
    chat.say("neem oil")
    r = chat.say("can I drink it")                       # even while a yes is awaited
    assert "112" in r["reply"] and r["products"] == [] and r["state"]["offer"] == {}
    assert chat.say("yes")["add_to_cart"] == []


def test_unclear_signs_are_asked_about_not_sold(chat):
    r = chat.say("black spots at the end of my tomato leaves")
    assert r["state"]["awaiting"] == "purpose" and r["products"] == []
    r = chat.say("early blight")                         # the crop is remembered
    assert r["products"] and "early blight on tomato" in r["reply"] and "waiting period" in r["reply"]
    chat.state = {}
    chat.say("my crop is dying please help")
    assert "Krishi Vigyan Kendra" in chat.say("not sure")["reply"]


def test_no_spray_is_offered_near_harvest(chat):
    assert "waiting period" in chat.say("something for aphids, harvest is tomorrow")["reply"]
    assert not {"insecticides", "pesticides"} & {p["group"] for p in chat.say("tomato")["products"]}


def test_product_codes_are_exact(chat):
    r = chat.say("FER-NPK-01")
    assert "couldn't find product code FER-NPK-01" in r["reply"] and "FER-NPK-001" in r["reply"] and r["products"] == []
    assert chat.say("FER-NPK-001")["products"][0]["sku"] == "FER-NPK-001"


def test_a_correction_is_said_aloud(chat):
    assert 'I read "vermicompst" as "vermicompost"' in chat.say("vermicompst")["reply"]
