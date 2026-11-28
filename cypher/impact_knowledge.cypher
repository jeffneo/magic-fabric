// Certified knowledge about any of $concepts (memory arrives with milestone 7).
MATCH (k:KnowledgeItem)-[:PROMOTED_FROM]->(:Candidate)-[:ABOUT]->(c:Concept)
WHERE c.uid IN $concepts AND coalesce(k.status, 'certified') <> 'deprecated'
RETURN k.uid AS knowledge, c.uid AS concept
