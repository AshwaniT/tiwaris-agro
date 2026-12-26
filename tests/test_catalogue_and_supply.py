import pytest

ADMIN = {"X-Admin-Key": "test-key"}


def skus(client, **params):
    return [p["sku"] for p in client.get("/products", params=params).json()["items"]]


@pytest.mark.parametrize("query, expected", [
    ("haldi", "SPC-TUR-001"), ("tirpal", "TLS-TRP-001"), ("drip kit for one acre", "IRR-DRP-001"),
    ("whitefly", "CRP-STK-001"), ("anar", "FRS-POM-001"), ("basmati rice", "GRN-RIC-001"),
])
def test_search_finds_product_first(client, query, expected):
    assert skus(client, q=query)[0] == expected


def test_search_filters(client):
    assert set(skus(client, q="wheat", category="seeds")) == {"SED-WHT-001", "SED-WHT-002"}
    assert "FRS-MNG-001" not in skus(client, category="fresh-produce", in_stock=True)
    assert "FRS-MNG-001" in skus(client, category="fresh-produce")
    page = client.get("/products", params={"sort": "price_desc", "limit": 1}).json()
    assert page["total"] == 85 and page["items"][0]["sku"] == "IRR-DRP-001"
    assert client.get("/products", params={"category": "nope"}).status_code == 422


@pytest.mark.parametrize("query", ['"', "wheat OR", "a* NEAR(", "!!!", "name:wheat", "గోధుమ"])
def test_search_survives_odd_input(client, query):
    assert client.get("/products", params={"q": query}).status_code == 200
    assert client.get("/wiki/search", params={"q": query}).status_code == 200


def test_documented_search_gaps(client):
    """The search relevance page promises these gaps. Update it if they are fixed."""
    assert skus(client, q="tumeric") == []
    assert "TLS-TRP-001" not in skus(client, q="Protect my crop from getting wet")


def test_admin_is_locked(client, monkeypatch):
    url = "/admin/purchase-orders"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"X-Admin-Key": "wrong"}).status_code == 401
    monkeypatch.delenv("ADMIN_KEY")
    assert client.get(url, headers=ADMIN).status_code == 403


def test_replenishment(client):
    low = {(r["sku"], r["warehouse_id"]): r for r in client.get("/inventory", params={"low_only": True}).json()}
    row = low["SED-WHT-002", "IDR"]
    assert (row["available"], row["suggested_order"]) == (22, 38)
    po = client.post("/admin/purchase-orders", headers=ADMIN,
                     json={"sku": "SED-WHT-002", "warehouse_id": "IDR", "qty": 38}).json()
    url = f"/admin/purchase-orders/{po['id']}/receive"
    received = client.post(url, headers=ADMIN, json={}).json()
    assert client.post(url, headers=ADMIN, json={}).status_code == 409
    stock = client.get("/inventory", params={"sku": "SED-WHT-002"}).json()
    assert next(s["available"] for s in stock if s["warehouse_id"] == "IDR") == 60
    trace = client.get(f"/batches/{received['batch_code']}").json()
    assert trace["supplier"]["id"] == "SUP-005" and trace["collection_centre"] is None


def test_no_fresh_stock_without_cold_storage(client):
    r = client.post("/admin/purchase-orders", headers=ADMIN,
                    json={"sku": "FRS-GRP-001", "warehouse_id": "IDR", "qty": 5})
    assert r.json()["error"]["code"] == "no_cold_storage"


def test_recall_lists_orders_and_stops_sales(client):
    code = next(b["batch_code"] for b in client.get("/orders/TA-1003").json()["batches"] if b["sku"] == "FRS-GRP-001")
    recall = client.post(f"/admin/batches/{code}/quarantine", headers=ADMIN).json()
    assert [o["order_id"] for o in recall["affected_orders"]] == ["TA-1003"]
    assert recall["batch"]["collection_centre"]["id"] == "CC-NPH"
    stock = client.get("/inventory", params={"sku": "FRS-GRP-001"}).json()
    assert next(s["available"] for s in stock if s["warehouse_id"] == "NSK") == 108  # only the newer batch


def test_missing_records(client):
    for url in ("/products/X", "/orders/X", "/customers/X", "/batches/X", "/wiki/docs/X"):
        assert client.get(url).status_code == 404
