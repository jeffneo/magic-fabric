// The gate between observation and knowledge: a person's ratification promotes a
// candidate to a knowledge item, scoped. All crossings carry governance properties.
MATCH (k:Candidate {uid: $candidate})
MATCH (u:Principal {uid: $userUid})
MATCH (target {uid: $targetUid})
MERGE (sc:Scope {uid: $scopeUid})
  ON CREATE SET sc.homeSystem = 'memory', sc.externalId = $scopeKey, sc.name = $scopeKey,
                sc.covers = $scopeKey, sc.version = '1', sc.syncedAt = $now
WITH k, u, target, sc
CALL (sc, target) {
  WITH sc, target
  WHERE NOT EXISTS { MATCH (sc)-[c:COVERS]->(target) WHERE c.validTo IS NULL }
  CREATE (sc)-[:COVERS {cid: 'COVERS:' + randomUUID(), status: 'certified',
                        method: 'declared', assertedBy: 'memory', certifiedBy: 'memory',
                        validFrom: $now, crossingKey: ''}]->(target)
}
CREATE (r:Ratification {uid: $ratificationUid, at: $now, reason: $reason, scope: $scopeKey,
                        decisionRef: $decisionRef, verdict: $verdict,
                        attestedAggregated: $attested})
CREATE (r)-[:BY]->(u)
CREATE (r)-[:RATIFIES {cid: 'RATIFIES:' + randomUUID(), status: 'certified',
                       method: 'declared', assertedBy: $by, certifiedBy: $by,
                       validFrom: $now, crossingKey: ''}]->(k)
CREATE (ki:KnowledgeItem {uid: $knowledgeUid, kind: k.kind, statement: k.statement,
                          procedure: k.procedure, workflow: k.workflow, agent: k.agent,
                          status: 'certified', validFrom: $now, ratifiedBy: $by,
                          scope: $scopeKey})
CREATE (ki)-[:PROMOTED_FROM {cid: 'PROMOTED_FROM:' + randomUUID(), status: 'certified',
                             method: 'declared', assertedBy: $by, certifiedBy: $by,
                             validFrom: $now, crossingKey: ''}]->(k)
CREATE (ki)-[:SCOPED_TO {cid: 'SCOPED_TO:' + randomUUID(), status: 'certified',
                         method: 'declared', assertedBy: $by, certifiedBy: $by,
                         validFrom: $now, crossingKey: ''}]->(sc)
RETURN ki.uid AS knowledge, r.uid AS ratification
