// The modes an agent may act in at $at (from its A2A card), certified and valid.
MATCH (ag:Agent {uid: $agent})-[r:ACTS_AS]->(p:Principal)
WHERE r.status = 'certified' AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
  AND ag.retiredAt IS NULL
RETURN r.mode AS mode, p.uid AS principal
