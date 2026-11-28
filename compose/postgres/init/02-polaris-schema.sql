-- Polaris does not create its schema; the admin-tool bootstrap fills it.
\connect polaris
CREATE SCHEMA IF NOT EXISTS polaris_schema;
