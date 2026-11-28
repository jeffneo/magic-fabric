# Trino access control (Trino's OPA plugin calls data.trino.allow / data.trino.batch).
# Every query is checked against the caller's own identity from their JWT.
#
# Baseline only; persona, data-class and jurisdiction rules land in milestone 4.
#   - svc_seed (estate owner) may do anything: it creates the Iceberg tables and views.
#   - svc_datahub reads metadata everywhere, and data only from system.metadata.
#   - Every other authenticated principal is read-only:
#       * virtual   : the logical views (the Denodo-style front door)
#       * lakehouse : Iceberg domains that are reached directly
#     ops is not readable through Trino by callers: direct access to ops goes to
#     Postgres, where row-level security applies. Views are DEFINER views owned by
#     svc_seed, so reading a view needs access to the view only.
package trino

# METADATA
# title: Trino query authorization
# description: Every Trino operation, checked against the caller's own identity.
default allow := false

user := input.context.identity.user

owner_principals := {"svc_seed"}

allow if user in owner_principals

allow if input.action.operation == "ExecuteQuery"

read_operations := {
	"AccessCatalog", "FilterCatalogs",
	"ShowSchemas", "FilterSchemas",
	"ShowTables", "FilterTables",
	"ShowColumns", "FilterColumns",
	"SelectFromColumns",
}

reader_catalogs := {"virtual", "lakehouse"}

resource_catalog := input.action.resource.catalog.name

resource_catalog := input.action.resource.schema.catalogName

resource_catalog := input.action.resource.table.catalogName

allow if {
	input.action.operation in read_operations
	resource_catalog in reader_catalogs
}

# Catalog ingestion (DataHub) reads metadata, never data: it may list catalogs,
# schemas, tables and columns everywhere (so view lineage to ops resolves), and may
# SELECT only from metadata tables: each catalog's information_schema (which Trino
# filters per caller) and system.metadata (table comments).
metadata_readers := {"svc_datahub"}

metadata_operations := read_operations - {"SelectFromColumns"}

allow if {
	user in metadata_readers
	input.action.operation in metadata_operations
}

allow if {
	user in metadata_readers
	input.action.operation == "SelectFromColumns"
	input.action.resource.table.catalogName == "system"
	input.action.resource.table.schemaName == "metadata"
}

allow if {
	user in metadata_readers
	input.action.operation == "SelectFromColumns"
	input.action.resource.table.schemaName == "information_schema"
}

# Batch requests: answer with the indices of the allowed resources.
batch contains i if {
	some i
	raw_resource := input.action.filterResources[i]
	allow with input.action.resource as raw_resource
}

# FilterColumns sends one table carrying many columns; answer per column.
batch contains i if {
	input.action.operation == "FilterColumns"
	count(input.action.filterResources) == 1
	raw_resource := input.action.filterResources[0]
	count(raw_resource.table.columns) > 0
	new_resources := [
	object.union(raw_resource, {"table": {"column": column_name}}) |
		some column_name in raw_resource.table.columns
	]
	some i
	allow with input.action.resource as new_resources[i]
}
