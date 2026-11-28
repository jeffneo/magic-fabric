// What a candidate was learned from: its episodes, the plans they followed, the assets
// those plans selected and the tenants in their scope. The path is the evidence trail.
MATCH (k:Candidate {uid: $candidate})
MATCH p = (k)-[d:DERIVED_FROM]->(e:Episode)-[:FOLLOWED]->(cp:ContextPlan)
WHERE d.validTo IS NULL
OPTIONAL MATCH (cp)-[s:SELECTED]->(a:Asset)
RETURN e.uid AS episode, cp.uid AS plan, cp.tenants AS tenants, a.qualifiedName AS asset,
       p, [cp.uid, 'SELECTED', a.uid] AS selected
