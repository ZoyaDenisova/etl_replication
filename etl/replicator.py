from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.errors import PyMongoError


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("replicator")

STATE_ID = "orders_customers_replication"
MIN_WATERMARK = datetime(1970, 1, 1, tzinfo=UTC)
ENTITY_CUSTOMERS = "customers"
ENTITY_PRODUCTS = "products"
ENTITY_ORDERS = "orders"
ENTITY_ORDER_PRODUCTS = "order_products"


@dataclass(frozen=True)
class Settings:
    postgres_host: str
    postgres_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str
    mongo_host: str
    mongo_port: int
    mongo_db: str
    mongo_user: str
    mongo_password: str

    @classmethod
    def from_env(cls) -> "Settings":
        required = {
            "POSTGRES_HOST": os.getenv("POSTGRES_HOST"),
            "POSTGRES_PORT": os.getenv("POSTGRES_PORT"),
            "POSTGRES_DB": os.getenv("POSTGRES_DB"),
            "POSTGRES_USER": os.getenv("POSTGRES_USER"),
            "POSTGRES_PASSWORD": os.getenv("POSTGRES_PASSWORD"),
            "MONGO_HOST": os.getenv("MONGO_HOST"),
            "MONGO_PORT": os.getenv("MONGO_PORT"),
            "MONGO_DB": os.getenv("MONGO_DB"),
            "MONGO_APP_USERNAME": os.getenv("MONGO_APP_USERNAME"),
            "MONGO_APP_PASSWORD": os.getenv("MONGO_APP_PASSWORD"),
        }
        missing = [key for key, value in required.items() if not value]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

        return cls(
            postgres_host=str(required["POSTGRES_HOST"]),
            postgres_port=int(str(required["POSTGRES_PORT"])),
            postgres_db=str(required["POSTGRES_DB"]),
            postgres_user=str(required["POSTGRES_USER"]),
            postgres_password=str(required["POSTGRES_PASSWORD"]),
            mongo_host=str(required["MONGO_HOST"]),
            mongo_port=int(str(required["MONGO_PORT"])),
            mongo_db=str(required["MONGO_DB"]),
            mongo_user=str(required["MONGO_APP_USERNAME"]),
            mongo_password=str(required["MONGO_APP_PASSWORD"]),
        )


@dataclass(frozen=True)
class Cursor:
    ts: datetime
    row_id: int

    @classmethod
    def from_payload(cls, payload: Any, fallback_ts: datetime) -> "Cursor":
        if isinstance(payload, dict):
            raw_ts = payload.get("ts")
            raw_id = payload.get("id", 0)
            ts = parse_ts(raw_ts, fallback_ts)
            try:
                row_id = int(raw_id)
            except (TypeError, ValueError):
                row_id = 0
            return cls(ts=ts, row_id=row_id)
        return cls(ts=fallback_ts, row_id=0)

    def as_payload(self) -> dict[str, Any]:
        return {
            "ts": self.ts.isoformat(),
            "id": self.row_id,
        }


@dataclass(frozen=True)
class SyncState:
    customers: Cursor
    products: Cursor
    orders: Cursor
    order_products: Cursor

    @classmethod
    def from_document(cls, state: dict[str, Any] | None) -> "SyncState":
        state = state or {}
        legacy_ts = parse_ts(state.get("last_sync"), MIN_WATERMARK)
        cursors = state.get("cursors")
        if not isinstance(cursors, dict):
            cursors = {}

        return cls(
            customers=Cursor.from_payload(cursors.get(ENTITY_CUSTOMERS), legacy_ts),
            products=Cursor.from_payload(cursors.get(ENTITY_PRODUCTS), legacy_ts),
            orders=Cursor.from_payload(cursors.get(ENTITY_ORDERS), legacy_ts),
            order_products=Cursor.from_payload(cursors.get(ENTITY_ORDER_PRODUCTS), legacy_ts),
        )

    def as_payload(self) -> dict[str, Any]:
        return {
            ENTITY_CUSTOMERS: self.customers.as_payload(),
            ENTITY_PRODUCTS: self.products.as_payload(),
            ENTITY_ORDERS: self.orders.as_payload(),
            ENTITY_ORDER_PRODUCTS: self.order_products.as_payload(),
        }

    def max_ts(self) -> datetime:
        return max(
            self.customers.ts,
            self.products.ts,
            self.orders.ts,
            self.order_products.ts,
        )


def parse_ts(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return normalize_dt(value)
    if isinstance(value, str):
        try:
            return normalize_dt(datetime.fromisoformat(value))
        except ValueError:
            logger.warning("Invalid watermark timestamp: %r", value)
    return normalize_dt(fallback)


def decimal_to_float(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    return value


def normalize_dt(dt: datetime | None) -> datetime:
    if dt is None:
        return MIN_WATERMARK
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def optional_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return normalize_dt(dt)


def get_postgres_connection(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
        row_factory=dict_row,
    )


def get_mongo_client(settings: Settings) -> MongoClient:
    uri = (
        f"mongodb://{settings.mongo_user}:{settings.mongo_password}"
        f"@{settings.mongo_host}:{settings.mongo_port}/{settings.mongo_db}"
        f"?authSource={settings.mongo_db}"
    )
    return MongoClient(uri, tz_aware=True)


def get_sync_state(state_collection: Collection) -> SyncState:
    state = state_collection.find_one({"_id": STATE_ID}) or {}
    return SyncState.from_document(state)


def fetch_changed_customers(pg_conn: psycopg.Connection, cursor: Cursor) -> list[dict[str, Any]]:
    query = """
        SELECT id, name, email, created_at, updated_at, deleted_at
        FROM customers
        WHERE (updated_at > %(cursor_ts)s)
           OR (updated_at = %(cursor_ts)s AND id > %(cursor_id)s)
        ORDER BY updated_at ASC, id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"cursor_ts": cursor.ts, "cursor_id": cursor.row_id})
        return list(cur.fetchall())


def fetch_changed_products(pg_conn: psycopg.Connection, cursor: Cursor) -> list[dict[str, Any]]:
    query = """
        SELECT id, name, created_at, updated_at, deleted_at
        FROM products
        WHERE (updated_at > %(cursor_ts)s)
           OR (updated_at = %(cursor_ts)s AND id > %(cursor_id)s)
        ORDER BY updated_at ASC, id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"cursor_ts": cursor.ts, "cursor_id": cursor.row_id})
        return list(cur.fetchall())


def fetch_changed_orders(pg_conn: psycopg.Connection, cursor: Cursor) -> list[dict[str, Any]]:
    query = """
        SELECT id, customer_id, amount, status, created_at, updated_at, deleted_at
        FROM orders
        WHERE (updated_at > %(cursor_ts)s)
           OR (updated_at = %(cursor_ts)s AND id > %(cursor_id)s)
        ORDER BY updated_at ASC, id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"cursor_ts": cursor.ts, "cursor_id": cursor.row_id})
        return list(cur.fetchall())


def fetch_changed_order_products(pg_conn: psycopg.Connection, cursor: Cursor) -> list[dict[str, Any]]:
    query = """
        SELECT
            op.id,
            op.order_id,
            op.product_id,
            op.quantity,
            op.unit_price,
            op.created_at,
            op.updated_at,
            op.deleted_at,
            o.customer_id
        FROM order_products op
        JOIN orders o ON o.id = op.order_id
        WHERE (op.updated_at > %(cursor_ts)s)
           OR (op.updated_at = %(cursor_ts)s AND op.id > %(cursor_id)s)
        ORDER BY op.updated_at ASC, op.id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"cursor_ts": cursor.ts, "cursor_id": cursor.row_id})
        return list(cur.fetchall())


def fetch_customer_ids_by_product_ids(
    pg_conn: psycopg.Connection,
    product_ids: set[int],
) -> set[int]:
    if not product_ids:
        return set()

    query = """
        SELECT DISTINCT o.customer_id
        FROM orders o
        JOIN order_products op ON op.order_id = o.id
        WHERE op.product_id = ANY(%(product_ids)s)
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"product_ids": list(product_ids)})
        return {int(row["customer_id"]) for row in cur.fetchall()}


def fetch_customers_by_ids(pg_conn: psycopg.Connection, customer_ids: list[int]) -> list[dict[str, Any]]:
    if not customer_ids:
        return []
    query = """
        SELECT id, name, email, created_at, updated_at, deleted_at
        FROM customers
        WHERE id = ANY(%(customer_ids)s)
        ORDER BY id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"customer_ids": customer_ids})
        return list(cur.fetchall())


def fetch_orders_by_customer_ids(
    pg_conn: psycopg.Connection,
    customer_ids: list[int],
) -> list[dict[str, Any]]:
    if not customer_ids:
        return []
    query = """
        SELECT id, customer_id, amount, status, created_at, updated_at, deleted_at
        FROM orders
        WHERE customer_id = ANY(%(customer_ids)s)
        ORDER BY customer_id ASC, created_at ASC, id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"customer_ids": customer_ids})
        return list(cur.fetchall())


def fetch_order_items_by_customer_ids(
    pg_conn: psycopg.Connection,
    customer_ids: list[int],
) -> list[dict[str, Any]]:
    if not customer_ids:
        return []
    query = """
        SELECT
            o.customer_id,
            op.id,
            op.order_id,
            op.product_id,
            op.quantity,
            op.unit_price,
            op.created_at,
            op.updated_at,
            op.deleted_at,
            p.name AS product_name,
            p.deleted_at AS product_deleted_at
        FROM order_products op
        JOIN orders o ON o.id = op.order_id
        JOIN products p ON p.id = op.product_id
        WHERE o.customer_id = ANY(%(customer_ids)s)
        ORDER BY o.customer_id ASC, op.order_id ASC, op.id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"customer_ids": customer_ids})
        return list(cur.fetchall())


def build_customer_documents(
    pg_conn: psycopg.Connection,
    customer_ids: set[int],
    synced_at: datetime,
) -> dict[int, dict[str, Any]]:
    sorted_customer_ids = sorted(customer_ids)
    if not sorted_customer_ids:
        return {}

    customers = fetch_customers_by_ids(pg_conn, sorted_customer_ids)
    orders = fetch_orders_by_customer_ids(pg_conn, sorted_customer_ids)
    order_items = fetch_order_items_by_customer_ids(pg_conn, sorted_customer_ids)

    docs: dict[int, dict[str, Any]] = {}
    order_lookup: dict[tuple[int, int], dict[str, Any]] = {}

    for customer in customers:
        customer_id = int(customer["id"])
        docs[customer_id] = {
            "_id": customer_id,
            "name": customer["name"],
            "email": customer["email"],
            "created_at": normalize_dt(customer["created_at"]),
            "updated_at": normalize_dt(customer["updated_at"]),
            "deleted_at": optional_dt(customer["deleted_at"]),
            "synced_at": synced_at,
            "orders": [],
        }

    for order in orders:
        customer_id = int(order["customer_id"])
        order_id = int(order["id"])
        customer_doc = docs.get(customer_id)
        if customer_doc is None:
            continue

        order_doc = {
            "order_id": order_id,
            "amount": decimal_to_float(order["amount"]),
            "status": order["status"],
            "placed_at": normalize_dt(order["created_at"]),
            "updated_at": normalize_dt(order["updated_at"]),
            "deleted_at": optional_dt(order["deleted_at"]),
            "items": [],
        }
        customer_doc["orders"].append(order_doc)
        order_lookup[(customer_id, order_id)] = order_doc

    for item in order_items:
        customer_id = int(item["customer_id"])
        order_id = int(item["order_id"])
        order_doc = order_lookup.get((customer_id, order_id))
        if order_doc is None:
            continue

        quantity = int(item["quantity"])
        unit_price = decimal_to_float(item["unit_price"])
        line_total = decimal_to_float(item["unit_price"] * quantity)
        order_doc["items"].append(
            {
                "line_id": int(item["id"]),
                "product_id": int(item["product_id"]),
                "product_name": item["product_name"],
                "quantity": quantity,
                "unit_price": unit_price,
                "line_total": line_total,
                "created_at": normalize_dt(item["created_at"]),
                "updated_at": normalize_dt(item["updated_at"]),
                "deleted_at": optional_dt(item["deleted_at"]),
                "product_deleted_at": optional_dt(item["product_deleted_at"]),
            }
        )

    return docs


def upsert_customer_documents(
    customers_collection: Collection,
    docs: dict[int, dict[str, Any]],
) -> int:
    count = 0
    for customer_id, doc in docs.items():
        customers_collection.replace_one({"_id": customer_id}, doc, upsert=True)
        count += 1
    return count


def extract_cursor(
    rows: list[dict[str, Any]],
    timestamp_field: str,
    id_field: str = "id",
) -> Cursor | None:
    if not rows:
        return None
    last_row = rows[-1]
    return Cursor(
        ts=normalize_dt(last_row[timestamp_field]),
        row_id=int(last_row[id_field]),
    )


def advance_cursor(current: Cursor, extracted: Cursor | None) -> Cursor:
    if extracted is None:
        return current
    if extracted.ts > current.ts:
        return extracted
    if extracted.ts == current.ts and extracted.row_id > current.row_id:
        return extracted
    return current


def calculate_next_sync_state(
    current_state: SyncState,
    changed_customers: list[dict[str, Any]],
    changed_products: list[dict[str, Any]],
    changed_orders: list[dict[str, Any]],
    changed_order_products: list[dict[str, Any]],
) -> SyncState:
    customers_cursor = advance_cursor(
        current_state.customers,
        extract_cursor(changed_customers, "updated_at"),
    )
    products_cursor = advance_cursor(
        current_state.products,
        extract_cursor(changed_products, "updated_at"),
    )
    orders_cursor = advance_cursor(
        current_state.orders,
        extract_cursor(changed_orders, "updated_at"),
    )
    order_products_cursor = advance_cursor(
        current_state.order_products,
        extract_cursor(changed_order_products, "updated_at"),
    )

    return SyncState(
        customers=customers_cursor,
        products=products_cursor,
        orders=orders_cursor,
        order_products=order_products_cursor,
    )


def save_sync_state(state_collection: Collection, state: SyncState) -> None:
    state_collection.update_one(
        {"_id": STATE_ID},
        {
            "$set": {
                "cursors": state.as_payload(),
                "last_sync": state.max_ts().isoformat(),
                "updated_at": datetime.now(UTC),
            }
        },
        upsert=True,
    )


def main() -> int:
    try:
        settings = Settings.from_env()
        synced_at = datetime.now(UTC)

        with get_postgres_connection(settings) as pg_conn, get_mongo_client(settings) as mongo_client:
            mongo_db = mongo_client[settings.mongo_db]
            customers_collection = mongo_db["customers_replica"]
            state_collection = mongo_db["sync_state"]

            sync_state = get_sync_state(state_collection)
            logger.info(
                "Starting replication with cursors: customers=%s/%s products=%s/%s orders=%s/%s order_products=%s/%s",
                sync_state.customers.ts.isoformat(),
                sync_state.customers.row_id,
                sync_state.products.ts.isoformat(),
                sync_state.products.row_id,
                sync_state.orders.ts.isoformat(),
                sync_state.orders.row_id,
                sync_state.order_products.ts.isoformat(),
                sync_state.order_products.row_id,
            )

            changed_customers = fetch_changed_customers(pg_conn, sync_state.customers)
            changed_products = fetch_changed_products(pg_conn, sync_state.products)
            changed_orders = fetch_changed_orders(pg_conn, sync_state.orders)
            changed_order_products = fetch_changed_order_products(pg_conn, sync_state.order_products)

            affected_customer_ids = {int(row["id"]) for row in changed_customers}
            affected_customer_ids.update(int(row["customer_id"]) for row in changed_orders)
            affected_customer_ids.update(int(row["customer_id"]) for row in changed_order_products)

            changed_product_ids = {int(row["id"]) for row in changed_products}
            affected_customer_ids.update(
                fetch_customer_ids_by_product_ids(pg_conn, changed_product_ids)
            )

            customer_docs = build_customer_documents(pg_conn, affected_customer_ids, synced_at)
            replicated_customers = upsert_customer_documents(customers_collection, customer_docs)

            next_sync_state = calculate_next_sync_state(
                sync_state,
                changed_customers,
                changed_products,
                changed_orders,
                changed_order_products,
            )
            save_sync_state(state_collection, next_sync_state)

            logger.info(
                "Replication complete: customers_changed=%s products_changed=%s orders_changed=%s order_products_changed=%s customers_rebuilt=%s",
                len(changed_customers),
                len(changed_products),
                len(changed_orders),
                len(changed_order_products),
                replicated_customers,
            )
            return 0

    except (psycopg.Error, PyMongoError, ValueError) as exc:
        logger.exception("Replication failed: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
