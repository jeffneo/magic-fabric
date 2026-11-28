// A concept's certified bindings at $at, each traced to where its data physically lives:
// the bound asset, its native twin (Trino aliases follow SAME_AS), source, jurisdiction.
MATCH (c:Concept {uid: $concept})-[b:BOUND_TO]->(a:Asset)
WHERE b.status = 'certified' AND b.validFrom <= $at AND (b.validTo IS NULL OR b.validTo > $at)
OPTIONAL MATCH hp = (a)-[:SAME_AS*0..1]->(home:Asset)-[:SERVED_BY]->(src:Source)
                    -[:LOCATED_IN]->(j:Jurisdiction)
WHERE NOT (home)-[:SAME_AS]->()
  AND all(r IN relationships(hp) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN b.cid AS cid, b.route AS route, b.mode AS mode, b.authority AS authority,
       b.freshness AS freshness, b.latencyClass AS latencyClass, b.rationale AS rationale,
       b.ordinal AS ordinal, b.certifiedBy AS certifiedBy, a.uid AS assetUid,
       a.qualifiedName AS asset, labels(a) AS assetLabels, home.qualifiedName AS homeAsset,
       src.platform AS platform, j.code AS jurisdiction, hp
ORDER BY ordinal
