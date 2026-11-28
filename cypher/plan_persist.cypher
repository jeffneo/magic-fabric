// Record a request and its context plan, with what the plan selected and the policy
// decisions it applied. Runtime records: immutable facts about one plan.
CREATE (r:Request {uid: $requestId, intent: $intent, receivedAt: $at, mode: $mode,
                   principals: $principals})
WITH r
MATCH (ag:Agent {uid: $agentUid})
CREATE (r)-[:BY {role: 'agent'}]->(ag)
WITH r
OPTIONAL MATCH (u:Principal {uid: $userUid})
FOREACH (_ IN CASE WHEN u IS NULL THEN [] ELSE [1] END |
  CREATE (r)-[:BY {role: 'on_behalf_of'}]->(u))
WITH r
CALL (r) {
  UNWIND range(0, size($viaUids) - 1) AS i
  MATCH (v:Agent {uid: $viaUids[i]})
  CREATE (r)-[:BY {role: 'via', hop: i + 1}]->(v)
}
CREATE (p:ContextPlan {uid: $planId, createdAt: $at, asOf: $at, body: $body,
                       concepts: $concepts, mandates: $mandates, tenants: $tenants,
                       domains: $domains})
CREATE (p)-[:FOR]->(r)
WITH p
CALL (p) {
  UNWIND $selected AS s
  MATCH (a:Asset {uid: s.assetUid})
  CREATE (p)-[:SELECTED {concept: s.concept, rank: s.rank, route: s.route,
                         bindingCid: s.cid, score: s.score}]->(a)
}
CALL (p) {
  UNWIND $applied AS x
  MATCH (pr:PolicyRef {uid: x.policy})
  CREATE (p)-[:APPLIED {decision: x.decision, engine: x.engine, principal: x.principal,
                        concept: x.concept}]->(pr)
}
CALL (p) {
  UNWIND $knowledge AS k
  MATCH (ki:KnowledgeItem {uid: k})
  CREATE (p)-[:INCLUDED]->(ki)
}
RETURN p.uid AS planId
