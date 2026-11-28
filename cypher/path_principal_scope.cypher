// Principal -> granted scopes (or ceilings) -> what they cover, as of $at.
MATCH p = (u:Principal {name: $principal})-[g:GRANTED|HAS_CEILING]->(s:Scope)-[c:COVERS]->(anchor)
WHERE all(r IN relationships(p) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN u.name AS principal, type(g) AS grant, g.policyRef AS policyRef,
       labels(anchor) AS anchorLabels, anchor.name AS covers, p
ORDER BY covers
