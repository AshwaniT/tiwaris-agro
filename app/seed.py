"""Create the demo database. `python -m app.seed` deletes and rebuilds it.

Batch and order dates are relative to the day of seeding, so the stock is fresh after a rebuild.
"""

import csv
import json
from datetime import timedelta

from . import orders, supply
from .db import ONTOLOGY, ROOT, SCHEMA, connect, db_path

# (days ago, final status, request)
ORDERS = [
    (6, "delivered", {"customer_id": "CUST-001", "items": [{"sku": "TLS-SPR-001", "qty": 1}], "payment": "upi"}),
    (2, "shipped", {"customer_id": "CUST-002", "items": [{"sku": "IRR-DRP-001", "qty": 1}], "payment": "card"}),
    (0, "placed", {"customer_id": "CUST-003", "payment": "upi",
                   "items": [{"sku": "FRS-GRP-001", "qty": 2}, {"sku": "FRS-ONI-001", "qty": 1}]}),
    (1, "packed", {"customer_id": "CUST-004", "items": [{"sku": "FED-CTL-001", "qty": 20}], "payment": "credit",
                   "coupon": "BULK5"}),
    (1, "placed", {"customer_id": "CUST-005", "items": [{"sku": "TLS-HOE-001", "qty": 1}], "payment": "upi"}),
    (15, "delivered", {"customer_id": "CUST-001", "items": [{"sku": "FER-VRM-001", "qty": 2}], "payment": "upi"}),
    (4, "cancelled", {"customer_id": "CUST-002", "items": [{"sku": "TLS-TRP-001", "qty": 1}], "payment": "cod"}),
    (4, "delivered", {"customer_id": "CUST-006", "items": [{"sku": "CRP-NEO-001", "qty": 1}], "payment": "cod",
                      "label_ack": True}),
]


def insert(conn, table: str, rows: list[dict]) -> None:
    cols = list(rows[0])
    conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     [tuple(r[c] for c in cols) for r in rows])


def load_ontology(conn) -> None:
    for table, columns in ONTOLOGY.items():
        with (ROOT / "data" / f"{table}.csv").open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute(f"CREATE TABLE {table} ({columns})")
        insert(conn, table, rows)


def seed() -> None:
    now = orders.now_ist()
    network = json.loads((ROOT / "data" / "network.json").read_text(encoding="utf-8"))
    with (ROOT / "data" / "products.csv").open(encoding="utf-8", newline="") as f:
        products = list(csv.DictReader(f))
    stock = [(p["sku"], w, int(p.pop(w)), int(p["shelf_days"])) for p in products for w in ("LKO", "IDR", "NSK", "GNT")]

    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with connect() as conn:
        for statement in filter(str.strip, SCHEMA.split(";")):
            conn.execute(statement)
        for table in ("warehouses", "collection_centres", "suppliers", "customers"):
            insert(conn, table, network[table])
        insert(conn, "products", products)
        load_ontology(conn)
        conn.execute("INSERT INTO product_fts SELECT sku, name, tags, category, brand, description FROM products")
        for sku, warehouse, qty, shelf in stock:
            if qty:  # an older batch and a newer one, so FEFO picking is visible
                older = qty * 2 // 5
                supply.add_batch(conn, sku, warehouse, older, (now - timedelta(days=int(shelf * 0.4))).date())
                supply.add_batch(conn, sku, warehouse, qty - older, (now - timedelta(days=int(shelf * 0.1))).date())
        for days_ago, final, request in ORDERS:
            placed = now - timedelta(days=days_ago)
            order_id = orders.place(conn, request, now=placed)["id"]
            if final == "cancelled":
                orders.cancel(conn, order_id)
                continue
            status = "placed"
            while status != final:
                status = orders.NEXT_STATUS[status]
                orders.advance(conn, order_id, status, now=placed + timedelta(days=3))
        supply.create_purchase_order(conn, "SED-WHT-002", "IDR", 40)
        supply.create_purchase_order(conn, "FED-MIN-001", "NSK", 30)


if __name__ == "__main__":
    seed()
    print(f"Seeded {db_path()}")
