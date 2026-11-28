// Concept -> how it is served -> where the data physically lives, as of $at.
// A Trino table is an alias: follow SAME_AS to the native asset before asking where
// it is hosted. A virtual view has no native twin; it lives in the virtual layer.
MATCH p = (c:Concept {name: $concept})-[b:BOUND_TO]->(a:Asset)-[:SAME_AS*0..1]->(home:Asset)
          -[s:SERVED_BY]->(src:Source)-[l:LOCATED_IN]->(j:Jurisdiction)
WHERE NOT (home)-[:SAME_AS]->()
  AND all(r IN relationships(p) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN c.name AS concept, b.role AS role, b.route AS route, b.mode AS mode,
       b.status AS status, a.qualifiedName AS asset, labels(a) AS assetLabels,
       home.qualifiedName AS homeAsset, src.platform AS platform, j.code AS jurisdiction, p
ORDER BY b.ordinal
