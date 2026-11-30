// The 3D visual: identity of each node a plan touches (no properties beyond a name).
MATCH (n) WHERE n.uid IN $uids
RETURN n.uid AS uid, labels(n) AS labels, coalesce(n.name, n.externalId, n.uid) AS name
