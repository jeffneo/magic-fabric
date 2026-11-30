// The 3D visual: which domain each concept belongs to (ties concepts to the scope).
MATCH (c:Concept)-[r:IN_DOMAIN]->(d:Domain)
WHERE c.uid IN $concepts AND r.validTo IS NULL
RETURN c.uid AS concept, d.uid AS domain
