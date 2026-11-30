# Seam Graph Prototype

See `CLAUDE.md` for the design. This README covers running the local stack.

## Stack

```bash
cp .env.example .env                                   # dev credentials; edit before first start
docker compose up -d --build --wait                    # core estate + Neo4j
uv run python -m seed                                  # seed it (idempotent; --only ops,iceberg,virtual,openfga)
docker compose --profile datahub up -d --wait          # DataHub (~8 GB RAM)
uv run python -m connectors glossary                   # Ossie -> DataHub glossary file
docker compose --profile datahub run --rm datahub-ingest
uv run python -m connectors sync                       # home systems -> mirror nodes in Neo4j
uv run pytest                                          # stack tests skip themselves when it is down
```

`docker compose down` stops everything; add `-v` to wipe all volumes (the seed recreates the data).

**Credentials.** Every password, client secret and signing key lives in `.env` at the repo root. That file is not committed; `.env.example` is the template. Compose reads `.env` for all of its files and stops with a message naming any missing value. The Python code loads the same file through `src/seamenv`, and values already exported in your shell take precedence. Postgres, MySQL, Neo4j and Polaris save their credentials in their volumes on first start, so changing a value later means recreating that volume (`docker compose down -v`).

### Core

| Service        | What                                                                 | Host port |
| -------------- | -------------------------------------------------------------------- | --------- |
| neo4j          | The seam graph. `neo4j:2026.10.2-enterprise` with APOC core (user `neo4j`, password `NEO4J_PASSWORD` from `.env`) | 7474 Browser, 7687 Bolt |
| postgres       | `ops` (hot store, row-level security), plus `openfga` and `polaris` metadata DBs | 5432 |
| minio          | S3 for Iceberg. `pgsty/silo`, the community MinIO fork (MinIO stopped publishing images) | 9000, 9001 console |
| polaris        | Apache Polaris 1.9 Iceberg REST catalog, persisted in Postgres. Catalogs `estate` and `virtual` | 8182 |
| trino          | Query engine and virtualization layer. JWT auth over HTTPS, OPA access control | 8443 (HTTPS), 8088 (`/v1/info` only) |
| openfga        | Relationship-based authorization                                     | 8080, 8081, 3000 |
| opa            | Attribute-based policy, and Trino's per-query authorizer (`compose/opa/policies/trino`) | 8181 |
| otel-collector | OTLP in, JSON lines out to `data/traces/`                            | 4317, 4318 |
| identity       | Mock JWT issuer: RFC 8693 token exchange; IETF agent on-behalf-of draft behind `IDENTITY_EXPERIMENTAL_AGENT_OBO=true` | 8002 |
| analytics-api  | Analytics tools over MCP (`/mcp`), registry at `/tools`              | 8000 |
| authzen        | AuthZEN 1.0 decision endpoint over OpenFGA and OPA                   | 8001 |
| planner        | Context planner: `POST /plan`, `GET /plans/{id}/explain`             | 8003 |
| mcp-server     | MCP (streamable HTTP, `/mcp`): `plan_context`, `explain_plan`        | 8004 |
| agents         | The stub agents' A2A cards (`/{agent}/.well-known/agent-card.json`)  | 9100 |

One-shot jobs: `minio-setup` (bucket), `polaris-bootstrap` and `polaris-init` (realm, catalogs, grants), `trino-certs` (self-signed dev cert, written to `data/certs/`), `openfga-migrate`.

### Optional profiles

| Profile        | What                                                                 | Host port |
| -------------- | -------------------------------------------------------------------- | --------- |
| `datahub`      | DataHub v1.9.1 (GMS, frontend, actions, MySQL, OpenSearch, Kafka), adapted from the official quickstart | 9002 UI (`datahub`/`datahub`), 8085 GMS |
| `datahub-ingest` | One-shot ingestion of Postgres `ops`, Iceberg `estate`, and the Trino catalogs `ops`, `lakehouse` and `virtual` (`compose/datahub/recipes`). Trino datasets are linked as siblings of the native Postgres and Iceberg ones, and each view carries lineage to its physical sources. `RECIPES="trino-virtual" docker compose --profile datahub run --rm datahub-ingest` runs a subset | – |
| `agentgateway` | agentgateway v1.7: MCP proxy that asks the AuthZEN endpoint before every tool call (the caller's bearer token is forwarded and becomes the AuthZEN subject), plus an A2A route to the agents | 4000 MCP + UI, 4001 A2A |
| `agent-router` | Agent Router v1.3 (the renamed Envoy AI Gateway), run from `compose/gateway/agent-router.yaml`: one `MCPRoute` with `forwardHeaders: Authorization`, so the planner sees the caller's own token. Tools appear as `seam-graph__<tool>`. MCP only: no A2A, and no tool-level AuthZEN call | 1975, 1064 admin |


## Who can see what

Every caller presents its own JWT. Nothing queries the estate through a shared account.

- **Trino.** Authenticates the token and asks OPA about every query, using the token's subject.
  - `svc_seed` owns the estate and may change it.
  - `svc_datahub` reads metadata on every catalog, and data only from `information_schema` and `system.metadata`.
  - Every other principal is read-only, on `virtual` (the logical views) and `lakehouse` (directly reached Iceberg domains).
  - `ops` is not readable through Trino. Direct access to `ops` goes to Postgres, where RLS applies.
  - Views are `SECURITY DEFINER`, the Denodo pattern: callers are granted views, not base tables.
- **Postgres `ops`.** Row-level security enforces the source's own entitlement table, `security.principal_scope`.
  - A scope row covers a whole business line or a single mandate.
  - When an agent acts for a user (`seam.actor` set alongside `seam.principal`), a row is visible only if *both* cover it. So the agent's ceiling always narrows the user, and vice versa.
  - Direct-route tools connect as `app_tool` and set those values from a verified token.
  - `trino_connector` isn't granted the private-side `deals` schema.

## Synthetic estate

`scenarios/investment_ops/scenario.yaml` holds the fixed reference data:

- two business lines on either side of a regulatory wall
- four tenants, six mandates and eight portfolios
- staff with the four personas
- two agents with ceilings
- shares and contract terms (data only)

`src/seed` generates everything else from it deterministically (fixed seed, as-of date 2026-11-20).

| Where                             | What                                                               |
| --------------------------------- | ------------------------------------------------------------------ |
| `ops` (Postgres)                  | `reference`, `trading` (positions, the last 60 days of trades), `custody`, `compliance`, `deals`, `security` |
| `lakehouse.warehouse` (Iceberg)   | Dimensions, one year of NAV and month-end positions, precomputed analytics. Retention 730 days |
| `lakehouse.archive` (Iceberg)     | Trades and compliance checks before the ops window, full price history, partitioned by year. Retention 3650 days |
| `virtual.investment` (Trino views, stored in Polaris) | `positions` (ops), `portfolio_overview` and `settlement_monitor` (federated across Postgres and Iceberg), `trade_history` (hot/cold blend at the ops boundary) |

Partial coverage is deliberate. Compliance, prices, the deal pipeline and most of the warehouse are not virtualized.

**The wall:**
- Private Credit lends to three listed companies and holds MNPI about them.
- Those issuers' securities are on the Public Markets restricted list, and never appear in public-side holdings or trades.

**Canonical test case:**
- `a_portfolio_analyst` acting autonomously sees every Public Markets portfolio.
- The same agent acting for `u_pm_jordan` sees only the one mandate Jordan manages.

**Simplifications:**
- Position quantities drift monthly instead of reconciling to trades.
- FX rates are static.
- Loans have no coupon accrual in returns.

## The seam graph (milestone 2)

Five sync connectors mirror identities from their home systems into Neo4j. All Cypher
lives in `cypher/*.cypher` and `src/graph/queries.py`. Labels and relationship types come
from a single registry in `src/graph/model.py`, which also drives the schema: uid
uniqueness and type constraints, required mirror properties, and required governance
properties on every crossing.

| Connector  | Home system → graph |
| ---------- | ------------------- |
| `opa`      | `# METADATA` rule annotations and `data.seam.dataclasses` → `PolicyRef`, `DataClass`, `GOVERNS` |
| `openfga`  | Model and tuples (store `seam-graph`) → `Principal` (`User`/`Tenant`/`Host`/`Process`, agents), `Scope`, `BusinessLine`/`Mandate` anchors, `MEMBER_OF`, `GRANTED`, `HAS_CEILING`, `COVERS`, `PolicyRef` |
| `datahub`  | GMS GraphQL → `Asset` (`Dataset`/`VirtualView`/`Field`/`DataProduct`), `Source`, `Owner`, `SERVED_BY`, `VIRTUALIZED_BY`, `FEEDS`, `SAME_AS`, and `CLASSIFIED_AS` from `dc_*` tags. `watch-datahub` keeps it current from the metadata change log on Kafka |
| `ossie`    | `scenarios/investment_ops/semantic/*.ossie.yaml` → `Domain`, `Concept`, `Dimension`, `Metric`, `IN_DOMAIN`, `HAS_DIMENSION`, `DEFINED_ON`, `DERIVED_FROM`, `RELATES_TO`, and candidate `BOUND_TO` |
| `scenario` | `scenario.yaml` → `Jurisdiction`, `LOCATED_IN`, `Share`, `EXPOSES`, `TO`, `CONTRACT_ALLOWS` |

**Sync behaviour:**
- Syncs are idempotent; a node's version is a hash of its content.
- A changed or removed crossing is ended (`validTo`), never deleted, so as-of queries keep working.
- A human's certification survives re-syncs until the source itself changes.
- A sync that would retire more than a quarter of a connector's nodes is refused (`GUARDED`).

**Apache Ossie** is the semantic model's home system. The core spec is `0.3.0.dev0`, vendored in `scenarios/schemas/ossie`.
- **Inward:** each model is a `Domain`, and each dataset a `Concept`. Each dataset's `source` (plus `seam_graph` alternate sources) becomes a candidate `BOUND_TO`. Those bindings record the route (`virtual_view` or `direct`), the serving mode, and the reason.
- **Outward:** `uv run python -m connectors export-ossie --out DIR` rebuilds valid Ossie YAML from the graph. A certified binding becomes the dataset's `source`, and metrics added in the graph appear in the export.
- **Catalog:** `connectors glossary` turns the models into a DataHub business glossary.

Deferred until their sources exist: MCP tools → `Tool` (milestone 5), A2A agent cards → `Agent` (milestone 5), OTel traces → `Episode` (milestone 7).

## Certification and history (milestone 3)

Every crossing version has a `cid` (`TYPE:uuid`, unique per type), a validity window, and
`supersedes` linking it to the version it replaced. Nothing is updated in place:
certifying, deprecating, or a change at the source each end one version and open the next.

```bash
uv run python -m graph pending [--domain compliance]          # the review queue
uv run python -m graph certify CID --by u_cmp_dana --reason "..."
uv run python -m graph deprecate CID --by u_cmp_dana --reason "..."
uv run python -m graph propose BOUND_TO FROM_UID TO_UID --by u_an_sam --props '{"route": "direct"}'
uv run python -m graph history CID                             # every version of a crossing
uv run python -m graph as-of UID --at 2026-11-25T12:00         # what was true then
uv run python -m graph changes --since 2026-11-25T00:00        # opened / certified / deprecated / changed / ended
uv run python -m graph bindings [--concept position] [--at ...]   # certified bindings a plan may use
```

- **Status.** A source's own facts are certified by its system of record (`certifiedBy: system:connector:<name>`). Inferred crossings, such as Ossie's bindings, start as candidates.
- **Who may certify.** The graph finds the crossing's domain: the semantic domain an endpoint sits in, or `estate` for everything else. OpenFGA then decides whether the user is a steward of that domain (`domain#steward`; stewards come from `scenario.yaml`). The decision is recorded on the new version (`decisionRef`).
- **Rules:**
  - Transitions go candidate → certified, and candidate or certified → deprecated.
  - Nobody certifies a crossing they asserted.
  - Endpoints must be live, and a reason is required.
- **Re-syncs** leave people's decisions alone. If the source itself changes, the new version supersedes the decision and starts again as a candidate.

## Entitlement and AuthZEN decisions (milestone 4)

**Effective scope** (`planner.entitlement.effective_scope`) is a pre-filter computed in the graph:

```
effective scope = host ∩ tenant ∩ process ∩ user (if delegated) ∩ domain
```

- **Modes.** An agent acts autonomously under its ceiling (`HAS_CEILING`), or on behalf of a user, whose grants (`GRANTED`) then narrow every term. A user can also act directly.
- **What counts.** Only certified crossings valid at the requested moment count, so a scope "as of" any time is reproducible.
- **What it returns.** Every mandate, tenant and domain comes back with the graph paths that justify it. Everything the intersection removed comes back too, with the principal whose scope lacked it.

**The AuthZEN adapter** (`POST /access/v1/evaluation` and `/access/v1/evaluations` on port 8001) asks the graph for context and the engines for the decision.

| Resource  | Context from the graph | OpenFGA | OPA |
| --------- | ---------------------- | ------- | --- |
| `mandate` | — | `mandate#viewer` | not applicable |
| `concept` | domain, certified bindings | `domain#worker` | the bound assets' data classes |
| `asset`   | data classes, including those inherited through `SAME_AS` and `VIRTUALIZED_BY` | not applicable | `seam.dataclass` |

- **How a decision is made:**
  - Each principal in play (the agent, and the user it acts for) is checked separately.
  - The decision is permit only if every applicable engine permits every principal, and at least one engine applies.
  - `context.engines` (or `AUTHZEN_ENGINES`) picks OpenFGA, OPA, or both.
- **What the response explains:**
  - which engine decided what, under which policy reference
  - which OPA rules fired
  - the graph context and the paths behind it
- **Bearer tokens.** If sent, the token must be the subject's own: the agent's token, or the RFC 8693 delegated token with `sub` = user and `act` = agent. Otherwise the request gets a 403.

**Inputs these decisions rely on:**
- OPA reads each business line's side of the wall from its own data (`seam.org`, written by `uv run python -m seed --only opa`).
- Personas and process-to-domain coverage live in OpenFGA (`persona#member`, `domain#participant`) and are mirrored into the graph.

## The context planner and MCP server (milestone 5)

```bash
uv run python -m graph certify-scenario                       # stewards' decisions from scenario.yaml
uv run python -m connectors sync                              # now includes a2a (agent cards -> Agent)
uv run python -m agent ask "holdings and market value of my portfolios"
uv run python -m agent --on-behalf-of u_pm_jordan --via mcp ask "how has NAV trended over the last year?"
uv run python -m agent --via mcp explain PLAN_ID
```

A principal's token and an intent go in; a recorded context plan comes out. This is traversal 1 from CLAUDE.md, run at a single instant (the plan's `asOf`):

1. **Who is asking.** The token decides: an agent's own token (autonomous) or an RFC 8693 delegated token (on behalf of a user). The agent must hold that mode in its A2A card, which the graph mirrors as `ACTS_AS {mode}`.
2. **Intent → concepts.** Classification is deterministic, using the semantic model's own vocabulary: concept names, Ossie synonyms and metric names, longest phrase first. Each match records its evidence.
3. **Scope.** The effective scope (milestone 4) is computed for the domains those concepts touch. A concept outside it is reported `out_of_scope`.
4. **Decisions.** Each concept in scope is decided by AuthZEN (OpenFGA and OPA), presenting the caller's own token. Every applicable policy is recorded.
5. **Sources.** Only certified, currently valid bindings count; uncertified concepts are reported as gaps. Each binding is traced to its native asset, source and jurisdiction, with its data classes and the policies that govern them.
6. **Ranking.** Sources are ranked by authority, freshness, latency and custody, with the factors shown. Historical intents ("over the last year") prefer materialized history.
7. **Recording.** The plan is stored as `Request` / `ContextPlan`, linked to the agent and the user (`BY`), to the exact binding versions used (`SELECTED {bindingCid}`), and to the policy decisions taken (`APPLIED {decision}`).

`explain_plan` rebuilds the reasoning from the record, and reports drift: any selected binding that was later deprecated or superseded. The plan carries mandate and tenant filters for the sources to apply; the planner itself never fetches data and never enforces access.

**Two routes, one planner.** Direct HTTP and the MCP tool give the same plan for the same token and intent, and a test checks this. The MCP server verifies the bearer token on each request itself, since the SDK passes headers through without vouching for them.

**Still missing:**
- The agent gateways point at the MCP server. agentgateway asks AuthZEN about each tool call (resource type `tool`, subject taken from the forwarded token); see milestone 8.
- Agent-to-agent hand-off over A2A is not built yet. The cards declare `mayDelegateTo`, and the graph mirrors it as `MAY_DELEGATE_TO`.

## Impact, audit and process verification (milestone 6)

```bash
uv run python -m graph impact ops.trading.position [--field market_value_base]
uv run python -m graph audit a_portfolio_analyst dc_holdings [--decide]
uv run python -m graph verify settlement-triage
```

The same traversals are MCP tools on the planner's server. `impact_of_change` is open to any authenticated caller. `audit_access_paths` is for people only, and OpenFGA must say the caller is an estate steward (`domain:estate#steward`).

**What they run over (new connectors):**
- **`mcp`.** Each MCP server's `tools/list` is the home system for its tools. A tool declares in `_meta` what it reads (concepts), produces (metrics) and requires (scopes), which become `READS`, `PRODUCES` and `REQUIRES`.
- **`workflows`.** Process definitions in CNCF Serverless Workflow 1.0 (`scenarios/investment_ops/workflows/*.sw.yaml`):
  - The document becomes a `Workflow`, executed by the agent its metadata names (`EXECUTES`).
  - Tasks become `Step`s, linked by `NEXT`. Order, `then` and switch cases all become transitions.
  - A call task's function names its MCP tool (`USES`).
  - Controls guard tasks (`GUARDS`), and declare the steps they `protect`.
- **The analytics tools now run.** Each takes a `plan_id` and executes that plan's selected source as the caller. Views and Iceberg are read through Trino with the caller's token (OPA decides); `ops` is read through Postgres as `app_tool` with the caller's principals set (RLS decides). The plan's mandate filter is applied on top, and someone else's plan is refused.

**The traversals.** Each returns the paths themselves.
- **Impact of change.** An asset or column reaches:
  - its aliases and the views over it
  - the concepts bound to it (for a column, only the concept fields that read it)
  - transitively derived metrics, then the tools that read or produce them
  - workflow steps, workflows and agents, then the tenants in those agents' scope
  - shares that expose affected data, and their tenants
  - certified knowledge about the affected concepts

  One chain runs 13 hops, from a Postgres table to the Northwind tenant.
- **Access-path audit.** Every route by which an agent, or any agent it may delegate to, reaches data of a class:
  - through its workflows' tools, reading a concept or producing a metric derived from one
  - by planning within its domains

  Shares sending that class to tenants are reported with their contract terms. With `--decide`, each reached asset is also put to the engines, so a reachable-but-denied path stands out. The graph itself decides nothing.
- **Process verification.** Reachability over `NEXT`, every cycle, and whether each control dominates the steps it protects. A failed dominance check returns the shortest bypassing path as a counterexample. The settlement-triage workflow carries two deliberate flaws, a retry loop and an "urgent" branch that skips four-eyes review, and both are found.

## Memory: traces to knowledge to Agent Skills (milestone 7)

```bash
uv run python -m agent --on-behalf-of u_pm_jordan run portfolio-review "holdings, exposure and performance"
uv run python -m connectors sync --only otel        # traces -> episodes
uv run python -m memory mine                        # episodes -> candidates
uv run python -m memory shareability CANDIDATE
uv run python -m memory ratify CANDIDATE --by u_an_sam --scope tenant:t_northwind --reason "..."
uv run python -m memory export-skills               # procedures -> data/skills/<name>/SKILL.md
uv run python -m agent --on-behalf-of u_pm_jordan run portfolio-review "holdings" --skills
```

CoALA's memory types, as implemented here:

| CoALA     | In the graph |
| --------- | ------------ |
| Working   | `ContextPlan`: exactly what the agent was given for one turn |
| Episodic  | `Episode`, from OpenTelemetry traces |
| Semantic  | `KnowledgeItem {kind: semantic}` |
| Procedural | `KnowledgeItem {kind: procedural}`, exported as Agent Skills |

**Pipeline:**
- **Traces.** The agent stub runs a Serverless Workflow and emits OpenTelemetry spans that follow the GenAI and MCP conventions: an `invoke_workflow {agent}` root, and a `tools/call {tool}` span (`execute_tool`) per tool call. Every span carries `context_plan.id`.
- **Planning for a workflow.** The runner plans for every concept the workflow's tools declare they read, so a control step (the restricted-list check) always has a source.
- **Episodes.** The `otel` connector turns each traced run into an `Episode`, `FOLLOWED` to its plan and `USED` (observed) to its tools. Episodes are history and are never retired.
- **Candidates.** `memory mine` proposes knowledge only from repeated evidence (at least two runs). Each candidate has `DERIVED_FROM` links to its episodes and is `ABOUT` concepts. No instance data is recorded.
  - procedures: the same successful tool order
  - source facts: which asset served a concept
  - gaps: concepts plans could not include
- **Ratification (the gate).** A steward of the candidate's domain ratifies (OpenFGA decides). Ratifying creates a `Ratification` and a `KnowledgeItem` (`PROMOTED_FROM`, `RATIFIES`, `BY`), scoped (`SCOPED_TO`) to one of:
  - `user:<id>` or `agent:<id>`: private, and only if that principal can see every tenant the evidence came from
  - `tenant:<id>`: within one tenant
  - `shared`

  Demotion sets `status: deprecated` and `validTo`.
- **Shareability (traversal 5).** Candidate → episodes → plans → assets touched → data classes → tenants → `CONTRACT_ALLOWS`. Only classes OPA marks as tenant data need a tenant's terms, and MNPI may never be shared. The verdict is one of:
  - `shareable`
  - `aggregated_anonymized_only`: sharing it requires the ratifier to attest that it is aggregated and anonymized
  - `tenant_only`
  - `not_shareable`
- **Plans** include certified knowledge about their concepts whose scope covers the request (`INCLUDED`). This is evaluated as of the plan's time.
- **Agent Skills.** Ratified procedures are exported as agentskills.io folders: `SKILL.md` with `name`, `description`, and provenance plus scope in `metadata`, mirrored as `PUBLISHED_AS` → `Skill`. With `--skills`, an agent follows the narrowest skill that covers its run, and demoted knowledge loses its skill.

## Standards demo (milestone 8)

```bash
docker compose --profile agentgateway --profile agent-router up -d   # the gateways, on demand
uv run demo                                    # one run, defaults: autonomous, MCP, no gateway
uv run demo --principal portfolio_manager --route http --engines opa --token obo
uv run demo --principal portfolio_manager --gateway agentgateway --a2a human \
            --lineage --skills --exchange      # every side option on
uv run demo menu                               # interactive: pick per hop, then run
uv run demo matrix                             # the modularity proof (66 runs, ~30 s)
uv run demo matrix --full                      # the whole cartesian product
```

Every run sends the same request: `a_portfolio_analyst` runs `portfolio-review` with *"Show the holdings and market value of my portfolios, and any failed settlements"*. The choices only change which standard or implementation carries each hop:

| Hop | Choices | Carried by |
| --- | --- | --- |
| Principal | `autonomous`, or a persona (`portfolio_manager`, `analyst`, `operations`, `compliance`) or a user id | OpenFGA relationships; the graph intersects host ∩ tenant ∩ process ∩ user ∩ domain |
| Delegation token | `rfc8693`, `obo` | RFC 8693 token exchange (`act` claim), or the IETF agent on-behalf-of draft (authorization code with `requested_actor` and `actor_token`; `IDENTITY_EXPERIMENTAL_AGENT_OBO`) |
| Agent → planner | `mcp`, `http` | MCP `tools/call plan_context`, or `POST /plan` |
| Gateway | `none`, `agentgateway`, `agent-router` | See the profiles above. The HTTP route is never proxied, and the hop table says so |
| Decision behind AuthZEN | `both`, `openfga`, `opa` | AuthZEN 1.0 → OpenFGA, OPA, or both (both must permit). Passed as the plan request's `decision_context.engines` |
| Agent → agent | `none`, `delegate`, `human` | A2A 1.0 `SendMessage`: to `a_settlement_ops`, which exchanges the token again (the `act` chain grows) and runs `settlement-triage`; or to the human review queue (`TASK_STATE_INPUT_REQUIRED`). Through agentgateway on 4001 when chosen |
| Telemetry | on/off | OpenTelemetry GenAI spans → collector → `Episode` (ingested immediately, scoped to the run's trace) |
| Lineage | on/off | OpenLineage START/COMPLETE per read → DataHub (`src/agent/lineage.py`). Datasets resolve to the URNs DataHub's own ingestion created, because GMS runs with `DATAHUB_OPENLINEAGE_COMMONDATASETENV=DEV` |
| Procedures | on/off | Agent Skills: the agent follows the narrowest ratified skill that covers the run |
| Semantic exchange | on/off | Apache Ossie: export the graph's model to YAML (schema-validated), re-import it, export again, and diff. Also diffs the export against the source YAML in `scenarios/` |

**What each run prints:**
- the hop table
- the context plan: scope, concepts, the chosen sources and their residency, included knowledge
- the decision trace: the engines asked and the engines that decided, each policy applied per principal and concept, what the entitlement pre-filter removed, and why
- the tool calls
- the IDs: plan, request, trace, episode (`FOLLOWED` the plan), OpenLineage run IDs with DataHub dataset URNs, and the A2A task
- a ready-to-run **Neo4j Browser query** (http://localhost:7474) that draws the request, the exact entitlement paths behind the scope, the certified bindings to each source's jurisdiction, the data classes with their governing policies, the policies applied, and the included knowledge

`--json` prints all of it as JSON.

**The modularity proof** (`uv run demo matrix`, `src/demo/matrix.py`). For each principal it runs:
- every combination of route × gateway × engines × token
- each side option against that baseline: A2A delegate (direct and through agentgateway), A2A human queue, telemetry, lineage, and skills

It then asserts that:
- every run produced a plan
- within a principal, every run has the same plan fingerprint: scope, concepts and their statuses, selected sources, filters, knowledge and gaps
- tool results are the same within a procedure setting
- each A2A mode has the same outcome
- different principals get different scopes (the canonical case)

Current result: 66 runs; one distinct plan for the autonomous agent (four public mandates) and one for the agent acting for Jordan (`m_nw_global_equity`). The full product (`--full`, 1,296 runs, about 15 minutes with `--workers 6`) also passes, with the same two plans.

**What the A2A choice shows.** The autonomous analyst can hand settlement work to `a_settlement_ops`: the chain `[a_portfolio_analyst, a_settlement_ops]` gets the trading-operations domain and the analyst's mandate ceiling. The same hand-off while acting for Jordan is refused by the planner, because the settlement agent's card allows only autonomous work. That refusal is the correct result, and it is the same for every route.

**Interfaces.** Each hop lives behind a small interface in `src/demo/hops.py` (`Gateway`, the token issuers, the hop table) and in the agent runner's parameters (`planner_route`, `planner_url`, `planner_tool`, `bearer`, `decision_context`, `lineage`, `use_skills`, `trace_enabled`). No choice touches planner code.

**Limits, stated plainly:**
- Agent Router carries MCP only. It forwards the caller's token but does not call AuthZEN per tool call, so A2A goes direct when it is chosen. AuthZEN still decides every concept inside the planner.
- The receiving agent in an A2A delegation reaches its own planner directly, not through the gateway the caller chose.
- Semantic exchange re-imports through the Ossie connector's pure path and does not write to the graph.

### The 3D visual

```bash
uv run demo visual              # record fresh runs (about 30 s), then serve http://127.0.0.1:8770
uv run demo visual --no-export  # serve the last recorded runs (offline-safe for a meeting)
```

A browser page (Three.js, `src/demo/visual/`) that animates the canonical request across three stacked layers: the home systems, the seam graph and the runtime. Nothing on it is invented. `src/demo/visual.py` records real runs for both principals (telemetry and lineage on), takes each plan's scope paths, bindings, decisions and evidence, pulls every node and crossing they touch from Neo4j (with every version of each crossing), runs a slice of the option matrix for plan fingerprints, and writes `data/visual/runs.json`.

How to read it:
- **Thickness is certification:** thick and solid is certified; thin and dashed is a candidate.
- **Color is the principal and the decision:** the agent's ceiling is purple, Jordan's grant blue, in-scope gold, chosen sources amber, permits green, removals red with their reason.
- **Glow means "in this plan".**

The eight steps:
1. The home systems mirror identities into the graph.
2. The request arrives, through the gateway if one is chosen.
3. Scope is the intersection; the three removed mandates turn red when acting for Jordan.
4. Concepts resolve to certified sources down to their jurisdiction.
5. AuthZEN asks OpenFGA and OPA.
6. The plan is recorded.
7. Tools reach the estate around the graph, never through it.
8. The episode and lineage appear.

Controls:
- **The option selectors** show the plan fingerprint for that combination, identical across all of them for a principal.
- **The as-of slider** steps through the moments crossings changed state, so you can watch bindings move from candidate to certified.
- **Views:** Layers and Graph switch the camera; Orbit spins it.
- **Keyboard:** ← and → step through, and space plays.

The page loads Three.js 0.160.0 from jsDelivr, so the first load needs a network connection.
