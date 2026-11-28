// The planner's vocabulary at $at: every live concept with its domain, its Ossie
// definition (for synonyms), and the names of the metrics defined on or derived from it.
MATCH (c:Concept)-[id:IN_DOMAIN]->(d:Domain)
WHERE c.retiredAt IS NULL AND id.validFrom <= $at AND (id.validTo IS NULL OR id.validTo > $at)
OPTIONAL MATCH (m:Metric)-[r:DEFINED_ON|DERIVED_FROM]->(c)
  WHERE m.retiredAt IS NULL AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
RETURN c.uid AS uid, c.name AS name, d.name AS domain, c.definition AS definition,
       collect(DISTINCT m.name) AS metrics
ORDER BY uid
