// Assets a change to $asset reaches: itself, its aliases (SAME_AS) and the views that
// virtualize it (VIRTUALIZED_BY, downstream only), at $at.
MATCH (a:Asset)
WHERE (a.qualifiedName = $asset OR a.externalId = $asset) AND NOT a:Field
  AND (a.retiredAt IS NULL OR a.retiredAt > $at)
MATCH p = (a)-[:SAME_AS*0..1]-(:Asset)-[:VIRTUALIZED_BY*0..1]->(:Asset)-[:SAME_AS*0..1]-(z:Asset)
WHERE all(r IN relationships(p) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN z.uid AS uid, z.qualifiedName AS name, z.platform AS platform, p
ORDER BY length(p)
