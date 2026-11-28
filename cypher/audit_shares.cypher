// Shares that expose data of class $dataClass: an asset classified so (or a view over
// one), or a metric derived from a concept bound to one. With the tenant's terms.
MATCH (sh:Share)-[e:EXPOSES]->(x) WHERE e.validTo IS NULL
MATCH (sh)-[t:TO]->(tenant:Principal) WHERE t.validTo IS NULL
CALL (x) {
  MATCH p = (x:Asset)-[:SAME_AS]-{0,1}(:Asset)<-[:VIRTUALIZED_BY]-{0,1}(:Asset)
            -[:SAME_AS]-{0,1}(:Asset)-[:CLASSIFIED_AS]->(:DataClass {name: $dataClass})
  RETURN p LIMIT 1
  UNION
  MATCH p = (x:Metric)-[:DERIVED_FROM]->{1,5}(:Concept)-[b:BOUND_TO]->(:Asset)
            -[:SAME_AS]-{0,1}(:Asset)-[:CLASSIFIED_AS]->(:DataClass {name: $dataClass})
  WHERE b.status = 'certified'
  RETURN p LIMIT 1
}
OPTIONAL MATCH (tenant)-[ca:CONTRACT_ALLOWS]->(:DataClass {name: $dataClass})
  WHERE ca.validTo IS NULL
RETURN sh.name AS share, tenant.name AS tenant, coalesce(x.qualifiedName, x.name) AS exposes,
       ca.aggregateOnly AS aggregateOnly, ca.anonymizedOnly AS anonymizedOnly,
       [sh.uid, 'TO', tenant.uid] AS to, [sh.uid, 'EXPOSES'] AS head, p
