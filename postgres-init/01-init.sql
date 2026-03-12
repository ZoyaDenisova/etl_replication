CREATE TABLE IF NOT EXISTS customers (
    id          BIGSERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    email       VARCHAR(150) UNIQUE NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS orders (
    id           BIGSERIAL PRIMARY KEY,
    customer_id  BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    product      VARCHAR(200) NOT NULL,
    amount       NUMERIC(10, 2) NOT NULL CHECK (amount >= 0),
    status       VARCHAR(50) NOT NULL DEFAULT 'pending',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_orders_updated_at ON orders(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_customers_created_at ON customers(created_at, id);

CREATE OR REPLACE FUNCTION set_orders_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_set_orders_updated_at ON orders;
CREATE TRIGGER trg_set_orders_updated_at
BEFORE UPDATE ON orders
FOR EACH ROW
EXECUTE FUNCTION set_orders_updated_at();

INSERT INTO customers (name, email)
VALUES
    ('Иван Петров', 'ivan@example.com'),
    ('Мария Сидорова', 'maria@example.com')
ON CONFLICT (email) DO NOTHING;

INSERT INTO orders (customer_id, product, amount, status)
SELECT c.id, x.product, x.amount, x.status
FROM (
    VALUES
        ('ivan@example.com', 'Ноутбук', 75000.00::numeric, 'completed'),
        ('ivan@example.com', 'Мышь', 1500.00::numeric, 'pending'),
        ('maria@example.com', 'Монитор', 35000.00::numeric, 'shipped')
) AS x(email, product, amount, status)
JOIN customers c ON c.email = x.email
WHERE NOT EXISTS (
    SELECT 1
    FROM orders o
    WHERE o.customer_id = c.id
      AND o.product = x.product
      AND o.amount = x.amount
      AND o.status = x.status
);
