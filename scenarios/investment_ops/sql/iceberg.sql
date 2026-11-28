-- Iceberg tables in the Polaris catalog, reached in Trino as `lakehouse`.
-- Recreated on every seed run (DDL here through Trino; data appended with pyiceberg).
--
--   lakehouse.warehouse : analytical history and precomputed analytics (one year)
--   lakehouse.archive   : cold history before the ops window, partitioned by year
--
-- Warehouse dimensions duplicate ops reference data on purpose: the same concept
-- is served by more than one asset, which source-binding ranking must choose between.
-- Namespace retention is set as Polaris namespace properties by the seed.

DROP SCHEMA IF EXISTS lakehouse.warehouse CASCADE;
DROP SCHEMA IF EXISTS lakehouse.archive CASCADE;
CREATE SCHEMA lakehouse.warehouse;
CREATE SCHEMA lakehouse.archive;

-- warehouse ------------------------------------------------------------------

CREATE TABLE lakehouse.warehouse.dim_portfolio (
  portfolio_id     varchar NOT NULL,
  portfolio_name   varchar NOT NULL,
  mandate_id       varchar NOT NULL,
  mandate_name     varchar NOT NULL,
  tenant_id        varchar NOT NULL,
  tenant_name      varchar NOT NULL,
  business_line_id varchar NOT NULL,
  strategy         varchar NOT NULL,
  base_currency    varchar NOT NULL
);

CREATE TABLE lakehouse.warehouse.dim_instrument (
  instrument_id varchar NOT NULL,
  ticker        varchar,
  name          varchar NOT NULL,
  asset_class   varchar NOT NULL,
  issuer        varchar NOT NULL,
  country       varchar NOT NULL,
  currency      varchar NOT NULL,
  sector        varchar
);

CREATE TABLE lakehouse.warehouse.dim_custodian (
  custodian_id varchar NOT NULL,
  name         varchar NOT NULL,
  country      varchar NOT NULL
);

CREATE TABLE lakehouse.warehouse.nav_daily (
  portfolio_id varchar NOT NULL,
  as_of_date   date NOT NULL,
  nav          decimal(20, 2) NOT NULL,
  daily_return double NOT NULL
)
WITH (partitioning = ARRAY['month(as_of_date)']);

CREATE TABLE lakehouse.warehouse.position_snapshot (
  portfolio_id      varchar NOT NULL,
  instrument_id     varchar NOT NULL,
  as_of_date        date NOT NULL,
  quantity          decimal(20, 4) NOT NULL,
  price             decimal(18, 6) NOT NULL,
  market_value_base decimal(20, 2) NOT NULL
)
WITH (partitioning = ARRAY['as_of_date']);

CREATE TABLE lakehouse.warehouse.portfolio_performance (
  portfolio_id     varchar NOT NULL,
  as_of_date       date NOT NULL,
  period           varchar NOT NULL,
  portfolio_return double NOT NULL,
  benchmark_return double NOT NULL,
  active_return    double NOT NULL
);

CREATE TABLE lakehouse.warehouse.portfolio_risk (
  portfolio_id   varchar NOT NULL,
  as_of_date     date NOT NULL,
  volatility_ann double NOT NULL,
  var_95_1d      decimal(20, 2) NOT NULL,
  max_drawdown   double NOT NULL
);

CREATE TABLE lakehouse.warehouse.exposure (
  portfolio_id varchar NOT NULL,
  as_of_date   date NOT NULL,
  dimension    varchar NOT NULL,
  bucket       varchar NOT NULL,
  weight       double NOT NULL
);

CREATE TABLE lakehouse.warehouse.settlement_fail_rate (
  custodian_id      varchar NOT NULL,
  month             date NOT NULL,
  settled_or_failed integer NOT NULL,
  fails             integer NOT NULL,
  fail_rate         double NOT NULL
);

CREATE TABLE lakehouse.warehouse.compliance_breach_summary (
  mandate_id varchar NOT NULL,
  month      date NOT NULL,
  checks     integer NOT NULL,
  warnings   integer NOT NULL,
  breaches   integer NOT NULL
);

-- archive ----------------------------------------------------------------------

CREATE TABLE lakehouse.archive.trades (
  trade_id      varchar NOT NULL,
  portfolio_id  varchar NOT NULL,
  instrument_id varchar NOT NULL,
  side          varchar NOT NULL,
  quantity      decimal(20, 4) NOT NULL,
  price         decimal(18, 6) NOT NULL,
  currency      varchar NOT NULL,
  trade_date    date NOT NULL,
  settle_date   date NOT NULL,
  status        varchar NOT NULL,
  counterparty  varchar NOT NULL,
  custodian_id  varchar NOT NULL
)
WITH (partitioning = ARRAY['year(trade_date)']);

CREATE TABLE lakehouse.archive.compliance_checks (
  check_id   varchar NOT NULL,
  trade_id   varchar NOT NULL,
  rule_code  varchar NOT NULL,
  result     varchar NOT NULL,
  checked_at timestamp(6) with time zone NOT NULL,
  notes      varchar
)
WITH (partitioning = ARRAY['year(checked_at)']);

CREATE TABLE lakehouse.archive.prices_daily (
  instrument_id varchar NOT NULL,
  price_date    date NOT NULL,
  close_price   decimal(18, 4) NOT NULL,
  currency      varchar NOT NULL
)
WITH (partitioning = ARRAY['year(price_date)']);
