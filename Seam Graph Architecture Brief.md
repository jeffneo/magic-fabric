# Seam Graph: Architecture Brief

Nov 28, 2026 · @Jeff Davis

Agents now act across a dozen systems, but nothing governs the connections between those systems. The seam graph holds those connections as governed, time-bounded data in Neo4j, and turns a principal plus an intent into a recorded, scoped context plan, without sitting in the data path or making access decisions.

## The problem

Every system an agent touches governs what it owns: the catalog owns assets, the policy engine owns decisions, the warehouse owns rows. Nobody owns the connections between them.

Which physical source serves a business concept, which policy governs it, whether an agent may reach it and on whose behalf, and where a piece of agent memory came from: today these answers live in tool code. They are untested, unversioned, and cannot be audited after the fact.

## The approach

Every system stays the system of record for what it owns. The graph mirrors only identities and holds the governed crossings between systems.

&#91;embedded content: seam graph architecture · 6 home systems, 1 graph, 4 runtime steps\]

At runtime the planner reads certified crossings, asks OpenFGA and OPA through AuthZEN, and records the plan back in the graph. Tools execute that plan as the caller, and the sources enforce their own policies.

## One request, end to end

The same agent asking the same question gets a different, correct scope depending on whom it acts for, and every difference is explained by a path in the graph.

1. **Token.** The agent presents its own token, or one exchanged to act for a user (OAuth 2.0 Token Exchange, RFC 8693). The `act` claim names every agent in the chain.
2. **Scope first.** The planner intersects host ∩ tenant ∩ process ∩ user ∩ domain over certified, currently valid crossings, before anything is fetched. Each element of the scope carries the path that justifies it.
3. **Concepts to sources.** The intent is matched against the semantic model (Apache Ossie). Certified bindings are ranked by authority, freshness, latency and custody; residency comes from the source's jurisdiction.
4. **Decisions.** For each concept and principal, an AuthZEN 1.0 endpoint asks OpenFGA, OPA or both, with context from the graph. The graph never decides.
5. **Record.** The plan is persisted with the assets it selected, the policies applied and the knowledge included.
6. **Execution.** Tools run only what the plan names, under the caller's identity. Postgres row-level security and Trino's OPA plugin enforce at the source.

The canonical test, for the intent "Show the holdings and market value of my portfolios, and any failed settlements":

| Plan element | Autonomous | On behalf of Jordan (portfolio manager) |
| --- | --- | --- |
| Mandates in scope | 4, public business line | 1, m\_nw\_global\_equity |
| Tenants in scope | 4 | 1, t\_northwind |
| Removed, with reason | None | 3 mandates the agent holds and Jordan does not |
| Settlement data | Excluded: domain outside scope | Excluded: domain outside scope |
| Concepts and sources chosen | Same | Same |

## Why a graph, and why Neo4j

Every useful governance question chains 5–10 crossings with conditions on the relationships themselves, and the path that answers it is also the evidence.

| Question | Path that answers it | Typical hops |
| --- | --- | --- |
| What may this agent see for this request? | Request → Agent → ceiling ∩ tenant ∩ process ∩ user → Domain → Concept → certified BOUND\_TO → Asset → Source → Jurisdiction | 8–10 |
| What breaks if this field changes? | Field → Asset → Concept → derived Metrics (transitive) → Tool → Step → Workflow → Agent → Tenant | 7–10, variable |
| Every route from agent X to MNPI? | Agent → delegation chain (transitive) → Tool → Metric → Concept → Asset → DataClass, plus Share → Tenant | 6+, variable |
| Can this learned memory leave its tenant? | Candidate → Episode → Plan → Asset → DataClass → Tenant → CONTRACT\_ALLOWS | 6 |

In relational tables each of these is a recursive join written and tuned per question, and it returns rows without the path that explains them. The prototype relies on four Neo4j capabilities:

- **Paths as values.** Cypher returns and persists whole paths. Quantified path patterns express variable-length, predicate-filtered hops in one query, in a language aligned with ISO GQL (ISO/IEC 39075).
- **Constrained relationship properties.** Governance fields (status, method, assertedBy, validFrom) live on relationships, and Enterprise constraints reject a crossing that lacks them.
- **History without copies.** Crossings are ended, never deleted, so the scope at any past moment is one predicate away.
- **Operability.** Several databases per instance give throwaway as-of and test graphs; Neo4j Browser shows any plan's paths to people who will never read Cypher.

## Boundaries

The seam graph is deliberately narrow, which is what lets it sit alongside existing platforms without replacing any of them.

- **Not in the data path.** Tools execute the plan. The graph never issues SQL or touches a row, so its latency never sits under a query.
- **Not a policy engine.** OpenFGA and OPA decide. The graph stores references to their policies and supplies context.
- **Not a catalog.** DataHub remains the system of record for assets; the graph mirrors identities only.
- **Not a data copy.** No positions, trades or documents: only identities, versions, crossings and a few scope anchors (tenants, business lines, mandates).

## Evidence

Each claim above is backed by a result from the running prototype, all against a live stack of the real open-source services.

| Claim | Result in the prototype |
| --- | --- |
| Only the principal changes the plan | Full option matrix of 1,296 runs (route, gateway, decision engine, token, A2A, telemetry, lineage, skills): one distinct plan per principal |
| Scope narrows under delegation | Autonomous: 4 mandates. For Jordan: 1, with the 3 removals recorded and explained |
| Every traversal returns its path | 175 automated tests; each traversal test asserts on the result and on the returned path |
| Decisions stay with the engines | Each plan records which engine decided each concept, under which policy (for example OpenFGA domain#worker, OPA seam.dataclass/allow) |
| Evidence is joined up | Each run's trace becomes an Episode linked to its plan; each read becomes an OpenLineage run in DataHub carrying the plan id |
| History is replayable | Crossings carry validFrom and validTo; as-of queries return what was true at a past moment |
| Knowledge is gated | A candidate needs two or more successful runs and a steward's ratification before it becomes knowledge or an Agent Skill |

## Prototype versus production

The components and their wiring are real; identity and data are mocked, and a few seams are simplified. None of these affect the graph's role as planner and evidence store.

| Area | In the prototype | In production |
| --- | --- | --- |
| Components | Real open-source services: Neo4j Enterprise, DataHub, OpenFGA, OPA, Trino, Iceberg on Polaris, Postgres | The same, or existing equivalents behind the same interfaces |
| Identity | Local JWT issuer, mocked | The organization's identity provider, with OAuth token exchange |
| Data | Synthetic investment-operations estate | One real domain to start |
| Gateways | agentgateway calls AuthZEN per tool call; Agent Router forwards the caller's token only | The chosen gateway, with AuthZEN wired in |
| Intent | Deterministic match against the semantic model | The same, optionally LLM-assisted |
| Deployment | Single node, Docker Compose | Neo4j cluster or Aura; planner run highly available |

## A pilot shape

A pilot keeps the prototype's shape and swaps in the organization's own systems on one domain.

- **Scope.** One business domain; the existing catalog and policy engine through connectors and the AuthZEN endpoint; two agents, one autonomous and one acting for users.
- **Prove.** The two-principal canonical test on real data; impact-of-change and access-path audits returned as paths; the option matrix passing on the chosen gateway.
- **Decide.** Success criteria agreed up front; the production path chosen from the results.

Open questions:

- [ ] Pilot duration and team: \[to agree\]
- [ ] The governance question the architects cannot answer today, to become the pilot's headline result
