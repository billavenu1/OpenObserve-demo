-- Acme Insights demo data: a small sales schema for the SQL analyst agent
-- and a docs table for the RAG agent.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE SCHEMA sales;

CREATE TABLE sales.regions (id serial PRIMARY KEY, name text NOT NULL);
INSERT INTO sales.regions (name) VALUES ('North'), ('South'), ('East'), ('West'), ('Central');

CREATE TABLE sales.products (
  id serial PRIMARY KEY, name text NOT NULL, category text NOT NULL, price numeric(10,2) NOT NULL);
INSERT INTO sales.products (name, category, price)
SELECT 'Product ' || g, (ARRAY['Hardware','Software','Services','Support'])[1 + g % 4], (10 + random() * 990)::numeric(10,2)
FROM generate_series(1, 200) g;

CREATE TABLE sales.orders (
  id bigserial PRIMARY KEY,
  region_id int REFERENCES sales.regions(id),
  product_id int REFERENCES sales.products(id),
  quantity int NOT NULL,
  ordered_at timestamptz NOT NULL);
INSERT INTO sales.orders (region_id, product_id, quantity, ordered_at)
SELECT 1 + (random() * 4)::int, 1 + (random() * 199)::int, 1 + (random() * 20)::int,
       now() - (random() * interval '365 days')
FROM generate_series(1, 200000);
CREATE INDEX orders_ordered_at_idx ON sales.orders (ordered_at);
CREATE INDEX orders_region_idx ON sales.orders (region_id);

CREATE TABLE public.docs (
  id serial PRIMARY KEY, title text NOT NULL, body text NOT NULL,
  embedding vector(8),
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || body)) STORED);
CREATE INDEX docs_tsv_idx ON public.docs USING gin (tsv);
INSERT INTO public.docs (title, body) VALUES
 ('Refund policy', 'Customers can request a refund within 30 days of purchase for hardware and software.'),
 ('Support tiers', 'Support is offered in basic, business and enterprise tiers with different response times.'),
 ('Regional targets', 'Each region has a quarterly revenue target set by the sales leadership team.'),
 ('Discount rules', 'Discounts above 20 percent need approval from the regional sales director.'),
 ('Services pricing', 'Professional services are billed per day and include onboarding and training.'),
 ('Churn definition', 'A customer counts as churned after 90 days without an order or active subscription.'),
 ('Data retention', 'Order data is kept for seven years for audit and compliance purposes.'),
 ('Product categories', 'Products are grouped into hardware, software, services and support categories.');
