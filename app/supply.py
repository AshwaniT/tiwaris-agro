"""Stock, purchase orders, traceability and recalls."""

from datetime import date, timedelta

from . import policy as P
from .errors import ApiError
from .orders import available, get_row, now_ist


def stock_levels(conn, sku: str | None = None, low_only: bool = False) -> list[dict]:
    """Sellable stock for each product and warehouse where the product has been stocked."""
    today = now_ist().date()
    rows = conn.execute(
        "SELECT DISTINCT p.sku, p.name, p.reorder_point, p.supplier_id, b.warehouse_id FROM products p"
        " JOIN batches b USING (sku) WHERE ? IS NULL OR p.sku = ? ORDER BY p.sku, b.warehouse_id", (sku, sku))
    levels = []
    for row in rows.fetchall():
        level = {**dict(row), "available": available(conn, row["sku"], row["warehouse_id"], today)}
        if level["available"] < level["reorder_point"]:
            level["suggested_order"] = level["reorder_point"] * P.REORDER_TARGET_MULTIPLE - level["available"]
        elif low_only:
            continue
        levels.append(level)
    return levels


def create_purchase_order(conn, sku: str, warehouse_id: str, qty: int, today: date | None = None) -> dict:
    today = today or now_ist().date()
    product = get_row(conn, "products", "sku", sku)
    warehouse = get_row(conn, "warehouses", "id", warehouse_id)
    if product["category"] == "fresh-produce" and not warehouse["cold_t"]:
        raise ApiError(422, "no_cold_storage", f"{warehouse['name']} has no cold storage.")
    supplier = get_row(conn, "suppliers", "id", product["supplier_id"])
    cur = conn.execute(
        "INSERT INTO purchase_orders (supplier_id, sku, warehouse_id, qty, status, due_on)"
        " VALUES (?, ?, ?, ?, 'open', ?)",
        (supplier["id"], sku, warehouse_id, qty, (today + timedelta(days=supplier["lead_days"])).isoformat()))
    return dict(get_row(conn, "purchase_orders", "id", cur.lastrowid))


def receive_purchase_order(conn, po_id: int, made_on: date | None = None) -> dict:
    today = now_ist().date()
    made_on = made_on or today
    po = get_row(conn, "purchase_orders", "id", po_id)
    if po["status"] != "open":
        raise ApiError(409, "already_received", f"Purchase order {po_id} is already received.")
    if made_on > today:
        raise ApiError(422, "bad_date", "made_on cannot be in the future.")
    code = add_batch(conn, po["sku"], po["warehouse_id"], po["qty"], made_on)
    conn.execute("UPDATE purchase_orders SET status = 'received', batch_code = ? WHERE id = ?", (code, po_id))
    return dict(get_row(conn, "purchase_orders", "id", po_id))


def add_batch(conn, sku: str, warehouse_id: str, qty: int, made_on: date) -> str:
    product = get_row(conn, "products", "sku", sku)
    number = conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0] + 1
    code = f"B-{warehouse_id}-{made_on:%y%m%d}-{number:04d}"
    conn.execute("INSERT INTO batches (code, sku, warehouse_id, qty, made_on, expires_on) VALUES (?, ?, ?, ?, ?, ?)",
                 (code, sku, warehouse_id, qty, made_on.isoformat(),
                  (made_on + timedelta(days=product["shelf_days"])).isoformat()))
    return code


def trace(conn, code: str) -> dict:
    batch = dict(get_row(conn, "batches", "code", code))
    product = get_row(conn, "products", "sku", batch["sku"])
    supplier = dict(get_row(conn, "suppliers", "id", product["supplier_id"]))
    centre = supplier["collection_centre_id"]
    return {**batch, "product": product["name"], "supplier": supplier,
            "collection_centre": dict(get_row(conn, "collection_centres", "id", centre)) if centre else None}


def quarantine(conn, code: str) -> dict:
    get_row(conn, "batches", "code", code)
    conn.execute("UPDATE batches SET status = 'quarantined' WHERE code = ?", (code,))
    affected = conn.execute(
        "SELECT o.id AS order_id, o.customer_id, o.status, a.qty FROM allocations a JOIN orders o ON o.id = a.order_id"
        " WHERE a.batch_code = ? AND o.status != 'cancelled' ORDER BY o.seq", (code,))
    return {"batch": trace(conn, code), "affected_orders": [dict(r) for r in affected]}
