from __future__ import annotations

import os
import random
from datetime import UTC, datetime, timedelta

import psycopg

CUSTOMER_COUNT = int(os.getenv("GEN_CUSTOMERS", "100000"))
ORDERS_PER_CUSTOMER_MIN = int(os.getenv("GEN_ORDERS_MIN", "3"))
ORDERS_PER_CUSTOMER_MAX = int(os.getenv("GEN_ORDERS_MAX", "7"))
BATCH_SIZE = int(os.getenv("GEN_BATCH_SIZE", "5000"))

PRODUCTS = [
    "Ноутбук",
    "Мышь",
    "Клавиатура",
    "Монитор",
    "Колонки",
    "SSD",
    "Веб-камера",
    "Роутер",
    "Наушники",
    "Микрофон",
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


def random_dt() -> datetime:
    now = datetime.now(UTC)
    delta_days = random.randint(0, 180)
    delta_minutes = random.randint(0, 24 * 60)
    return now - timedelta(days=delta_days, minutes=delta_minutes)


def chunked(seq, size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def main() -> None:
    customers = []
    for i in range(CUSTOMER_COUNT):
        created_at = random_dt()
        customers.append((f"Customer {i}", f"customer_{i}@example.com", created_at))

    with get_conn() as conn:
        with conn.cursor() as cur:
            for part in chunked(customers, BATCH_SIZE):
                cur.executemany(
                    "INSERT INTO customers (name, email, created_at) VALUES (%s, %s, %s) ON CONFLICT (email) DO NOTHING",
                    part,
                )

            cur.execute("SELECT id FROM customers WHERE email LIKE 'customer_%@example.com' ORDER BY id")
            customer_ids = [row[0] for row in cur.fetchall()]

            orders = []
            for customer_id in customer_ids:
                for _ in range(random.randint(ORDERS_PER_CUSTOMER_MIN, ORDERS_PER_CUSTOMER_MAX)):
                    created_at = random_dt()
                    orders.append(
                        (
                            customer_id,
                            random.choice(PRODUCTS),
                            round(random.uniform(500.0, 150000.0), 2),
                            random.choice(STATUSES),
                            created_at,
                            created_at,
                        )
                    )
                    if len(orders) >= BATCH_SIZE:
                        cur.executemany(
                            """
                            INSERT INTO orders (customer_id, product, amount, status, created_at, updated_at)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            """,
                            orders,
                        )
                        orders.clear()

            if orders:
                cur.executemany(
                    """
                    INSERT INTO orders (customer_id, product, amount, status, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    orders,
                )


if __name__ == "__main__":
    main()
