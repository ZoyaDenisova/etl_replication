# Фоновая репликация PostgreSQL -> MongoDB

Проект поднимает:
- `postgres` - источник (реляционная БД)
- `mongo` - реплика (NoSQL БД)
- `replicator` - фоновый ETL-воркер по cron

## Соответствие заданию

- Подняты 2 персистентных контейнера БД: PostgreSQL и MongoDB
- PostgreSQL используется как источник, MongoDB как реплика
- Реализован фоновый ETL-скрипт с запуском по cron
- Выполнено преобразование данных из нормализованной реляционной схемы в денормализованные MongoDB-документы

## Дополнительно реализовано:
- many-to-many: orders <-> products через order_products
- конфигурация через .env
- soft delete через deleted_at
- идемпотентная репликация без дублей

## Схема PostgreSQL

- `customers`:
  - `id`, `name`, `email`, `created_at`, `updated_at`, `deleted_at`
- `products`:
  - `id`, `name`, `created_at`, `updated_at`, `deleted_at`
- `orders`:
  - `id`, `customer_id`, `amount`, `status`, `created_at`, `updated_at`, `deleted_at`
- `order_products`:
  - `id`, `order_id`, `product_id`, `quantity`, `unit_price`, `created_at`, `updated_at`, `deleted_at`

## Структура документа MongoDB

```json
{
  "_id": 1,
  "name": "Ivan Petrov",
  "email": "ivan@example.com",
  "created_at": "2026-03-13T10:00:00Z",
  "updated_at": "2026-03-13T10:05:00Z",
  "deleted_at": null,
  "synced_at": "2026-03-13T10:06:00Z",
  "orders": [
    {
      "order_id": 10,
      "amount": 76500.0,
      "status": "completed",
      "placed_at": "2026-03-13T10:01:00Z",
      "updated_at": "2026-03-13T10:05:00Z",
      "deleted_at": null,
      "items": [
        {
          "line_id": 100,
          "product_id": 5,
          "product_name": "Laptop",
          "quantity": 1,
          "unit_price": 75000.0,
          "line_total": 75000.0,
          "created_at": "2026-03-13T10:01:00Z",
          "updated_at": "2026-03-13T10:05:00Z",
          "deleted_at": null,
          "product_deleted_at": null
        }
      ]
    }
  ]
}
```

## Запуск

1. Скопировать `.env`:

```bash
cp .env.example .env
```

2. Заменить пароли в `.env`.

3. Поднять сервисы:

```bash
docker compose up -d --build
```

4. Логи ETL:

```bash
docker compose logs -f replicator
```

## Проверка репликации

Подключение к PostgreSQL:

```bash
docker exec -it etl_postgres sh -lc 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Пример insert:

```sql
INSERT INTO customers (name, email) VALUES ('Test User', 'test@example.com');
INSERT INTO products (name) VALUES ('Dock Station') ON CONFLICT (name) DO NOTHING;

INSERT INTO orders (customer_id, amount, status)
VALUES ((SELECT id FROM customers WHERE email = 'test@example.com'), 12999.99, 'pending')
RETURNING id;

INSERT INTO order_products (order_id, product_id, quantity, unit_price)
VALUES (
  <ORDER_ID>,
  (SELECT id FROM products WHERE name = 'Dock Station'),
  1,
  12999.99
);
```

Проверка в MongoDB:

```bash
docker exec -it etl_mongo sh -lc 'mongosh --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'
```

```javascript
use replica
db.customers_replica.find().pretty()
db.sync_state.find().pretty()
```

## Soft delete

Примеры:

```sql
UPDATE orders SET deleted_at = NOW() WHERE id = <ORDER_ID>;
UPDATE order_products SET deleted_at = NOW() WHERE id = <LINE_ID>;
UPDATE products SET deleted_at = NOW() WHERE id = <PRODUCT_ID>;
UPDATE customers SET deleted_at = NOW() WHERE id = <CUSTOMER_ID>;
```

После очередного запуска ETL `deleted_at` появится в документах MongoDB.

## Генерация большого объема данных

Скрипт `etl/generate_data.py` генерирует:
- клиентов
- заказы
- товарные позиции заказов (`order_products`)

Пример:

```bash
docker compose exec replicator sh -lc 'GEN_CUSTOMERS=100000 GEN_ORDERS_MIN=5 GEN_ORDERS_MAX=5 GEN_ITEMS_MIN=1 GEN_ITEMS_MAX=2 python /app/generate_data.py'
```

Это дает около `500000` заказов и дополнительные позиции заказов.
