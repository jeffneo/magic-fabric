// A candidate, its domain (through what it is about), and any live knowledge from it.
MATCH (k:Candidate {uid: $candidate})
OPTIONAL MATCH (k)-[a:ABOUT]->(:Concept)-[i:IN_DOMAIN]->(d:Domain)
  WHERE a.validTo IS NULL AND i.validTo IS NULL
OPTIONAL MATCH (ki:KnowledgeItem)-[p:PROMOTED_FROM]->(k)
  WHERE ki.status = 'certified' AND ki.validTo IS NULL
RETURN properties(k) AS candidate, collect(DISTINCT d.name) AS domains,
       collect(DISTINCT ki.uid) AS liveKnowledge
