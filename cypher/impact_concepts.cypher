// Concepts bound (and not deprecated) to any of $assets at $at.
MATCH p = (c:Concept)-[b:BOUND_TO]->(z:Asset)
WHERE z.uid IN $assets AND b.status <> 'deprecated'
  AND b.validFrom <= $at AND (b.validTo IS NULL OR b.validTo > $at)
RETURN c.uid AS concept, c.name AS name, c.definition AS definition, b.status AS status,
       z.uid AS asset, p
