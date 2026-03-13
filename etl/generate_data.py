from __future__ import annotations

import os
import random
from datetime import UTC, datetime

import psycopg

CUSTOMER_COUNT = int(os.getenv("GEN_CUSTOMERS", "100000"))
ORDERS_PER_CUSTOMER_MIN = int(os.getenv("GEN_ORDERS_MIN", "3"))
ORDERS_PER_CUSTOMER_MAX = int(os.getenv("GEN_ORDERS_MAX", "7"))
ITEMS_PER_ORDER_MIN = int(os.getenv("GEN_ITEMS_MIN", "1"))
ITEMS_PER_ORDER_MAX = int(os.getenv("GEN_ITEMS_MAX", "3"))
BATCH_SIZE = int(os.getenv("GEN_BATCH_SIZE", "5000"))

PRODUCTS = [
    "Laptop",
    "Mouse",
    "Keyboard",
    "Monitor",
    "Speakers",
    "SSD",
    "Webcam",
    "Router",
    "Headphones",
    "Microphone",
]
STATUSES = ["pending", "completed", "shipped", "cancelled"]


def get_conn() -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "postgres"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=os.getenv("POSTGRES_DB", "shop"),
        user=os.getenv("POSTGRES_USER", "app_user"),
        password=os.getenv("POSTGRES_PASSWORD", "change_me_postgres"),
    )


def current_dt() -> datetime:
    return datetime.now(UTC)


def chunked(seq: list, size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def insert_orders_batch(cur: psycopg.Cursor, orders: list[tuple[int, float, str, datetime, datetime]]) -> list[int]:
    customer_ids = [row[0] for row in orders]
    amounts = [row[1] for row in orders]
    statuses = [row[2] for row in orders]
    created_at_values = [row[3] for row in orders]
    updated_at_values = [row[4] for row in orders]

    cur.execute(
        """
        WITH payload AS (
            SELECT *
            FROM unnest(
                %(customer_ids)s::bigint[],
                %(amounts)s::numeric[],
                %(statuses)s::text[],
                %(created_at_values)s::timestamptz[],
                %(updated_at_values)s::timestamptz[]
            ) AS t(customer_id, amount, status, created_at, updated_at)
        )
        INSERT INTO orders (customer_id, amount, status, created_at, updated_at)
        SELECT customer_id, amount, status, created_at, updated_at
        FROM payload
        RETURNING id
        """,
        {
            "customer_ids": customer_ids,
            "amounts": amounts,
            "statuses": statuses,
            "created_at_values": created_at_values,
            "updated_at_values": updated_at_values,
        },
    )
    return [row[0] for row in cur.fetchall()]


def main() -> None:
    customers = []
    for i in range(CUSTOMER_COUNT):
        created_at = current_dt()
        customers.append((f"Customer {i}", f"customer_{i}@example.com", created_at, created_at))

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO products (name) VALUES (%s) ON CONFLICT (name) DO NOTHING",
                [(name,) for name in PRODUCTS],
            )

            for part in chunked(customers, BATCH_SIZE):
                cur.executemany(
                    """
                    INSERT INTO customers (name, email, created_at, updated_at)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (email) DO NOTHING
                    """,
                    part,
                )

            cur.execute("SELECT id FROM customers WHERE email LIKE 'customer_%@example.com' ORDER BY id")
            customer_ids = [row[0] for row in cur.fetchall()]

            cur.execute("SELECT id FROM products ORDER BY id")
            product_ids = [row[0] for row in cur.fetchall()]

            pending_orders: list[tuple[int, float, str, datetime, datetime]] = []
            for customer_id in customer_ids:
                for _ in range(random.randint(ORDERS_PER_CUSTOMER_MIN, ORDERS_PER_CUSTOMER_MAX)):
                    created_at = current_dt()
                    pending_orders.append(
                        (
                            customer_id,
                            round(random.uniform(500.0, 150000.0), 2),
                            random.choice(STATUSES),
                            created_at,
                            created_at,
                        )
                    )
                    if len(pending_orders) >= BATCH_SIZE:
                        inserted_order_ids = insert_orders_batch(cur, pending_orders)
                        insert_order_items(cur, inserted_order_ids, product_ids)
                        pending_orders.clear()

            if pending_orders:
                inserted_order_ids = insert_orders_batch(cur, pending_orders)
                insert_order_items(cur, inserted_order_ids, product_ids)


def insert_order_items(cur: psycopg.Cursor, order_ids: list[int], product_ids: list[int]) -> None:
    rows = []
    max_items = min(ITEMS_PER_ORDER_MAX, len(product_ids))
    min_items = min(ITEMS_PER_ORDER_MIN, max_items)
    for order_id in order_ids:
        item_count = random.randint(min_items, max_items)
        selected_product_ids = random.sample(product_ids, item_count)
        for product_id in selected_product_ids:
            created_at = current_dt()
            quantity = random.randint(1, 4)
            unit_price = round(random.uniform(300.0, 80000.0), 2)
            rows.append(
                (
                    order_id,
                    product_id,
                    quantity,
                    unit_price,
                    created_at,
                    created_at,
                )
            )

    if rows:
        cur.executemany(
            """
            INSERT INTO order_products (order_id, product_id, quantity, unit_price, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (order_id, product_id) DO NOTHING
            """,
            rows,
        )


if __name__ == "__main__":
    main()
