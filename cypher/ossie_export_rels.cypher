// Currently valid crossings out of Ossie nodes, asserted by anyone: a binding a
// person certified or added in the graph exports just like one the connector made.
MATCH (a)-[r]->(b)
WHERE a.homeSystem = 'ossie' AND a.retiredAt IS NULL AND r.validTo IS NULL
  AND type(r) IN ['IN_DOMAIN', 'HAS_DIMENSION', 'DEFINED_ON', 'DERIVED_FROM', 'RELATES_TO', 'BOUND_TO']
  AND (b.retiredAt IS NULL)
RETURN type(r) AS type, a.uid AS from, b.uid AS to, properties(r) AS props,
       b.qualifiedName AS assetName
