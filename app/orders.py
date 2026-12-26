"""Quotes, orders, cancellations and returns."""

import json
import math
from datetime import date, datetime, timedelta

from . import policy as P
from .errors import ApiError

NEXT_STATUS = {"placed": "packed", "packed": "shipped", "shipped": "delivered"}


def now_ist() -> datetime:
    return datetime.now(P.IST)


def get_row(conn, table: str, key: str, value):
    row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (value,)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", f"No record {value} in {table}.")
    return row


def delivery_area(pincode: str) -> dict:
    """The primary warehouse and zone for a pincode."""
    if not (len(pincode) == 6 and pincode.isascii() and pincode.isdigit()):
        raise ApiError(422, "bad_pincode", "A pincode has six digits.")
    prefix = next((pincode[:n] for n in (2, 1) if pincode[:n] in P.WAREHOUSE_BY_PREFIX), None)
    if prefix is None:
        raise ApiError(422, "not_serviceable", f"We do not deliver to {pincode}.")
    warehouse = P.WAREHOUSE_BY_PREFIX[prefix]
    if pincode.startswith(P.REMOTE_PREFIXES):
        zone = "remote"
    else:
        zone = "local" if pincode.startswith(P.LOCAL_PREFIX[warehouse]) else "regional"
    return {"pincode": pincode, "warehouse_id": warehouse, "zone": zone, "days": P.DELIVERY_DAYS[zone],
            "cod": zone != "remote"}


def arrival(zone: str, now: datetime) -> date:
    dispatch = now.date() + timedelta(days=0 if now.hour < P.DISPATCH_CUTOFF_HOUR else 1)
    return dispatch + timedelta(days=P.DELIVERY_DAYS[zone])


def usable_batches(conn, sku: str, warehouse_id: str, today: date) -> list:
    """Batches that may be dispatched, earliest expiry first."""
    shelf_days = get_row(conn, "products", "sku", sku)["shelf_days"]
    earliest = today + timedelta(days=math.ceil(shelf_days * P.MIN_SHELF_LIFE_LEFT))
    return conn.execute(
        "SELECT * FROM batches WHERE sku = ? AND warehouse_id = ? AND status = 'active' AND qty > 0"
        " AND expires_on >= ? ORDER BY expires_on, code",
        (sku, warehouse_id, earliest.isoformat()),
    ).fetchall()


def available(conn, sku: str, warehouse_id: str, today: date) -> int:
    return sum(b["qty"] for b in usable_batches(conn, sku, warehouse_id, today))


def shipping_fee(weight_kg: float, zone: str, goods_value: int) -> int:
    if zone != "remote" and goods_value >= P.FREE_SHIPPING_MIN and weight_kg <= P.FREE_SHIPPING_MAX_KG:
        return 0
    fee = next((f for limit, f in P.SHIPPING_SLABS if weight_kg <= limit), None)
    if fee is None:
        fee = math.ceil(weight_kg * P.SHIPPING_PER_KG_ABOVE_SLABS)
    return fee + (P.REMOTE_SURCHARGE if zone == "remote" else 0)


def coupon_discount(conn, code: str | None, customer, lines: list[dict], subtotal: int, now: datetime) -> int:
    if not code:
        return 0
    rule = P.COUPONS.get(code)
    if rule is None:
        raise ApiError(422, "coupon_unknown", f"Coupon {code} does not exist.")
    if now.month not in rule.get("months", range(1, 13)):
        raise ApiError(422, "coupon_out_of_season", f"Coupon {code} is not active this month.")
    if rule.get("business") and customer["kind"] != "business":
        raise ApiError(422, "coupon_business_only", f"Coupon {code} is for business accounts.")
    if rule.get("first_order") and conn.execute(
        "SELECT 1 FROM orders WHERE customer_id = ? AND status != 'cancelled'", (customer["id"],)
    ).fetchone():
        raise ApiError(422, "coupon_first_order_only", f"Coupon {code} is for a first order.")
    category = rule.get("category")
    base = sum(l["qty"] * l["price"] for l in lines if category in (None, l["category"]))
    if base < rule["min"]:
        what = f"{category} worth" if category else "an order of"
        raise ApiError(422, "coupon_minimum", f"Coupon {code} needs {what} at least ₹{rule['min']}.")
    return rule["flat"] if "flat" in rule else min(base * rule["percent"] // 100, rule["cap"])


def pick_warehouse(conn, lines: list[dict], area: dict, today: date) -> tuple[str, str]:
    """One order ships from one warehouse: the primary one, else any that holds everything."""
    primary = area["warehouse_id"]
    fresh = any(l["category"] == "fresh-produce" for l in lines)
    candidates = [primary]
    if not fresh:  # fresh produce never travels outside its own region
        candidates += [r["id"] for r in conn.execute("SELECT id FROM warehouses WHERE id != ? ORDER BY id", (primary,))]
    for warehouse in candidates:
        if all(available(conn, l["sku"], warehouse, today) >= l["qty"] for l in lines):
            zone = area["zone"] if warehouse == primary or area["zone"] == "remote" else "national"
            return warehouse, zone
    short = [l["sku"] for l in lines if all(available(conn, l["sku"], w, today) < l["qty"] for w in candidates)]
    detail = f"Not enough stock for: {', '.join(short)}." if short else "No single warehouse holds every item."
    raise ApiError(409, "insufficient_stock", detail)


def quote(conn, req: dict, now: datetime | None = None) -> dict:
    now = now or now_ist()
    customer = get_row(conn, "customers", "id", req["customer_id"])
    area = delivery_area(req.get("pincode") or customer["pincode"])
    wanted: dict[str, int] = {}
    for item in req["items"]:
        wanted[item["sku"]] = wanted.get(item["sku"], 0) + item["qty"]
    lines = []
    for sku, qty in wanted.items():
        p = get_row(conn, "products", "sku", sku)
        lines.append({"sku": sku, "name": p["name"], "category": p["category"], "qty": qty,
                      "price": p["price"], "weight_kg": p["weight_kg"]})
    categories = {l["category"] for l in lines}
    payment = req["payment"]

    if area["zone"] == "remote" and categories & P.REMOTE_BLOCKED:
        raise ApiError(422, "zone_restricted", "Crop protection and fresh produce are not delivered to remote zones.")
    if "crop-protection" in categories and not req.get("label_ack"):
        raise ApiError(422, "label_ack_required",
                       "Set label_ack once the buyer confirms they are 18 or older and will follow the label.")
    warehouse, zone = pick_warehouse(conn, lines, area, now.date())

    subtotal = sum(l["qty"] * l["price"] for l in lines)
    if subtotal < P.MIN_ORDER:
        raise ApiError(422, "below_minimum", f"The minimum order is ₹{P.MIN_ORDER}.")
    discount = coupon_discount(conn, req.get("coupon"), customer, lines, subtotal, now)
    points = req.get("points", 0)
    if points:
        if points < P.POINTS_MIN_REDEEM or points > customer["points"]:
            raise ApiError(422, "points_invalid",
                           f"Redeem at least {P.POINTS_MIN_REDEEM} points and no more than the balance.")
        if points > (subtotal - discount) * P.POINTS_MAX_SHARE:
            raise ApiError(422, "points_over_limit", "Points can cover at most 20% of the goods value.")
    goods = subtotal - discount - points
    weight = round(sum(l["qty"] * l["weight_kg"] for l in lines), 2)
    shipping = shipping_fee(weight, zone, goods)
    cod_fee = P.COD_FEE if payment == "cod" else 0
    total = goods + shipping + cod_fee

    if payment == "cod":
        if zone == "remote" or "fresh-produce" in categories:
            raise ApiError(422, "cod_unavailable", "Cash on delivery is not offered for remote zones or fresh produce.")
        if total > P.COD_MAX:
            raise ApiError(422, "cod_limit", f"Cash on delivery is limited to ₹{P.COD_MAX}.")
    if payment == "credit":
        if customer["kind"] != "business":
            raise ApiError(422, "credit_unavailable", "Credit is for approved business accounts.")
        if customer["credit_used"] + total > customer["credit_limit"]:
            raise ApiError(422, "credit_limit", "This order would exceed the credit limit.")

    return {"customer_id": customer["id"], "pincode": area["pincode"], "warehouse_id": warehouse, "zone": zone,
            "items": lines, "weight_kg": weight, "subtotal": subtotal, "coupon": req.get("coupon"),
            "discount": discount, "points_used": points, "shipping": shipping, "cod_fee": cod_fee, "total": total,
            "payment": payment, "deliver_by": arrival(zone, now).isoformat()}


def place(conn, req: dict, key: str | None = None, now: datetime | None = None) -> dict:
    now = now or now_ist()
    body = json.dumps(req, sort_keys=True)
    if key:
        previous = conn.execute("SELECT id, request_json FROM orders WHERE idempotency_key = ?", (key,)).fetchone()
        if previous:
            if previous["request_json"] != body:
                raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was used for a different order.")
            return get_order(conn, previous["id"])
    q = quote(conn, req, now)
    cur = conn.execute(
        "INSERT INTO orders (customer_id, status, payment, pincode, warehouse_id, zone, subtotal, coupon, discount,"
        " points_used, shipping, cod_fee, total, created_at, deliver_by, idempotency_key, request_json)"
        " VALUES (?, 'placed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (q["customer_id"], q["payment"], q["pincode"], q["warehouse_id"], q["zone"], q["subtotal"], q["coupon"],
         q["discount"], q["points_used"], q["shipping"], q["cod_fee"], q["total"], now.isoformat(),
         q["deliver_by"], key, body),
    )
    order_id = f"TA-{1000 + cur.lastrowid}"
    conn.execute("UPDATE orders SET id = ? WHERE seq = ?", (order_id, cur.lastrowid))
    for line in q["items"]:
        conn.execute("INSERT INTO order_items VALUES (?, ?, ?, ?)", (order_id, line["sku"], line["qty"], line["price"]))
        left = line["qty"]
        for batch in usable_batches(conn, line["sku"], q["warehouse_id"], now.date()):
            take = min(left, batch["qty"])
            conn.execute("UPDATE batches SET qty = qty - ? WHERE code = ?", (take, batch["code"]))
            conn.execute("INSERT INTO allocations VALUES (?, ?, ?)", (order_id, batch["code"], take))
            left -= take
            if not left:
                break
    credit = q["total"] if q["payment"] == "credit" else 0
    conn.execute("UPDATE customers SET points = points - ?, credit_used = credit_used + ? WHERE id = ?",
                 (q["points_used"], credit, q["customer_id"]))
    return get_order(conn, order_id)


def get_order(conn, order_id: str) -> dict:
    order = dict(get_row(conn, "orders", "id", order_id))
    for private in ("seq", "idempotency_key", "request_json"):
        order.pop(private)
    order["items"] = [dict(r) for r in conn.execute(
        "SELECT i.sku, p.name, p.category, i.qty, i.price FROM order_items i JOIN products p USING (sku)"
        " WHERE order_id = ?", (order_id,))]
    order["batches"] = [dict(r) for r in conn.execute(
        "SELECT b.sku, a.batch_code, a.qty FROM allocations a JOIN batches b ON b.code = a.batch_code"
        " WHERE order_id = ?", (order_id,))]
    order["returns"] = [dict(r) for r in conn.execute(
        "SELECT id, sku, qty, reason, refund, points_restored, created_at FROM returns WHERE order_id = ?",
        (order_id,))]
    return order


def cancel(conn, order_id: str) -> dict:
    order = get_row(conn, "orders", "id", order_id)
    if order["status"] not in ("placed", "packed"):
        raise ApiError(409, "cannot_cancel", f"An order that is {order['status']} cannot be cancelled.")
    fee = P.CANCEL_FEE_AFTER_PACKING if order["status"] == "packed" else 0
    refund = 0 if order["payment"] == "cod" else max(order["total"] - fee, 0)
    conn.execute("UPDATE batches SET qty = batches.qty + a.n FROM"
                 " (SELECT batch_code, SUM(qty) n FROM allocations WHERE order_id = ? GROUP BY batch_code) a"
                 " WHERE code = a.batch_code", (order_id,))
    conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
    conn.execute("UPDATE customers SET points = points + ?, credit_used = credit_used - ? WHERE id = ?",
                 (order["points_used"], refund if order["payment"] == "credit" else 0, order["customer_id"]))
    return {"order_id": order_id, "status": "cancelled", "fee": 0 if order["payment"] == "cod" else fee,
            "refund": refund, "refund_business_days": P.REFUND_DAYS[order["payment"]] if refund else 0}


def points_for(conn, customer_id: str, amount: int) -> int:
    tier = get_row(conn, "customers", "id", customer_id)["tier"]
    return int(amount // P.POINTS_RUPEES * P.POINTS_MULTIPLIER[tier])


def advance(conn, order_id: str, status: str, now: datetime | None = None) -> dict:
    now = now or now_ist()
    order = get_row(conn, "orders", "id", order_id)
    if NEXT_STATUS.get(order["status"]) != status:
        raise ApiError(409, "bad_transition", f"An order cannot go from {order['status']} to {status}.")
    conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    if status == "delivered":
        goods = order["subtotal"] - order["discount"] - order["points_used"]
        conn.execute("UPDATE orders SET delivered_at = ? WHERE id = ?", (now.isoformat(), order_id))
        conn.execute("UPDATE customers SET points = points + ? WHERE id = ?",
                     (points_for(conn, order["customer_id"], goods), order["customer_id"]))
    return get_order(conn, order_id)


def request_return(conn, order_id: str, sku: str, qty: int, reason: str, unopened: bool,
                   now: datetime | None = None) -> dict:
    now = now or now_ist()
    order = get_row(conn, "orders", "id", order_id)
    if order["status"] != "delivered":
        raise ApiError(409, "not_delivered", "Only a delivered order can be returned.")
    item = conn.execute("SELECT * FROM order_items WHERE order_id = ? AND sku = ?", (order_id, sku)).fetchone()
    if item is None:
        raise ApiError(404, "not_found", f"{sku} is not in order {order_id}.")
    done = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM returns WHERE order_id = ? AND sku = ?",
                        (order_id, sku)).fetchone()[0]
    if qty > item["qty"] - done:
        raise ApiError(409, "quantity_exceeded", f"Only {item['qty'] - done} of {sku} can still be returned.")

    category = get_row(conn, "products", "sku", sku)["category"]
    age = now - datetime.fromisoformat(order["delivered_at"])
    if reason == "changed_mind":
        days = P.RETURN_DAYS[category]
        if days is None:
            raise ApiError(422, "not_returnable", f"Change-of-mind returns are not accepted for {category}.")
        if not unopened:
            raise ApiError(422, "opened", "A change-of-mind return must be unopened and unused.")
        window, pickup = timedelta(days=days), P.RETURN_PICKUP_FEE
    else:
        window = timedelta(hours=P.CLAIM_HOURS_FRESH if category == "fresh-produce" else P.CLAIM_HOURS)
        pickup = 0
    if age > window:
        raise ApiError(422, "window_closed", "The return or claim window for this item has closed.")

    share = qty * item["price"] / order["subtotal"]
    goods = order["subtotal"] - order["discount"] - order["points_used"]
    paid = math.floor(share * goods)
    refund, points_back = max(paid - pickup, 0), math.floor(share * order["points_used"])
    conn.execute("INSERT INTO returns (order_id, sku, qty, reason, refund, points_restored, created_at)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?)", (order_id, sku, qty, reason, refund, points_back, now.isoformat()))
    change = points_back - points_for(conn, order["customer_id"], paid)
    credit = refund if order["payment"] == "credit" else 0
    conn.execute("UPDATE customers SET points = MAX(points + ?, 0), credit_used = MAX(credit_used - ?, 0)"
                 " WHERE id = ?", (change, credit, order["customer_id"]))
    return {"order_id": order_id, "sku": sku, "qty": qty, "reason": reason, "pickup_fee": pickup, "refund": refund,
            "points_restored": points_back, "refund_business_days": P.REFUND_DAYS[order["payment"]]}
