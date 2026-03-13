CREATE TABLE IF NOT EXISTS customers (
    id          BIGSERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    email       VARCHAR(150) UNIQUE NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS products (
    id          BIGSERIAL PRIMARY KEY,
    name        VARCHAR(200) UNIQUE NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS orders (
    id           BIGSERIAL PRIMARY KEY,
    customer_id  BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    amount       NUMERIC(10, 2) NOT NULL CHECK (amount >= 0),
    status       VARCHAR(50) NOT NULL DEFAULT 'pending',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at   TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS order_products (
    id          BIGSERIAL PRIMARY KEY,
    order_id    BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id  BIGINT NOT NULL REFERENCES products(id),
    quantity    INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    unit_price  NUMERIC(10, 2) NOT NULL CHECK (unit_price >= 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at  TIMESTAMPTZ,
    UNIQUE (order_id, product_id)
);

CREATE INDEX IF NOT EXISTS idx_customers_updated_at ON customers(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_products_updated_at ON products(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_orders_updated_at ON orders(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_order_products_updated_at ON order_products(updated_at, id);
CREATE INDEX IF NOT EXISTS idx_order_products_order_id ON order_products(order_id);
CREATE INDEX IF NOT EXISTS idx_order_products_product_id ON order_products(product_id);

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_customers_updated_at ON customers;
CREATE TRIGGER trg_customers_updated_at
BEFORE UPDATE ON customers
FOR EACH ROW
EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_products_updated_at ON products;
CREATE TRIGGER trg_products_updated_at
BEFORE UPDATE ON products
FOR EACH ROW
EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_orders_updated_at ON orders;
CREATE TRIGGER trg_orders_updated_at
BEFORE UPDATE ON orders
FOR EACH ROW
EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_order_products_updated_at ON order_products;
CREATE TRIGGER trg_order_products_updated_at
BEFORE UPDATE ON order_products
FOR EACH ROW
EXECUTE FUNCTION set_updated_at();

INSERT INTO customers (name, email)
VALUES
    ('Ivan Petrov', 'ivan@example.com'),
    ('Maria Sidorova', 'maria@example.com')
ON CONFLICT (email) DO NOTHING;

INSERT INTO products (name)
VALUES
    ('Laptop'),
    ('Mouse'),
    ('Monitor')
ON CONFLICT (name) DO NOTHING;

INSERT INTO orders (customer_id, amount, status)
SELECT c.id, x.amount, x.status
FROM (
    VALUES
        ('ivan@example.com', 76500.00::numeric, 'completed'),
        ('ivan@example.com', 1500.00::numeric, 'pending'),
        ('maria@example.com', 35000.00::numeric, 'shipped')
) AS x(email, amount, status)
JOIN customers c ON c.email = x.email
WHERE NOT EXISTS (
    SELECT 1
    FROM orders o
    WHERE o.customer_id = c.id
      AND o.amount = x.amount
      AND o.status = x.status
);

INSERT INTO order_products (order_id, product_id, quantity, unit_price)
SELECT o.id, p.id, x.quantity, x.unit_price
FROM (
    VALUES
        ('ivan@example.com', 76500.00::numeric, 'completed', 'Laptop', 1, 75000.00::numeric),
        ('ivan@example.com', 76500.00::numeric, 'completed', 'Mouse', 1, 1500.00::numeric),
        ('ivan@example.com', 1500.00::numeric, 'pending', 'Mouse', 1, 1500.00::numeric),
        ('maria@example.com', 35000.00::numeric, 'shipped', 'Monitor', 1, 35000.00::numeric)
) AS x(email, order_amount, order_status, product_name, quantity, unit_price)
JOIN customers c ON c.email = x.email
JOIN products p ON p.name = x.product_name
JOIN LATERAL (
    SELECT id
    FROM orders o
    WHERE o.customer_id = c.id
      AND o.amount = x.order_amount
      AND o.status = x.order_status
    ORDER BY o.id ASC
    LIMIT 1
) o ON true
ON CONFLICT (order_id, product_id) DO NOTHING;
