from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Iterable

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


def get_last_sync(state_collection: Collection) -> datetime:
    state = state_collection.find_one({"_id": STATE_ID}) or {}
    raw_last_sync = state.get("last_sync")

    if isinstance(raw_last_sync, str):
        try:
            return normalize_dt(datetime.fromisoformat(raw_last_sync))
        except ValueError:
            logger.warning("Invalid watermark format in sync_state: %r", raw_last_sync)
            return MIN_WATERMARK

    return normalize_dt(raw_last_sync)


def fetch_new_customers(pg_conn: psycopg.Connection, last_sync: datetime) -> list[dict[str, Any]]:
    query = """
        SELECT id, name, email, created_at
        FROM customers
        WHERE created_at > %(last_sync)s
        ORDER BY created_at ASC, id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"last_sync": last_sync})
        return list(cur.fetchall())


def fetch_changed_orders(pg_conn: psycopg.Connection, last_sync: datetime) -> list[dict[str, Any]]:
    query = """
        SELECT
            o.id,
            o.customer_id,
            o.product,
            o.amount,
            o.status,
            o.created_at,
            o.updated_at,
            c.name AS customer_name,
            c.email AS customer_email,
            c.created_at AS customer_created_at
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        WHERE o.updated_at > %(last_sync)s
        ORDER BY o.updated_at ASC, o.id ASC
    """
    with pg_conn.cursor() as cur:
        cur.execute(query, {"last_sync": last_sync})
        return list(cur.fetchall())


def build_customer_insert_document(_: dict[str, Any], __: datetime) -> dict[str, Any]:
    return {
        "orders": [],
    }


def build_customer_update_fields(customer: dict[str, Any], synced_at: datetime) -> dict[str, Any]:
    return {
        "name": customer["name"],
        "email": customer["email"],
        "created_at": normalize_dt(customer["created_at"]),
        "synced_at": synced_at,
    }


def ensure_customers(
    customers_collection: Collection,
    customer_rows: Iterable[dict[str, Any]],
    synced_at: datetime,
) -> int:
    count = 0
    for customer in customer_rows:
        customers_collection.update_one(
            {"_id": customer["id"]},
            {
                "$setOnInsert": build_customer_insert_document(customer, synced_at),
                "$set": build_customer_update_fields(customer, synced_at),
            },
            upsert=True,
        )
        count += 1
    return count


def transform_order(order: dict[str, Any]) -> dict[str, Any]:
    return {
        "order_id": order["id"],
        "product": order["product"],
        "amount": decimal_to_float(order["amount"]),
        "status": order["status"],
        "placed_at": normalize_dt(order["created_at"]),
        "updated_at": normalize_dt(order["updated_at"]),
    }


def build_order_customer_update_fields(order: dict[str, Any], synced_at: datetime) -> dict[str, Any]:
    return {
        "name": order["customer_name"],
        "email": order["customer_email"],
        "created_at": normalize_dt(order["customer_created_at"]),
        "synced_at": synced_at,
    }


def upsert_orders(
    customers_collection: Collection,
    order_rows: Iterable[dict[str, Any]],
    synced_at: datetime,
) -> int:
    count = 0
    for order in order_rows:
        customer_id = order["customer_id"]

        customers_collection.update_one(
            {"_id": customer_id},
            {
                "$set": build_order_customer_update_fields(order, synced_at),
                "$pull": {"orders": {"order_id": order["id"]}},
            },
            upsert=True,
        )

        customers_collection.update_one(
            {"_id": customer_id},
            {
                "$push": {"orders": transform_order(order)},
                "$set": {"synced_at": synced_at},
            },
            upsert=False,
        )

        count += 1
    return count


def save_last_sync(state_collection: Collection, new_last_sync: datetime) -> None:
    state_collection.update_one(
        {"_id": STATE_ID},
        {
            "$set": {
                # Store ISO string to preserve microseconds and avoid repeated reprocessing.
                "last_sync": normalize_dt(new_last_sync).isoformat(),
                "updated_at": datetime.now(UTC),
            }
        },
        upsert=True,
    )


def calculate_next_watermark(
    last_sync: datetime,
    customers: list[dict[str, Any]],
    orders: list[dict[str, Any]],
) -> datetime:
    watermark = last_sync

    for customer in customers:
        watermark = max(watermark, normalize_dt(customer["created_at"]))

    for order in orders:
        watermark = max(watermark, normalize_dt(order["updated_at"]))

    return watermark


def main() -> int:
    try:
        settings = Settings.from_env()
        synced_at = datetime.now(UTC)

        with get_postgres_connection(settings) as pg_conn, get_mongo_client(settings) as mongo_client:
            mongo_db = mongo_client[settings.mongo_db]
            customers_collection = mongo_db["customers_replica"]
            state_collection = mongo_db["sync_state"]

            last_sync = get_last_sync(state_collection)
            logger.info("Starting replication from watermark=%s", last_sync.isoformat())

            new_customers = fetch_new_customers(pg_conn, last_sync)
            changed_orders = fetch_changed_orders(pg_conn, last_sync)

            inserted_or_updated_customers = ensure_customers(
                customers_collection,
                new_customers,
                synced_at,
            )
            replicated_orders = upsert_orders(
                customers_collection,
                changed_orders,
                synced_at,
            )

            new_watermark = calculate_next_watermark(last_sync, new_customers, changed_orders)
            save_last_sync(state_collection, new_watermark)

            logger.info(
                "Replication complete: customers=%s, orders=%s, next_watermark=%s",
                inserted_or_updated_customers,
                replicated_orders,
                new_watermark.isoformat(),
            )
            return 0

    except (psycopg.Error, PyMongoError, ValueError) as exc:
        logger.exception("Replication failed: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
