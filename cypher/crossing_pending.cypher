// The review queue: currently valid candidate crossings, with their domain.
MATCH (a)-[r]->(b)
WHERE r.status = 'candidate' AND r.validTo IS NULL
  AND ($type IS NULL OR type(r) = $type)
  AND a.retiredAt IS NULL AND b.retiredAt IS NULL
OPTIONAL MATCH p = (a)-[:IN_DOMAIN|DEFINED_ON|HAS_DIMENSION*0..2]-(d:Domain)
WHERE all(x IN relationships(p) WHERE x.validTo IS NULL)
WITH a, r, b, head(collect(d.name)) AS domain
WHERE $domain IS NULL OR coalesce(domain, 'estate') = $domain
RETURN r.cid AS cid, type(r) AS type, a.uid AS fromUid, b.uid AS toUid,
       coalesce(domain, 'estate') AS domain, r.method AS method, r.assertedBy AS assertedBy,
       r.validFrom AS since, properties(r) AS props
ORDER BY domain, type, fromUid, toUid
