// From a concept, through a certified binding, to an asset classified $dataClass
// (directly, through an alias, or through what a view virtualizes).
MATCH tail = (c:Concept {uid: $concept})-[b:BOUND_TO]->(a:Asset)-[:SAME_AS]-{0,1}(:Asset)
             <-[:VIRTUALIZED_BY]-{0,1}(:Asset)-[:SAME_AS]-{0,1}(x:Asset)
             -[:CLASSIFIED_AS]->(dc:DataClass {name: $dataClass})
WHERE b.status = 'certified'
  AND all(r IN relationships(tail) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN a.qualifiedName AS boundAsset, x.uid AS classifiedAsset, x.platform AS platform, tail
ORDER BY length(tail)
