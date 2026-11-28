// What OPA needs to know about a principal, from the graph: personas, and the business
// lines its scopes reach (directly, or through the mandates it is granted).
MATCH (p:Principal {uid: $principal})
OPTIONAL MATCH (p)-[hp:HOLDS_PERSONA]->(pe:Persona)
  WHERE hp.status = 'certified' AND hp.validFrom <= $at AND (hp.validTo IS NULL OR hp.validTo > $at)
WITH p, collect(DISTINCT pe.name) AS personas
OPTIONAL MATCH path = (p)-[:GRANTED|HAS_CEILING]->(:Scope)-[:COVERS]->(x)
WHERE (x:BusinessLine OR x:Mandate)
  AND all(r IN relationships(path) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
OPTIONAL MATCH (x)-[ib:IN_BUSINESS_LINE]->(mbl:BusinessLine)
  WHERE ib.status = 'certified' AND ib.validTo IS NULL
WITH p, personas, collect(DISTINCT CASE WHEN x:BusinessLine THEN x.name ELSE mbl.name END)
     AS lines
RETURN p.uid AS uid, p.name AS id, personas, [l IN lines WHERE l IS NOT NULL] AS businessLines
