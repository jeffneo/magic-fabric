-- warehouse: analytical history and precomputed analytics. Recreated on every seed run.
-- Dimensions duplicate ops reference data on purpose: the same concept is served by
-- more than one asset, which is what source-binding ranking has to choose between.

DROP SCHEMA IF EXISTS reference, history, analytics CASCADE;
CREATE SCHEMA reference;
CREATE SCHEMA history;
CREATE SCHEMA analytics;

CREATE TABLE reference.dim_portfolio (
  portfolio_id     text PRIMARY KEY,
  portfolio_name   text NOT NULL,
  mandate_id       text NOT NULL,
  mandate_name     text NOT NULL,
  tenant_id        text NOT NULL,
  tenant_name      text NOT NULL,
  business_line_id text NOT NULL,
  strategy         text NOT NULL,
  base_currency    char(3) NOT NULL
);

CREATE TABLE reference.dim_instrument (
  instrument_id text PRIMARY KEY,
  ticker        text,
  name          text NOT NULL,
  asset_class   text NOT NULL,
  issuer        text NOT NULL,
  country       char(2) NOT NULL,
  currency      char(3) NOT NULL,
  sector        text
);

CREATE TABLE reference.dim_custodian (
  custodian_id text PRIMARY KEY,
  name         text NOT NULL,
  country      char(2) NOT NULL
);

CREATE TABLE history.nav_daily (
  portfolio_id text NOT NULL,
  as_of_date   date NOT NULL,
  nav          numeric(20, 2) NOT NULL,
  daily_return double precision NOT NULL,
  PRIMARY KEY (portfolio_id, as_of_date)
);

CREATE TABLE history.position_snapshot (
  portfolio_id      text NOT NULL,
  instrument_id     text NOT NULL,
  as_of_date        date NOT NULL,
  quantity          numeric(20, 4) NOT NULL,
  price             numeric(18, 6) NOT NULL,
  market_value_base numeric(20, 2) NOT NULL,
  PRIMARY KEY (portfolio_id, instrument_id, as_of_date)
);

CREATE TABLE analytics.portfolio_performance (
  portfolio_id     text NOT NULL,
  as_of_date       date NOT NULL,
  period           text NOT NULL CHECK (period IN ('1M', '3M', 'YTD', '1Y')),
  portfolio_return double precision NOT NULL,
  benchmark_return double precision NOT NULL,
  active_return    double precision NOT NULL,
  PRIMARY KEY (portfolio_id, as_of_date, period)
);

CREATE TABLE analytics.portfolio_risk (
  portfolio_id   text NOT NULL,
  as_of_date     date NOT NULL,
  volatility_ann double precision NOT NULL,
  var_95_1d      numeric(20, 2) NOT NULL,
  max_drawdown   double precision NOT NULL,
  PRIMARY KEY (portfolio_id, as_of_date)
);

CREATE TABLE analytics.exposure (
  portfolio_id text NOT NULL,
  as_of_date   date NOT NULL,
  dimension    text NOT NULL CHECK (dimension IN ('asset_class', 'country', 'currency')),
  bucket       text NOT NULL,
  weight       double precision NOT NULL,
  PRIMARY KEY (portfolio_id, as_of_date, dimension, bucket)
);

CREATE TABLE analytics.settlement_fail_rate (
  custodian_id      text NOT NULL,
  month             date NOT NULL,
  settled_or_failed integer NOT NULL,
  fails             integer NOT NULL,
  fail_rate         double precision NOT NULL,
  PRIMARY KEY (custodian_id, month)
);

CREATE TABLE analytics.compliance_breach_summary (
  mandate_id text NOT NULL,
  month      date NOT NULL,
  checks     integer NOT NULL,
  warnings   integer NOT NULL,
  breaches   integer NOT NULL,
  PRIMARY KEY (mandate_id, month)
);

GRANT USAGE ON SCHEMA reference, history, analytics TO estate_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA reference, history, analytics TO estate_reader;
