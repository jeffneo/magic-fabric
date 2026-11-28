// The semantic domain a crossing belongs to: the Domain its from-node (or to-node)
// sits in, through currently valid IN_DOMAIN / DEFINED_ON / HAS_DIMENSION crossings.
// Nothing found means the crossing is outside the semantic model (the estate).
UNWIND [[0, $fromUid], [1, $toUid]] AS end
MATCH (n {uid: end[1]})
MATCH p = (n)-[:IN_DOMAIN|DEFINED_ON|HAS_DIMENSION*0..2]-(d:Domain)
WHERE all(r IN relationships(p) WHERE r.validTo IS NULL)
RETURN d.name AS domain, end[0] AS side, length(p) AS hops
ORDER BY side, hops
LIMIT 1
