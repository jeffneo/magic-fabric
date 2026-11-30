// The 3D visual: bindings proposed but not yet certified, for the plan's concepts.
MATCH (c:Concept)-[r:BOUND_TO]->(a:Asset)
WHERE c.uid IN $concepts AND r.validTo IS NULL AND r.status = 'candidate'
RETURN c.uid AS concept, a.uid AS asset, coalesce(a.name, a.uid) AS name
