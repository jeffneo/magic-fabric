// Concept bindings a plan may use at $at: certified and valid then (CLAUDE.md
// traversal 1). Candidates and deprecated bindings are excluded.
MATCH (c:Concept)-[b:BOUND_TO]->(a:Asset)
WHERE ($concept IS NULL OR c.name = $concept)
  AND b.status = 'certified'
  AND b.validFrom <= $at AND (b.validTo IS NULL OR b.validTo > $at)
RETURN c.uid AS concept, a.qualifiedName AS asset, b.route AS route, b.mode AS mode,
       b.authority AS authority, b.freshness AS freshness, b.latencyClass AS latencyClass,
       b.certifiedBy AS certifiedBy, b.certifiedAt AS certifiedAt, b.cid AS cid
ORDER BY concept, b.ordinal
