// Mandates a principal's scopes cover at $at: through a whole business line (a user's
// grant or an agent's ceiling) or a single mandate. Only certified, valid crossings
// count. The path is the explanation.
MATCH (p:Principal {uid: $principal})
CALL (p) {
  MATCH path = (p)-[g:GRANTED|HAS_CEILING]->(:Scope)-[:COVERS]->(:BusinessLine)
               <-[:IN_BUSINESS_LINE]-(m:Mandate)
  RETURN m, g, path
  UNION
  MATCH path = (p)-[g:GRANTED|HAS_CEILING]->(:Scope)-[:COVERS]->(m:Mandate)
  RETURN m, g, path
}
WITH m, g, path
WHERE all(r IN relationships(path) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
  AND all(n IN nodes(path) WHERE n.retiredAt IS NULL OR n.retiredAt > $at)
RETURN m.name AS mandate, type(g) AS grant, g.policyRef AS policyRef, path
ORDER BY mandate
