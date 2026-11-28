// A node by uid, whatever its label.
MATCH (n {uid: $uid})
RETURN n.uid AS uid, labels(n) AS labels, n.retiredAt AS retiredAt
