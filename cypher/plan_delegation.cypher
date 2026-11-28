// Each hop of an A2A chain must be allowed: the earlier agent MAY_DELEGATE_TO the
// next one (from their A2A cards), certified and valid at $at.
UNWIND range(0, size($chain) - 2) AS i
OPTIONAL MATCH (a:Agent {uid: $chain[i]})-[r:MAY_DELEGATE_TO]->(b:Agent {uid: $chain[i + 1]})
  WHERE r.status = 'certified' AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
RETURN $chain[i] AS from, $chain[i + 1] AS to, r IS NOT NULL AS allowed
