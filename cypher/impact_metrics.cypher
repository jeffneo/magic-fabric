// Metrics derived from a concept, directly or through other metrics, at $at.
MATCH p = (m:Metric)-[:DERIVED_FROM*1..5]->(c:Concept {uid: $concept})
WHERE all(r IN relationships(p) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
  AND m.retiredAt IS NULL
RETURN m.uid AS metric, m.name AS name, m.expression AS expression, m.scope AS scope,
       [n IN nodes(p) | n.uid] AS chain, p
ORDER BY length(p)
