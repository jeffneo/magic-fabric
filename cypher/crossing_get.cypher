// One crossing version by its cid, with its endpoints (any type; cid is "<TYPE>:<uuid>").
MATCH (a)-[r]->(b)
WHERE r.cid = $cid
RETURN type(r) AS type, properties(r) AS props,
       a.uid AS fromUid, labels(a) AS fromLabels, a.retiredAt AS fromRetired,
       b.uid AS toUid, labels(b) AS toLabels, b.retiredAt AS toRetired
