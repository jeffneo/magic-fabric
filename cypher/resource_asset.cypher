// An asset's data classes at $at, including what it inherits: a Trino alias takes its
// native twin's classes (SAME_AS), and a virtual view takes the classes of the physical
// assets it virtualizes (VIRTUALIZED_BY). The path explains each class.
MATCH (a:Asset)
WHERE (a.qualifiedName = $name OR a.externalId = $name) AND NOT a:Field
  AND (a.retiredAt IS NULL OR a.retiredAt > $at)
OPTIONAL MATCH path = (a)-[:SAME_AS*0..1]-(:Asset)<-[:VIRTUALIZED_BY*0..1]-(:Asset)
                      -[:SAME_AS*0..1]-(:Asset)-[:CLASSIFIED_AS]->(dc:DataClass)
WHERE all(r IN relationships(path) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN a.uid AS uid, a.qualifiedName AS name, a.platform AS platform,
       dc.name AS dataClass, path
