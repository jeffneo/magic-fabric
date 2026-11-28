// Ossie mirror nodes that are still live (not retired).
MATCH (n)
WHERE n.homeSystem = 'ossie' AND n.retiredAt IS NULL
  AND (n:Domain OR n:Concept OR n:Dimension OR n:Metric)
RETURN n.uid AS uid,
       [l IN labels(n) WHERE l IN ['Domain', 'Concept', 'Dimension', 'Metric']][0] AS label,
       properties(n) AS props
