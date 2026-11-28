// A tool and the domains its required scopes cover, at $at.
MATCH (t:Tool {uid: $uid})
WHERE t.retiredAt IS NULL OR t.retiredAt > $at
OPTIONAL MATCH (t)-[r:REQUIRES]->(:Scope)-[c:COVERS]->(d:Domain)
  WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at) AND c.validTo IS NULL
RETURN t.uid AS uid, t.name AS name, collect(DISTINCT d.name) AS domains
