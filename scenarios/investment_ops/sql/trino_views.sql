-- Virtualization layer (the Denodo usage pattern, on Trino).
-- Business-facing logical views in the `virtual` catalog bind logical names to
-- physical tables in Postgres (`ops`) and Iceberg (`lakehouse`). Tools that use
-- this layer query these views, never the physical tables.
--
-- Partial coverage, on purpose: positions, portfolio overview, trade history and
-- settlements are virtualized. Compliance, prices, the deal pipeline and the rest of
-- the warehouse are reached directly (or not at all).
--
-- {{hot_cold_boundary}} is rendered by the seed: the first day held in ops.
-- Views are SECURITY DEFINER, owned by svc_seed (the Denodo pattern: callers are
-- granted views, not base tables). OPA checks the caller on the view itself and the
-- owner on the physical tables underneath.

CREATE SCHEMA IF NOT EXISTS virtual.investment;

-- Single source (ops): current positions with reference data.
CREATE OR REPLACE VIEW virtual.investment.positions SECURITY DEFINER AS
SELECT
  p.portfolio_id,
  pf.name AS portfolio_name,
  m.mandate_id,
  m.tenant_id,
  m.business_line_id,
  i.instrument_id,
  i.ticker,
  i.name AS instrument_name,
  i.asset_class,
  i.issuer,
  i.currency,
  p.quantity,
  p.price,
  p.market_value_base,
  m.base_currency,
  p.as_of_date
FROM ops.trading.position p
JOIN ops.reference.portfolio pf ON pf.portfolio_id = p.portfolio_id
JOIN ops.reference.mandate m ON m.mandate_id = pf.mandate_id
JOIN ops.reference.instrument i ON i.instrument_id = p.instrument_id;

-- Federation: ops reference data joined with the latest Iceberg warehouse analytics.
CREATE OR REPLACE VIEW virtual.investment.portfolio_overview SECURITY DEFINER AS
WITH latest AS (
  SELECT portfolio_id, max(as_of_date) AS as_of_date
  FROM lakehouse.warehouse.nav_daily
  GROUP BY portfolio_id
)
SELECT
  pf.portfolio_id,
  pf.name AS portfolio_name,
  m.mandate_id,
  m.tenant_id,
  m.business_line_id,
  m.base_currency,
  l.as_of_date,
  n.nav,
  perf.portfolio_return AS return_ytd,
  perf.active_return AS active_return_ytd,
  r.volatility_ann,
  r.var_95_1d
FROM ops.reference.portfolio pf
JOIN ops.reference.mandate m ON m.mandate_id = pf.mandate_id
JOIN latest l ON l.portfolio_id = pf.portfolio_id
JOIN lakehouse.warehouse.nav_daily n
  ON n.portfolio_id = l.portfolio_id AND n.as_of_date = l.as_of_date
LEFT JOIN lakehouse.warehouse.portfolio_performance perf
  ON perf.portfolio_id = l.portfolio_id AND perf.as_of_date = l.as_of_date AND perf.period = 'YTD'
LEFT JOIN lakehouse.warehouse.portfolio_risk r
  ON r.portfolio_id = l.portfolio_id AND r.as_of_date = l.as_of_date;

-- Hot/cold blending: current trades from ops UNION archived trades from Iceberg,
-- split at the boundary. Each branch carries its own predicate, so a date filter on
-- the view prunes the other side and pushes down to Postgres and to Iceberg partitions.
CREATE OR REPLACE VIEW virtual.investment.trade_history SECURITY DEFINER AS
SELECT
  trade_id, portfolio_id, instrument_id, side, quantity, price, currency,
  trade_date, settle_date, status, counterparty, 'hot' AS tier
FROM ops.trading.trade
WHERE trade_date >= DATE '{{hot_cold_boundary}}'
UNION ALL
SELECT
  trade_id, portfolio_id, instrument_id, side, quantity, price, currency,
  trade_date, settle_date, status, counterparty, 'cold' AS tier
FROM lakehouse.archive.trades
WHERE trade_date < DATE '{{hot_cold_boundary}}';

-- Federation: live settlements (ops) against each custodian's monthly fail rate (Iceberg).
CREATE OR REPLACE VIEW virtual.investment.settlement_monitor SECURITY DEFINER AS
SELECT
  s.settlement_id,
  t.trade_id,
  t.portfolio_id,
  t.instrument_id,
  t.trade_date,
  s.expected_date,
  s.actual_date,
  s.status,
  s.fail_reason,
  c.custodian_id,
  c.name AS custodian_name,
  f.fail_rate AS custodian_fail_rate_month
FROM ops.custody.settlement s
JOIN ops.trading.trade t ON t.trade_id = s.trade_id
JOIN ops.reference.custodian c ON c.custodian_id = s.custodian_id
LEFT JOIN lakehouse.warehouse.settlement_fail_rate f
  ON f.custodian_id = s.custodian_id AND f.month = date_trunc('month', s.expected_date);
