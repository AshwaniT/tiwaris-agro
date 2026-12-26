import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCHEMA = """
CREATE TABLE warehouses (id TEXT PRIMARY KEY, name TEXT, city TEXT, capacity_t INTEGER, cold_t INTEGER);
CREATE TABLE collection_centres (id TEXT PRIMARY KEY, town TEXT, warehouse_id TEXT REFERENCES warehouses, crops TEXT);
CREATE TABLE suppliers (id TEXT PRIMARY KEY, name TEXT, kind TEXT,
    collection_centre_id TEXT REFERENCES collection_centres, lead_days INTEGER);
CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT, category TEXT, brand TEXT, price INTEGER CHECK (price > 0),
    unit TEXT, weight_kg REAL, shelf_days INTEGER, supplier_id TEXT REFERENCES suppliers,
    reorder_point INTEGER, tags TEXT, description TEXT);
CREATE TABLE batches (code TEXT PRIMARY KEY, sku TEXT REFERENCES products, warehouse_id TEXT REFERENCES warehouses,
    qty INTEGER CHECK (qty >= 0), made_on TEXT, expires_on TEXT, status TEXT DEFAULT 'active');
CREATE INDEX batches_by_sku ON batches (sku, warehouse_id, expires_on);
CREATE TABLE customers (id TEXT PRIMARY KEY, name TEXT, kind TEXT, pincode TEXT, tier TEXT,
    points INTEGER CHECK (points >= 0), credit_limit INTEGER, credit_used INTEGER DEFAULT 0);
CREATE TABLE orders (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, customer_id TEXT REFERENCES customers,
    status TEXT, payment TEXT, pincode TEXT, warehouse_id TEXT, zone TEXT, subtotal INTEGER, coupon TEXT,
    discount INTEGER, points_used INTEGER, shipping INTEGER, cod_fee INTEGER, total INTEGER, created_at TEXT,
    deliver_by TEXT, delivered_at TEXT, idempotency_key TEXT UNIQUE, request_json TEXT);
CREATE TABLE order_items (order_id TEXT REFERENCES orders (id), sku TEXT REFERENCES products, qty INTEGER,
    price INTEGER, PRIMARY KEY (order_id, sku));
CREATE TABLE allocations (order_id TEXT REFERENCES orders (id), batch_code TEXT REFERENCES batches, qty INTEGER);
CREATE TABLE returns (id INTEGER PRIMARY KEY, order_id TEXT REFERENCES orders (id), sku TEXT, qty INTEGER,
    reason TEXT, refund INTEGER, points_restored INTEGER, created_at TEXT);
CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, supplier_id TEXT REFERENCES suppliers,
    sku TEXT REFERENCES products, warehouse_id TEXT REFERENCES warehouses, qty INTEGER, status TEXT,
    due_on TEXT, batch_code TEXT);
CREATE VIRTUAL TABLE product_fts USING fts5 (sku UNINDEXED, name, tags, category, brand, description,
    tokenize = 'porter unicode61');
"""

# The ontology. Loaded from data/*.csv at every start, because it holds no customer data.
ONTOLOGY = {
    "product_facts": "sku TEXT PRIMARY KEY REFERENCES products, product_group TEXT, organic TEXT, targets TEXT,"
                     " crops TEXT, soils TEXT, uses TEXT, source TEXT",
    "needs": "id TEXT PRIMARY KEY, words TEXT, unless TEXT, feature TEXT, value TEXT, note TEXT, source TEXT, reviewed TEXT",
    "relations": "sku TEXT REFERENCES products, relation TEXT, other_sku TEXT REFERENCES products, reason TEXT,"
                 " source TEXT, PRIMARY KEY (sku, relation, other_sku)",
    "variants": "sku TEXT PRIMARY KEY REFERENCES products, model TEXT, base_sku TEXT REFERENCES products",
}


def db_path() -> Path:
    return Path(os.environ.get("TIWARIS_DB") or ROOT / "data" / "tiwaris.db")


@contextmanager
def connect(write: bool = False):
    """One connection per request. Writers take the lock first, so stock cannot be sold twice."""
    # FastAPI may open, use and close one request's connection on different threads. Never at the same time, so this is safe.
    conn = sqlite3.connect(db_path(), timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
