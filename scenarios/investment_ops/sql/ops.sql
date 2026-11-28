-- ops: transactional "hot" current state. Recreated on every seed run.
-- Schemas are domain-shaped so the catalog and Trino see meaningful names.

DROP SCHEMA IF EXISTS reference, trading, custody, compliance, deals, security CASCADE;
CREATE SCHEMA reference;
CREATE SCHEMA trading;
CREATE SCHEMA custody;
CREATE SCHEMA compliance;
CREATE SCHEMA deals;
CREATE SCHEMA security;

COMMENT ON SCHEMA deals IS
  'Private side of the wall. Contains MNPI. Not granted to trino_connector, so Trino cannot federate it.';

CREATE TABLE reference.business_line (
  business_line_id text PRIMARY KEY,
  name             text NOT NULL,
  wall_side        text NOT NULL CHECK (wall_side IN ('public', 'private'))
);

CREATE TABLE reference.tenant (
  tenant_id text PRIMARY KEY,
  name      text NOT NULL,
  domicile  text    NOT NULL
);

CREATE TABLE reference.mandate (
  mandate_id       text PRIMARY KEY,
  tenant_id        text NOT NULL REFERENCES reference.tenant,
  business_line_id text NOT NULL REFERENCES reference.business_line,
  name             text NOT NULL,
  strategy         text NOT NULL,
  base_currency    text    NOT NULL,
  benchmark        text
);

CREATE TABLE reference.staff (
  staff_id         text PRIMARY KEY,
  full_name        text NOT NULL,
  persona          text NOT NULL
                   CHECK (persona IN ('analyst', 'portfolio_manager', 'operations', 'compliance')),
  business_line_id text REFERENCES reference.business_line  -- null = above the wall
);

CREATE TABLE reference.custodian (
  custodian_id text PRIMARY KEY,
  name         text NOT NULL,
  country      text    NOT NULL
);

CREATE TABLE reference.portfolio (
  portfolio_id   text PRIMARY KEY,
  mandate_id     text NOT NULL REFERENCES reference.mandate,
  name           text NOT NULL,
  manager_id     text NOT NULL REFERENCES reference.staff,
  custodian_id   text NOT NULL REFERENCES reference.custodian,
  inception_date date NOT NULL
);

CREATE TABLE reference.instrument (
  instrument_id text PRIMARY KEY,
  ticker        text,
  name          text NOT NULL,
  asset_class   text NOT NULL CHECK (asset_class IN ('equity', 'govt_bond', 'corp_bond', 'loan')),
  issuer        text NOT NULL,
  country       text    NOT NULL,
  currency      text    NOT NULL,
  sector        text,
  maturity_date date,
  coupon        numeric(6, 3)  -- coupon for bonds, margin over base rate for loans
);

-- Synthetic PII.
CREATE TABLE reference.client_contact (
  contact_id text PRIMARY KEY,
  tenant_id  text NOT NULL REFERENCES reference.tenant,
  full_name  text NOT NULL,
  role       text NOT NULL,
  email      text NOT NULL,
  phone      text NOT NULL
);

CREATE TABLE trading.position (
  portfolio_id       text NOT NULL REFERENCES reference.portfolio,
  instrument_id      text NOT NULL REFERENCES reference.instrument,
  quantity           numeric(20, 4) NOT NULL,
  price              numeric(18, 6) NOT NULL,
  market_value_local numeric(20, 2) NOT NULL,
  market_value_base  numeric(20, 2) NOT NULL,
  as_of_date         date NOT NULL,
  PRIMARY KEY (portfolio_id, instrument_id)
);

CREATE TABLE trading.trade (
  trade_id      text PRIMARY KEY,
  portfolio_id  text NOT NULL REFERENCES reference.portfolio,
  instrument_id text NOT NULL REFERENCES reference.instrument,
  side          text NOT NULL CHECK (side IN ('buy', 'sell')),
  quantity      numeric(20, 4) NOT NULL,
  price         numeric(18, 6) NOT NULL,
  currency      text    NOT NULL,
  trade_date    date NOT NULL,
  settle_date   date NOT NULL,
  status        text NOT NULL CHECK (status IN ('pending', 'settled', 'failed', 'cancelled')),
  counterparty  text NOT NULL
);
CREATE INDEX ON trading.trade (portfolio_id, trade_date);

CREATE TABLE custody.custody_account (
  account_id     text PRIMARY KEY,
  portfolio_id   text NOT NULL REFERENCES reference.portfolio,
  custodian_id   text NOT NULL REFERENCES reference.custodian,
  account_number text NOT NULL,
  opened_date    date NOT NULL
);

CREATE TABLE custody.settlement (
  settlement_id text PRIMARY KEY,
  trade_id      text NOT NULL REFERENCES trading.trade,
  custodian_id  text NOT NULL REFERENCES reference.custodian,
  status        text NOT NULL CHECK (status IN ('pending', 'settled', 'failed')),
  expected_date date NOT NULL,
  actual_date   date,
  fail_reason   text
);

CREATE TABLE compliance.restricted_list (
  instrument_id  text NOT NULL REFERENCES reference.instrument,
  issuer         text NOT NULL,
  reason         text NOT NULL,
  restricted_for text NOT NULL REFERENCES reference.business_line,
  added_date     date NOT NULL,
  PRIMARY KEY (instrument_id, restricted_for)
);

CREATE TABLE compliance.compliance_check (
  check_id   text PRIMARY KEY,
  trade_id   text NOT NULL REFERENCES trading.trade,
  rule_code  text NOT NULL,
  result     text NOT NULL CHECK (result IN ('pass', 'warning', 'breach')),
  checked_at timestamptz NOT NULL,
  notes      text
);

CREATE TABLE deals.deal_pipeline (
  deal_id              text PRIMARY KEY,
  business_line_id     text NOT NULL REFERENCES reference.business_line,
  borrower             text NOT NULL,
  linked_public_issuer text,  -- set when the borrower has public securities (wall crossing)
  facility_type        text NOT NULL,
  amount               numeric(20, 2) NOT NULL,
  currency             text    NOT NULL,
  stage                text NOT NULL,
  expected_close       date NOT NULL,
  mnpi                 boolean NOT NULL
);

-- =============================================================================
-- Row-level security: the source enforces its own access.
--
-- security.principal_scope is the source's own entitlement table, seeded from the
-- scenario. A scope row covers a whole business line (mandate_id null) or a
-- single mandate. Every principal in play must cover a row for it to be visible:
-- when an agent acts on behalf of a user (seam.actor set), visibility is the
-- intersection of the user's scope and the agent's ceiling.
--
-- Principal resolution: seam.principal if set, else the session's login role.
-- Callers using app_tool are trusted to set seam.* from a verified token.
-- =============================================================================

CREATE TABLE security.principal_scope (
  principal_id     text NOT NULL,
  principal_type   text NOT NULL CHECK (principal_type IN ('user', 'agent', 'service')),
  business_line_id text NOT NULL REFERENCES reference.business_line,
  mandate_id       text REFERENCES reference.mandate,  -- null = whole business line
  UNIQUE NULLS NOT DISTINCT (principal_id, business_line_id, mandate_id)
);

CREATE FUNCTION security.current_principals() RETURNS text[]
LANGUAGE sql STABLE AS $$
  SELECT array_remove(ARRAY[
    coalesce(nullif(current_setting('seam.principal', true), ''), session_user::text),
    nullif(current_setting('seam.actor', true), '')
  ], NULL)
$$;

-- Each principal must have a scope row covering the mandate.
CREATE FUNCTION security.can_see_mandate(m text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT NOT EXISTS (
    SELECT 1 FROM unnest(security.current_principals()) AS p(id)
    WHERE NOT EXISTS (
      SELECT 1
      FROM security.principal_scope s
      JOIN reference.mandate md ON md.mandate_id = m
      WHERE s.principal_id = p.id
        AND (s.mandate_id = m
             OR (s.mandate_id IS NULL AND s.business_line_id = md.business_line_id))
    )
  )
$$;

-- Business-line-wide data (the deal pipeline) needs a whole-line scope.
CREATE FUNCTION security.can_see_business_line(bl text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT NOT EXISTS (
    SELECT 1 FROM unnest(security.current_principals()) AS p(id)
    WHERE NOT EXISTS (
      SELECT 1 FROM security.principal_scope s
      WHERE s.principal_id = p.id AND s.business_line_id = bl AND s.mandate_id IS NULL
    )
  )
$$;

CREATE FUNCTION security.can_see_portfolio(pid text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT coalesce((SELECT security.can_see_mandate(p.mandate_id)
                   FROM reference.portfolio p WHERE p.portfolio_id = pid), false)
$$;

CREATE FUNCTION security.can_see_trade(tid text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT coalesce((SELECT security.can_see_portfolio(t.portfolio_id)
                   FROM trading.trade t WHERE t.trade_id = tid), false)
$$;

-- Client PII: visible to principals who can see at least one of the tenant's mandates.
CREATE FUNCTION security.can_see_tenant(tid text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT EXISTS (SELECT 1 FROM reference.mandate m
                 WHERE m.tenant_id = tid AND security.can_see_mandate(m.mandate_id))
$$;

ALTER TABLE reference.mandate          ENABLE ROW LEVEL SECURITY;
ALTER TABLE reference.portfolio        ENABLE ROW LEVEL SECURITY;
ALTER TABLE reference.client_contact   ENABLE ROW LEVEL SECURITY;
ALTER TABLE trading.position           ENABLE ROW LEVEL SECURITY;
ALTER TABLE trading.trade              ENABLE ROW LEVEL SECURITY;
ALTER TABLE custody.custody_account    ENABLE ROW LEVEL SECURITY;
ALTER TABLE custody.settlement         ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance.compliance_check ENABLE ROW LEVEL SECURITY;
ALTER TABLE deals.deal_pipeline        ENABLE ROW LEVEL SECURITY;

CREATE POLICY scoped ON reference.mandate        FOR SELECT USING (security.can_see_mandate(mandate_id));
CREATE POLICY scoped ON reference.portfolio      FOR SELECT USING (security.can_see_mandate(mandate_id));
CREATE POLICY scoped ON reference.client_contact FOR SELECT USING (security.can_see_tenant(tenant_id));
CREATE POLICY scoped ON trading.position         FOR SELECT USING (security.can_see_portfolio(portfolio_id));
CREATE POLICY scoped ON trading.trade            FOR SELECT USING (security.can_see_portfolio(portfolio_id));
CREATE POLICY scoped ON custody.custody_account  FOR SELECT USING (security.can_see_portfolio(portfolio_id));
CREATE POLICY scoped ON custody.settlement       FOR SELECT USING (security.can_see_trade(trade_id));
CREATE POLICY scoped ON compliance.compliance_check FOR SELECT USING (security.can_see_trade(trade_id));
CREATE POLICY scoped ON deals.deal_pipeline      FOR SELECT USING (security.can_see_business_line(business_line_id));

-- Grants. Read-only everywhere; RLS decides which rows.
-- trino_connector is not granted deals: the virtual layer covers part of the estate.
GRANT USAGE ON SCHEMA reference, trading, custody, compliance TO trino_connector, app_tool, datahub_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA reference, trading, custody, compliance
  TO trino_connector, app_tool, datahub_reader;
GRANT USAGE ON SCHEMA deals TO app_tool, datahub_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA deals TO app_tool, datahub_reader;
GRANT USAGE ON SCHEMA security TO trino_connector, app_tool, datahub_reader;
