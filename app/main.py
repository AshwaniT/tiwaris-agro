import os
import secrets
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import orders, policy, search, supply
from .db import connect, db_path
from .errors import ApiError
from .seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not db_path().exists():
        seed()
    search.load_wiki()
    yield


app = FastAPI(title="Tiwari's Agro API", version="1.0.0", lifespan=lifespan,
              description="Backend for a fictional agro e-commerce company, built for RAG and search demos.")


@app.exception_handler(ApiError)
async def api_error(_: Request, exc: ApiError):
    return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)


def read():
    with connect() as conn:
        yield conn


def write(action, *args, **kwargs):
    """Run a change and commit it before the response is sent."""
    with connect(write=True) as conn:
        return action(conn, *args, **kwargs)


def admin(x_admin_key: Annotated[str | None, Header()] = None):
    expected = os.environ.get("ADMIN_KEY")
    if not expected:
        raise ApiError(403, "admin_disabled", "Set ADMIN_KEY on the server to use admin endpoints.")
    if not secrets.compare_digest((x_admin_key or "").encode(), expected.encode()):
        raise ApiError(401, "bad_admin_key", "Send the admin key in the X-Admin-Key header.")


Read = Annotated[object, Depends(read)]
Qty = Annotated[int, Field(ge=1, le=10000)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(Body):
    sku: str
    qty: Qty


class OrderRequest(Body):
    customer_id: str
    items: list[Item] = Field(min_length=1, max_length=50)
    payment: Literal["upi", "card", "netbanking", "cod", "credit"]
    pincode: str | None = None
    coupon: str | None = None
    points: int = Field(0, ge=0)
    label_ack: bool = Field(False, description="Buyer is 18 or older and will follow the crop-protection label")


class ReturnRequest(Body):
    sku: str
    qty: Qty
    reason: Literal["changed_mind", "damaged", "wrong_item"]
    unopened: bool = False


class StatusChange(Body):
    status: Literal["packed", "shipped", "delivered"]


class PurchaseOrder(Body):
    sku: str
    warehouse_id: str
    qty: Qty


class Receipt(Body):
    made_on: date | None = None


@app.get("/health")
def health(conn: Read):
    return {"status": "ok", "products": conn.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "wiki_docs": len(search.load_wiki())}


# Catalogue
@app.get("/categories")
def categories():
    return [{"id": k, "name": v, "return_days": policy.RETURN_DAYS[k]} for k, v in policy.CATEGORIES.items()]


@app.get("/products")
def products(conn: Read, q: str | None = Query(None, max_length=200), category: str | None = None,
             min_price: int | None = None, max_price: int | None = None, in_stock: bool = False,
             sort: Literal["relevance", "price_asc", "price_desc"] = "relevance",
             limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    if category and category not in policy.CATEGORIES:
        raise ApiError(422, "bad_category", f"Unknown category {category}. See /categories.")
    return search.search_products(conn, q, category, min_price, max_price, in_stock, sort, limit, offset)


@app.get("/products/{sku}")
def product(sku: str, conn: Read):
    return {**dict(orders.get_row(conn, "products", "sku", sku)), "stock": supply.stock_levels(conn, sku)}


@app.get("/delivery/{pincode}")
def delivery(pincode: str):
    return orders.delivery_area(pincode)


# Customers and orders
@app.get("/customers/{customer_id}")
def customer(customer_id: str, conn: Read):
    return dict(orders.get_row(conn, "customers", "id", customer_id))


@app.get("/customers/{customer_id}/orders")
def customer_orders(customer_id: str, conn: Read):
    orders.get_row(conn, "customers", "id", customer_id)
    return [dict(r) for r in conn.execute(
        "SELECT id, status, total, created_at, deliver_by, delivered_at FROM orders WHERE customer_id = ?"
        " ORDER BY seq DESC", (customer_id,))]


@app.post("/orders/quote")
def quote_order(body: OrderRequest, conn: Read):
    return orders.quote(conn, body.model_dump())


@app.post("/orders", status_code=201)
def place_order(body: OrderRequest,
                idempotency_key: Annotated[str | None, Header(max_length=100)] = None):
    return write(orders.place, body.model_dump(), idempotency_key)


@app.get("/orders/{order_id}")
def get_order(order_id: str, conn: Read):
    return orders.get_order(conn, order_id)


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str):
    return write(orders.cancel, order_id)


@app.post("/orders/{order_id}/returns", status_code=201)
def return_item(order_id: str, body: ReturnRequest):
    return write(orders.request_return, order_id, **body.model_dump())


# Supply chain
def table(conn, name: str) -> list[dict]:
    return [dict(r) for r in conn.execute(f"SELECT * FROM {name} ORDER BY id")]


@app.get("/warehouses")
def warehouses(conn: Read):
    return table(conn, "warehouses")


@app.get("/collection-centres")
def collection_centres(conn: Read):
    return table(conn, "collection_centres")


@app.get("/suppliers")
def suppliers(conn: Read):
    return table(conn, "suppliers")


@app.get("/inventory")
def inventory(conn: Read, sku: str | None = None, low_only: bool = False):
    return supply.stock_levels(conn, sku, low_only)


@app.get("/batches/{code}")
def batch(code: str, conn: Read):
    return supply.trace(conn, code)


# Admin
@app.post("/admin/orders/{order_id}/status", dependencies=[Depends(admin)])
def set_status(order_id: str, body: StatusChange):
    return write(orders.advance, order_id, body.status)


@app.get("/admin/purchase-orders", dependencies=[Depends(admin)])
def purchase_orders(conn: Read):
    return table(conn, "purchase_orders")


@app.post("/admin/purchase-orders", status_code=201, dependencies=[Depends(admin)])
def create_po(body: PurchaseOrder):
    return write(supply.create_purchase_order, body.sku, body.warehouse_id, body.qty)


@app.post("/admin/purchase-orders/{po_id}/receive", dependencies=[Depends(admin)])
def receive_po(po_id: int, body: Receipt):
    return write(supply.receive_purchase_order, po_id, body.made_on)


@app.post("/admin/batches/{code}/quarantine", dependencies=[Depends(admin)])
def quarantine(code: str):
    return write(supply.quarantine, code)


# Wiki
@app.get("/wiki/search")
def wiki_search(q: str = Query(min_length=1, max_length=300), limit: int = Query(5, ge=1, le=50),
                include_archived: bool = False):
    return search.search_wiki(q, limit, include_archived)


@app.get("/wiki/docs")
def wiki_docs():
    return [{k: v for k, v in d.items() if k != "body"} for d in search.load_wiki().values()]


@app.get("/wiki/docs/{doc_id}")
def wiki_doc(doc_id: str):
    doc = search.load_wiki().get(doc_id)
    if doc is None:
        raise ApiError(404, "not_found", f"No wiki document {doc_id}.")
    return doc
