# Seam Graph Prototype

## What we are building

A prototype **seam graph**: a governance store for the links _between_ the systems of an agent platform, not for the data inside them.

Each system in the estate (warehouse, lake, virtualization layer, catalog, semantic model, policy engines, agent runtime, trace store) owns its own objects. Nobody owns the connections between them: which business concept is served by which physical asset, which policy governs it, which agent may reach it on whose behalf, which memory was derived from which agent run. Today those connections live in glue code. Here they live in a graph as first-class, governed, queryable data.

At runtime the graph acts as a **planner**. A principal and an intent go in, and a scoped **context plan** comes out: entities, source bindings, policy references and approved knowledge. The plan is recorded so it can be audited later. The sources execute the plan and enforce their own policies.

## Core ideas (do not violate these)

1. **Govern the seams; replace nothing.** Every existing system stays the system of record for what it owns. The graph mirrors identities and holds the crossings.
2. **Thin nodes, rich relationships.** Mirror nodes carry only identity, version and a link back to their home system. Governance properties live on the crossing relationships.
3. **Models, not instances.** No positions, trades, rows or documents in the graph. The only exception is a small set of scope anchors (tenants, business lines, mandates) needed for entitlement scoping.
4. **Plan; don't fetch or enforce.** The graph never sits in the data path and never makes access decisions. Decisions belong to the policy engines (OpenFGA, OPA), and enforcement belongs to the sources.
5. **Entitlement scope is an intersection.** Effective scope = platform host ∩ tenant ∩ business process ∩ user (if delegated) ∩ domain. Compute it as a **pre-filter** before anything is fetched.
6. **Two kinds of principal.** An agent acts either _autonomously_, under its own ceiling with no user behind it, or _on behalf of_ a user, where the user's scope further narrows the agent's ceiling. Model both. Never assume an agent simply inherits a user's permissions.
7. **Every crossing is time-bounded and attributable.** Each one records `validFrom` / `validTo`, who asserted it, how it was asserted (declared, inferred or observed), and its certification status. "What was true when the agent ran?" must always be answerable.
8. **Knowledge is separate from memory.** Traces produce episodes, episodes produce _candidates_, and only human ratification turns a candidate into _knowledge_. The graph proposes with evidence; people certify.
9. **Materialize versus virtualize is a recorded decision.** Each binding records how it is served (virtual, cached or materialized) and why (latency, freshness, custody, jurisdiction, traversal depth).
10. **Long-range traversal is the point.** Each crossing is one hop, but every useful governance question chains 5–10 crossings. Optimize for variable-length, predicate-filtered, transitive traversals whose _path is the answer_.
11. **Open standards at every seam, and every module optional.** Each integration speaks an open standard and can be removed without breaking the others.

## Software stack (everything except Neo4j)

Run everything locally with Docker Compose. Write all application code in Python, managed with **uv** (`uv init`, `uv add`, `uv run`). Do not use pip, poetry or conda.

| Role                                       | Component                                                                                        | Notes                                                                                                                                                                                               |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Transactional store ("hot", current state) | PostgreSQL (database `ops`) with row-level security                                              | Synthetic current-state tables; enforces access at the source                                                                                                                                       |
| Analytical warehouse                       | Apache Iceberg tables on MinIO, with an Iceberg REST catalog (e.g. Apache Polaris)               | Synthetic history and precomputed analytics, in an open table format                                                                                                                                |
| Cold archive                               | The same Iceberg catalog, with separate namespaces and retention                                 | Long-term history; demonstrates hot/cold blending across a time boundary                                                                                                                            |
| Query engine and virtualization layer      | Trino, with its OPA access-control plugin                                                        | Our open-source replacement for Denodo. See "Virtualization layer" below for the usage pattern to reproduce                                                                                         |
| Analytics and tools API                    | FastAPI service                                                                                  | Exposes precomputed analytics as callable tools                                                                                                                                                     |
| Semantic model                             | YAML files in the Apache Ossie format                                                            | Concepts, metrics, dimensions, relationships. Also imported into the catalog                                                                                                                        |
| Catalog and metadata platform              | DataHub (open source, Docker quickstart)                                                         | System of record for assets, ownership, lineage and data products. Ingests Iceberg, Trino and Postgres metadata, plus OpenLineage events. Needs roughly 8 GB RAM; run it as its own compose profile |
| Relationship-based authorization           | OpenFGA                                                                                          | Tenant, business-line and delegation relationships                                                                                                                                                  |
| Attribute-based policy                     | OPA (Rego)                                                                                       | Contextual rules such as data class, jurisdiction and persona                                                                                                                                       |
| Decision API                               | Small adapter exposing an **AuthZEN Authorization API 1.0**-shaped endpoint                      | Calls OpenFGA, OPA or both. The graph supplies context; it never decides                                                                                                                            |
| Identity and delegation                    | Local JWT issuer, using OAuth 2.0 Token Exchange (RFC 8693) `act` claims for delegation chains   | Mock only. Also support the IETF draft profile for agents acting on behalf of users, behind an `experimental` flag                                                                                  |
| Agent tool interface                       | MCP server (official Python SDK)                                                                 | Exposes the planner and audit queries as tools                                                                                                                                                      |
| Agent-to-agent                             | A2A (Agent2Agent)                                                                                | Agent cards for each stub agent. Lets an autonomous agent hand work to another agent or to a human review queue                                                                                     |
| Agent gateway                              | agentgateway, or Agent Router                                                                    | Optional compose profiles. Proxies MCP and A2A traffic and calls the AuthZEN endpoint                                                                                                               |
| Approved procedures                        | Agent Skills format                                                                              | Ratified procedural knowledge is exported as skill folders that the agent stubs load                                                                                                                |
| Tracing                                    | OpenTelemetry SDK + collector, following the GenAI semantic conventions for agent and tool spans | Export to JSON files for ingestion                                                                                                                                                                  |
| Lineage                                    | OpenLineage                                                                                      | The agents' data reads are emitted as lineage events and sent to DataHub                                                                                                                            |
| Agent stubs                                | Two minimal Python agents: one autonomous, one acting on behalf of a user                        | Intent classification starts deterministic (keyword or taxonomy match); an LLM is optional later                                                                                                    |
| Client data sharing                        | Not stood up                                                                                     | Shares and contracts are modeled as data in the graph only (see the schema)                                                                                                                         |

## Virtualization layer (Trino as the Denodo replacement)

Trino stands in for Denodo. Reproduce the Denodo _usage pattern_, not general-purpose Trino usage:

- **Logical views over physical sources.** Define business-facing views in a dedicated `virtual` catalog and schema. They bind logical names to physical tables in Postgres and Iceberg. Tools that go through this layer query views, never physical tables.
- **Partial coverage, on purpose.** Only some domains are served through the virtual layer; others are reached directly. Each `BOUND_TO` crossing records whether a concept is served through a `VirtualView` or directly, and the planner must handle both routes.
- **Hot/cold blending.** Some views `UNION` current state from `ops` with history from the Iceberg archive across a time boundary, with predicates pushed down to each side.
- **Federation.** Some views join across Postgres and Iceberg in one SQL statement.
- **Enforcement at query time.** The OPA plugin evaluates every query against the _caller's_ identity, passed through from the token. Never use a shared service account.
- **Registered metadata.** Every view is registered in DataHub as a `VirtualView` asset, with lineage to its physical sources.

The graph never issues SQL. It returns a plan naming the views or assets to use, and the tools execute that plan.

## Neo4j

- **Image:** use the Neo4j **Enterprise** Docker image, pinned to an exact `neo4j:<version>-enterprise` tag. Set `NEO4J_ACCEPT_LICENSE_AGREEMENT=yes`. Enable the APOC core plugin.
- **Access:** the official `neo4j` Python driver. All queries are parameterized, and all Cypher lives in `.cypher` files or in one queries module.
- **Query style:** prefer GQL-compatible Cypher where practical.

### Node labels: mirror nodes

Every mirror node has these common properties: `uid` (unique), `homeSystem`, `externalId`, `version`, `syncedAt`.

| Home system                                                         | Labels                                                                                                                |
| ------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Semantic model                                                      | `Domain`, `Concept`, `Metric`, `Dimension`                                                                            |
| Catalog                                                             | `Asset` (plus a subtype label: `Dataset`, `Field`, `ApiEndpoint`, `Event`, `VirtualView`, `DataProduct`), `Owner`     |
| Physical estate                                                     | `Source`, `Jurisdiction`                                                                                              |
| Policy                                                              | `Principal` (plus a subtype label: `Host`, `Tenant`, `Process`, `User`), `Persona`, `Scope`, `DataClass`, `PolicyRef` |
| Agent platform                                                      | `Agent`, `Tool`, `Action`, `Workflow`, `Step`, `Control`                                                              |
| Memory                                                              | `Episode`, `Candidate`, `KnowledgeItem` (property `kind`: `semantic` or `procedural`), `Ratification`, `Skill`        |
| Distribution (declared in scenario data; no sharing infrastructure) | `Share`                                                                                                               |
| Runtime record                                                      | `Request`, `ContextPlan`                                                                                              |

`PolicyRef` points to a policy held in OpenFGA (type and relation) or in OPA (package and rule). The policy logic itself is never stored in the graph.

### Relationships: crossings

Governance properties go on the relationships. At minimum, every crossing has: `status` (`candidate` | `certified` | `deprecated`), `method` (`declared` | `inferred` | `observed`), `assertedBy`, `certifiedBy`, `validFrom`, `validTo`.

```
(:Concept)-[:BOUND_TO {mode, authority, freshness, latencyClass, rationale}]->(:Asset)
(:Asset)-[:SERVED_BY]->(:Source)-[:LOCATED_IN]->(:Jurisdiction)
(:Asset)-[:VIRTUALIZED_BY]->(:VirtualView)
(:Asset)-[:CLASSIFIED_AS]->(:DataClass)<-[:GOVERNS]-(:PolicyRef)
(:Concept)-[:IN_DOMAIN]->(:Domain)
(:Metric)-[:DERIVED_FROM]->(:Concept|Metric)
(:Agent)-[:ACTS_AS {mode: "autonomous"|"delegated"}]->(:Principal)
(:Principal)-[:HAS_CEILING|GRANTED]->(:Scope)-[:COVERS]->(:Domain|Concept|Tenant)
(:Principal)-[:MEMBER_OF]->(:Principal)            // host > tenant > process > user
(:Tool)-[:READS]->(:Concept)  (:Tool)-[:PRODUCES]->(:Metric)  (:Tool)-[:REQUIRES]->(:Scope)
(:Workflow)-[:STARTS_AT]->(:Step)-[:NEXT]->(:Step)  (:Step)-[:USES]->(:Tool)
(:Control)-[:GUARDS]->(:Step)
(:Candidate)-[:DERIVED_FROM]->(:Episode)  (:Candidate)-[:ABOUT]->(:Concept)
(:KnowledgeItem)-[:PROMOTED_FROM]->(:Candidate)<-[:RATIFIES]-(:Ratification)-[:BY]->(:User)
(:KnowledgeItem)-[:SCOPED_TO]->(:Scope)   (:KnowledgeItem)-[:PUBLISHED_AS]->(:Skill)
(:Agent)-[:MAY_DELEGATE_TO]->(:Agent)
(:Share)-[:EXPOSES]->(:Asset|Metric)   (:Share)-[:TO]->(:Tenant)
(:Tenant)-[:CONTRACT_ALLOWS {aggregateOnly, anonymizedOnly}]->(:DataClass)
(:Request)-[:BY]->(:Agent)   (:ContextPlan)-[:FOR]->(:Request)
(:ContextPlan)-[:SELECTED]->(:Asset)
(:ContextPlan)-[:APPLIED {decision}]->(:PolicyRef)
(:ContextPlan)-[:INCLUDED]->(:KnowledgeItem)
```

Create uniqueness constraints on `uid` for every label, plus indexes on `homeSystem` + `externalId`. Treat graph-type constraints as a first step toward SHACL-style shape validation on ingest.

### Memory model (CoALA)

CoALA (Cognitive Architectures for Language Agents) is not a component of the stack. It is a reference architecture for agent memory, and the memory module implements its memory types in the graph:

| CoALA memory type | In the graph                                                   |
| ----------------- | -------------------------------------------------------------- |
| Working memory    | `ContextPlan`: exactly what the agent was given for one turn   |
| Episodic memory   | `Episode`, ingested from OpenTelemetry traces                  |
| Semantic memory   | `KnowledgeItem {kind: "semantic"}`                             |
| Procedural memory | `KnowledgeItem {kind: "procedural"}`, exported as Agent Skills |

Our addition to CoALA is a gate between observation and knowledge. Episodes produce `Candidate`s, and only a human `Ratification` promotes a candidate to a `KnowledgeItem`. Demotion means setting `status: "deprecated"` with a `validTo`. Every knowledge item is `SCOPED_TO` a scope: private to a user, to an agent, to a tenant, or shared, subject to the tenant's `CONTRACT_ALLOWS` terms. The planner includes only certified knowledge whose scope covers the request.

### Integrations

**Sync connectors (home system → mirror nodes).** Build one connector per home system. Each is idempotent and only upserts identities and versions.

- Semantic model YAML → `Domain` / `Concept` / `Metric`. Also generate candidate `BOUND_TO` crossings from the model's dataset references. **The converter must work in both directions:** graph changes export back to valid semantic-model YAML.
- DataHub → `Asset`, `Field`, `Owner`, `Source`, `DataProduct`, plus lineage. Run an initial load through DataHub's GraphQL or OpenAPI, then keep the mirror current by consuming DataHub's metadata change events. DataHub, not the graph, is the system of record for assets. The graph only adds the crossings DataHub doesn't hold: policy, agents, process and memory.
- Do not read Iceberg, Trino or Postgres schemas directly. Those reach the graph through DataHub's ingestion, which keeps one path for asset metadata.
- OpenFGA authorization model and tuples → `Principal`, `Scope` and `PolicyRef` _references_ (not decisions).
- OPA bundle metadata → `PolicyRef`, `DataClass`.
- MCP tool registry → `Tool` with `READS` / `PRODUCES` / `REQUIRES`.
- OpenTelemetry trace files → `Episode`, linked to `ContextPlan` by a `context_plan.id` span attribute.
- A2A agent cards → `Agent`, plus `MAY_DELEGATE_TO`.
- Shares and contract terms → `Share`, `CONTRACT_ALLOWS`, declared in `scenarios/` YAML.

**Runtime interfaces (graph → consumers).**

- `POST /plan`: principal token + intent → `ContextPlan` (scoped concepts, ranked source bindings, applicable `PolicyRef`s, included knowledge). The plan is persisted.
- The AuthZEN adapter asks the graph for resource attributes and context, then asks OpenFGA and OPA for the decision.
- MCP tools: `plan_context`, `explain_plan`, `audit_access_paths`, `impact_of_change`, `check_memory_shareability`.
- A2A: delegation requests between agents. The planner checks the whole delegation chain (the intersection of every ceiling along it) before any hand-off.
- Agent Skills exporter: writes ratified procedural knowledge as skill folders, each with provenance metadata pointing back to the graph.
- OpenLineage emitter: records the agents' data reads, which DataHub ingests.

## Core traversals to implement first

1. **Context plan.** Request → agent → mode → ceiling ∩ tenant ∩ process ∩ user → domain → concepts → certified, currently valid `BOUND_TO` → asset → source → jurisdiction, plus asset → data class → `PolicyRef`. Rank candidate sources by authority, freshness, latency and custody.
2. **Impact of change.** Asset or field change → bound concepts → transitively derived metrics → tools that read them → steps → workflows → agents → tenants, plus knowledge items about the affected concepts.
3. **Access-path audit.** Every path by which agent X could reach any asset classified as data class Y, including through derived metrics and delegation chains. Also report which tenants receive that data through a `Share`. Return the paths themselves.
4. **Process verification.** Reachability over `NEXT`, cycle detection, and a check that a given `Control` dominates a given terminal step (every path to it passes through the control).
5. **Memory shareability.** Candidate → episodes → plans → assets touched → tenant scopes → `CONTRACT_ALLOWS` terms. Report whether the candidate can be shared beyond one tenant, and if so whether only as aggregated or anonymized data.

## Synthetic scenario for tests

Use a generic investment-operations domain: portfolios, positions, trades, custodians, settlement, compliance checks.

- **Two business lines** separated by a regulatory wall.
- **Several tenants**, and **personas**: analyst, portfolio manager, operations, compliance.
- **Shares and contracts:** shares to two tenants. One tenant's contract allows only aggregated, anonymized use of a sensitive data class.
- **The canonical test case:**
  - An autonomous agent whose ceiling is limited to one business line.
  - The same agent acting on behalf of a portfolio manager restricted to a single mandate.
  - The same request must yield different, correct scopes for the two, each with a traceable decision path.

## Milestones

1. Compose stack up; synthetic estate seeded in Postgres and Iceberg (hot, warehouse and archive namespaces); Trino federating part of it; DataHub ingesting all of it.
2. Sync connectors populate mirror nodes; the semantic-model converter round-trips.
3. Crossings with certification workflow (candidate → certified), plus time-bounded queries.
4. Entitlement intersection and the AuthZEN decision flow, passing the canonical test case.
5. Context planner, plan persistence and the MCP server.
6. Impact analysis and access-path audit.
7. Trace ingestion → episodes → candidates → ratification → knowledge → Agent Skills export.
8. Standards demo (see below).

## Standards demo (final deliverable)

The final version is a demo that shows every agentic standard working behind its interface, with the presenter choosing the options at run time. Each run sends the same canonical request. The choices change only _which standard or implementation carries each hop_.

| Hop                     | Choices                                                                                                  |
| ----------------------- | -------------------------------------------------------------------------------------------------------- |
| Principal               | Autonomous agent, or delegated to a chosen persona                                                       |
| Agent → planner         | Direct HTTP, or an MCP tool call                                                                         |
| Agent → agent           | None; A2A delegation to a second agent; or A2A hand-off to a human review queue                          |
| Gateway                 | None, agentgateway, or Agent Router                                                                      |
| Decision behind AuthZEN | OpenFGA, OPA, or both (both must permit)                                                                 |
| Delegation token        | RFC 8693 token exchange with an `act` chain, or the IETF agent on-behalf-of draft profile (experimental) |
| Telemetry               | OpenTelemetry GenAI spans on or off; when on, show trace → episode ingestion                             |
| Lineage                 | OpenLineage events to DataHub on or off                                                                  |
| Procedures              | Agent loads ratified procedures as Agent Skills, on or off                                               |
| Semantic exchange       | Export the current model to Ossie YAML, re-import it, and show the diff                                  |

**Each run shows:**

- The context plan.
- The decision trace: which engine decided, and which policies applied.
- The graph paths behind the plan, as a ready-to-run Neo4j Browser query.
- Trace and lineage IDs.
- A **hop table** naming the standard that carried each hop.

**The modularity proof:** results must be identical across interchangeable choices. Scope and plan may change only when the principal changes. Build an automated check that runs the full option matrix and asserts this.

**Interface:** `uv run demo` with flags, plus an interactive menu. A minimal web page is optional later. Every choice sits behind an interface, and no choice may require a change to planner code.

## Conventions

- Layout: `src/` (packages: `connectors`, `graph`, `planner`, `authz`, `mcp_server`, `memory`), `cypher/`, `compose/`, `scenarios/`, `tests/`.
- Use `pytest` for tests and `ruff` for lint and format, all run through `uv run`.
- Every traversal gets a scenario test that asserts on both the result _and_ the returned path.
- Never write instance data into Neo4j. Never call the graph from inside an enforcement path.
- Keep each integration behind an interface so it can be removed or swapped.

## Non-goals (for now)

- Query federation or pushdown (the virtualization layer does that).
- Access enforcement (the sources and policy engines do that).
- Unstructured-document retrieval and GraphRAG.
- Data-sharing infrastructure. Shares and contracts are modeled as data only.
- Production-grade security, high availability or scale.
