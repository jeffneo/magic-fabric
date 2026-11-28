// A concept's domain and its certified bindings at $at (what a plan may use).
MATCH (c:Concept)-[id:IN_DOMAIN]->(d:Domain)
WHERE (c.name = $name OR c.uid = $name)
  AND id.validFrom <= $at AND (id.validTo IS NULL OR id.validTo > $at)
OPTIONAL MATCH (c)-[b:BOUND_TO]->(a:Asset)
  WHERE b.status = 'certified' AND b.validFrom <= $at AND (b.validTo IS NULL OR b.validTo > $at)
RETURN c.uid AS uid, c.name AS name, d.name AS domain,
       [x IN collect({asset: a.qualifiedName, route: b.route, cid: b.cid})
        WHERE x.asset IS NOT NULL] AS bindings
