// A concept's dimension fields (their Ossie definitions), for field-level impact.
MATCH (c:Concept {uid: $concept})-[h:HAS_DIMENSION]->(d:Dimension)
WHERE h.validTo IS NULL
RETURN d.name AS name, d.definition AS definition
