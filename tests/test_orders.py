from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from app import orders, policy
from app.db import connect
from app.errors import ApiError

ADMIN = {"X-Admin-Key": "test-key"}


def body(*items, customer="CUST-001", payment="upi", **extra):
    return {"customer_id": customer, "payment": payment,
            "items": [{"sku": s, "qty": q} for s, q in items], **extra}


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def stock(client, sku, warehouse):
    return next(s["available"] for s in client.get(f"/products/{sku}").json()["stock"]
                if s["warehouse_id"] == warehouse)


def deliver(client, order_id):
    for status in ("packed", "shipped", "delivered"):
        r = client.post(f"/admin/orders/{order_id}/status", json={"status": status}, headers=ADMIN)
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("items, customer, shipping", [
    ([("TLS-SPR-001", 1)], "CUST-001", 0),       # over 1,499 and light
    ([("SED-WHT-001", 1)], "CUST-001", 249),     # over 1,499 but 40 kg
    ([("FED-CTL-001", 20)], "CUST-004", 2500),   # 1,000 kg at 2.50
    ([("TLS-HOE-001", 1)], "CUST-005", 249),     # 99 + 150 remote
    ([("SPC-COR-001", 2)], "CUST-001", 49),
    ([("FER-VRM-001", 1)], "CUST-001", 99),      # exactly 25 kg
])
def test_shipping_examples(client, items, customer, shipping):
    r = client.post("/orders/quote", json=body(*items, customer=customer))
    assert r.json()["shipping"] == shipping


@pytest.mark.parametrize("pincode, warehouse, zone", [
    ("226001", "LKO", "local"), ("110001", "LKO", "regional"), ("302001", "IDR", "regional"),
    ("400001", "NSK", "regional"), ("452001", "IDR", "local"), ("600001", "GNT", "regional"),
    ("795001", "LKO", "remote"), ("744101", "LKO", "remote"), ("190001", "LKO", "remote"),
])
def test_delivery_zones(client, pincode, warehouse, zone):
    area = client.get(f"/delivery/{pincode}").json()
    assert (area["warehouse_id"], area["zone"]) == (warehouse, zone)


def test_bad_pincodes(client):
    error(client.get("/delivery/12"), 422, "bad_pincode")
    error(client.get("/delivery/999999"), 422, "not_serviceable")


@pytest.mark.parametrize("request_body, code", [
    (body(("SPC-COR-001", 1)), "below_minimum"),
    (body(("CRP-NEO-001", 1)), "label_ack_required"),
    (body(("CRP-NEO-001", 1), customer="CUST-005", label_ack=True), "zone_restricted"),
    (body(("TLS-HOE-001", 1), customer="CUST-005", payment="cod"), "cod_unavailable"),
    (body(("FRS-ONI-001", 1), customer="CUST-003", payment="cod"), "cod_unavailable"),
    (body(("IRR-DRP-001", 1), payment="cod"), "cod_limit"),
    (body(("TLS-SPR-001", 1), payment="credit"), "credit_unavailable"),
    (body(("IRR-DRP-001", 10), customer="CUST-004", payment="credit"), "credit_limit"),
    (body(("TLS-SPR-001", 1), coupon="NOPE"), "coupon_unknown"),
    (body(("TLS-SPR-001", 1), coupon="FIRST100"), "coupon_first_order_only"),
    (body(("TLS-SPR-001", 1), coupon="BULK5"), "coupon_business_only"),
    (body(("TLS-SPR-001", 1), points=50), "points_invalid"),
    (body(("TLS-SPR-001", 1), points=999), "points_invalid"),
    (body(("TLS-SIC-001", 2), points=100), "points_over_limit"),
])
def test_rules_refuse(client, request_body, code):
    error(client.post("/orders/quote", json=request_body), 422, code)


def test_season_and_coupon_cap(client):
    with connect() as conn:
        req = body(("SED-WHT-001", 3), coupon="RABI10")
        quote = orders.quote(conn, req, datetime(2026, 11, 5, 10, tzinfo=policy.IST))
        assert quote["discount"] == 300
        with pytest.raises(ApiError, match="not active"):
            orders.quote(conn, req, datetime(2026, 6, 5, 10, tzinfo=policy.IST))


def test_dispatch_cutoff(client):
    with connect() as conn:
        day = orders.now_ist().replace(minute=0)
        for hour, days in ((13, 1), (14, 2)):
            q = orders.quote(conn, body(("TLS-SPR-001", 1)), day.replace(hour=hour))
            assert q["deliver_by"] == (day.date() + timedelta(days=days)).isoformat()


def test_fresh_never_falls_back_but_other_goods_do(client):
    error(client.post("/orders/quote", json=body(("FRS-GRP-001", 2), customer="CUST-006")), 409, "insufficient_stock")
    q = client.post("/orders/quote", json=body(("CRP-PHR-001", 1), customer="CUST-006", label_ack=True)).json()
    assert q["zone"] == "national" and q["warehouse_id"] != "IDR"


def test_order_uses_earliest_expiry_and_cancel_restores(client):
    before = stock(client, "GRN-RIC-001", "LKO")  # batches of 112 and 168
    order = client.post("/orders", json=body(("GRN-RIC-001", 120), points=100)).json()
    batches = [client.get(f"/batches/{b['batch_code']}").json() for b in order["batches"]]
    assert [b["qty"] for b in order["batches"]] == [112, 8]
    assert batches[0]["expires_on"] < batches[1]["expires_on"]
    assert stock(client, "GRN-RIC-001", "LKO") == before - 120
    cancelled = client.post(f"/orders/{order['id']}/cancel").json()
    assert cancelled["fee"] == 0 and cancelled["refund"] == order["total"]
    assert stock(client, "GRN-RIC-001", "LKO") == before
    error(client.post(f"/orders/{order['id']}/cancel"), 409, "cannot_cancel")


def test_points_spent_and_restored(client):
    start = client.get("/customers/CUST-001").json()["points"]
    order = client.post("/orders", json=body(("TLS-SPR-001", 1), points=100)).json()
    assert client.get("/customers/CUST-001").json()["points"] == start - 100
    client.post(f"/orders/{order['id']}/cancel")
    assert client.get("/customers/CUST-001").json()["points"] == start


def test_packed_cancel_fee_and_credit_release(client):
    used = client.get("/customers/CUST-004").json()["credit_used"]
    assert used == 30810
    r = client.post("/orders/TA-1004/cancel").json()
    assert (r["fee"], r["refund"]) == (50, 30760)
    assert client.get("/customers/CUST-004").json()["credit_used"] == 50
    error(client.post("/orders/TA-1002/cancel"), 409, "cannot_cancel")


def test_idempotency(client):
    headers = {"Idempotency-Key": "abc"}
    first = client.post("/orders", json=body(("TLS-HOE-001", 1)), headers=headers).json()
    again = client.post("/orders", json=body(("TLS-HOE-001", 1)), headers=headers).json()
    assert first["id"] == again["id"]
    assert stock(client, "TLS-HOE-001", "LKO") == 24  # 26 less the seeded order and this one
    error(client.post("/orders", json=body(("TLS-HOE-001", 2)), headers=headers), 409, "idempotency_conflict")


def test_concurrent_orders_cannot_oversell(client):
    # Stock is 12, 10, 8 and 9 pumps, so orders of 5 can succeed 2 + 2 + 1 + 1 = 6 times.
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: client.post("/orders", json=body(("IRR-PMP-001", 5))).status_code, range(16)))
    assert set(codes) == {201, 409}
    left = {w: stock(client, "IRR-PMP-001", w) for w in ("LKO", "IDR", "NSK", "GNT")}
    assert codes.count(201) == 6 and left == {"LKO": 2, "IDR": 0, "NSK": 3, "GNT": 4}


def test_delivery_earns_points_and_return_removes_them(client):
    start = client.get("/customers/CUST-001").json()["points"]
    order = client.post("/orders", json=body(("TLS-SPR-001", 1))).json()
    deliver(client, order["id"])
    assert client.get("/customers/CUST-001").json()["points"] == start + 51
    url, item = f"/orders/{order['id']}/returns", {"sku": "TLS-SPR-001", "qty": 1, "reason": "changed_mind"}
    error(client.post(url, json=item), 422, "opened")
    r = client.post(url, json={**item, "unopened": True})
    assert r.status_code == 201 and r.json()["refund"] == 3450 - 99
    assert client.get("/customers/CUST-001").json()["points"] == start
    error(client.post(url, json={**item, "unopened": True}), 409, "quantity_exceeded")


def test_return_windows(client):
    old = {"sku": "FER-VRM-001", "qty": 1, "reason": "changed_mind", "unopened": True}
    error(client.post("/orders/TA-1006/returns", json=old), 422, "window_closed")
    neem = {"sku": "CRP-NEO-001", "qty": 1, "reason": "changed_mind", "unopened": True}
    error(client.post("/orders/TA-1008/returns", json=neem), 422, "not_returnable")
    r = client.post("/orders/TA-1008/returns", json={**neem, "reason": "damaged"}).json()
    assert (r["refund"], r["pickup_fee"]) == (520, 0)
    error(client.post("/orders/TA-1003/returns", json={**neem, "sku": "FRS-GRP-001"}), 409, "not_delivered")


def test_fresh_claim_window_is_24_hours(client):
    deliver(client, "TA-1003")
    with connect(write=True) as conn:
        later = orders.now_ist() + timedelta(hours=25)
        with pytest.raises(ApiError, match="closed"):
            orders.request_return(conn, "TA-1003", "FRS-GRP-001", 1, "damaged", False, now=later)
