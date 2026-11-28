// The processes a principal works in, the host above them, and the domains those
// processes cover, at $at. Certified, valid crossings only.
MATCH path = (p:Principal {uid: $principal})-[:MEMBER_OF]->(pr:Process)-[:MEMBER_OF]->(h:Host)
WHERE all(r IN relationships(path) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
OPTIONAL MATCH dpath = (pr)-[:GRANTED]->(:Scope)-[:COVERS]->(d:Domain)
WHERE all(r IN relationships(dpath) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN pr.name AS process, h.name AS host, d.name AS domain, path, dpath
ORDER BY process, domain
