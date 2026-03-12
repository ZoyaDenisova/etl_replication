# Фоновая репликация PostgreSQL -> MongoDB

Проект поднимает:
- `postgres` — основная реляционная БД
- `mongo` — целевая NoSQL БД
- `replicator` — фоновый ETL-воркер, запускаемый по cron

## Что реализовано

- персистентные контейнеры через именованные volumes
- источник данных: PostgreSQL
- реплика: MongoDB
- связь `customers (1) -> orders (N)`
- фоновая синхронизация по cron
- преобразование структуры данных из нормализованной в денормализованную
- хранение watermark последней синхронизации в MongoDB
- идемпотентная запись заказов без дублей
- конфигурация через `.env`

## Структура MongoDB

```json
{
  "_id": 1,
  "name": "Иван Петров",
  "email": "ivan@example.com",
  "created_at": "2026-03-12T10:00:00Z",
  "synced_at": "2026-03-12T10:05:00Z",
  "orders": [
    {
      "order_id": 1,
      "product": "Ноутбук",
      "amount": 75000.0,
      "status": "completed",
      "placed_at": "2026-03-12T10:00:00Z",
      "updated_at": "2026-03-12T10:00:00Z"
    }
  ]
}
```

## Запуск

1. Скопировать файл окружения:

```bash
cp .env.example .env
```

2. При необходимости заменить пароли в `.env`.

3. Запустить сервисы:
_______________
(ПОТОМ УДАЛАЛИТЬ, нужно для очистки кеша)
```bash
docker compose down
docker compose build --no-cache replicator
```
_________________
```bash
docker compose up -d --build
```

4. Проверить логи ETL:

```bash
docker compose logs -f replicator
```

## Проверка репликации

Добавить запись в PostgreSQL:

```bash
docker exec -it etl_postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

Пример SQL:

```sql
INSERT INTO customers (name, email) VALUES ('Тестовый клиент', 'test@example.com');
INSERT INTO orders (customer_id, product, amount, status)
VALUES ((SELECT id FROM customers WHERE email = 'test@example.com'), 'SSD', 9999.99, 'pending');
```

Проверить MongoDB:

```bash
docker exec -it etl_mongo mongosh \
  --username "$MONGO_INITDB_ROOT_USERNAME" \
  --password "$MONGO_INITDB_ROOT_PASSWORD" \
  --authenticationDatabase admin
```

Команды в `mongosh`:

```javascript
use replica
db.customers_replica.find().pretty()
db.sync_state.find().pretty()
```

## Генерация большого объёма данных

Скрипт `etl/generate_data.py` генерирует большой объём данных.

Пример запуска из контейнера `replicator`:

```bash
docker compose exec replicator env \
  GEN_CUSTOMERS=100000 \
  GEN_ORDERS_MIN=5 \
  GEN_ORDERS_MAX=5 \
  python /app/generate_data.py
```

Это даст около 500000 заказов.

## Как работает ETL

1. Читается watermark последней синхронизации из `mongo.sync_state`
2. Из PostgreSQL выбираются:
   - новые `customers` по `created_at`
   - новые или изменённые `orders` по `updated_at`
3. В MongoDB создаётся или обновляется документ покупателя
4. Заказ вставляется в массив `orders` после удаления предыдущей версии по `order_id`
5. Новый watermark сохраняется в `sync_state`

## Почему нет дублей

Для каждого изменённого заказа ETL делает:
- `$pull` старой версии заказа по `order_id`
- `$push` новой версии заказа

Повторный запуск с тем же набором данных не создаёт дубликаты.
