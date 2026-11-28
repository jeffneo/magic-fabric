// Every crossing touching a node that was valid at $at, with its status then.
MATCH (n {uid: $uid})-[r]-(m)
WHERE r.cid IS NOT NULL
  AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
  AND ($type IS NULL OR type(r) = $type)
RETURN type(r) AS type, startNode(r).uid AS fromUid, endNode(r).uid AS toUid,
       r.status AS status, r.cid AS cid, r.assertedBy AS assertedBy,
       r.certifiedBy AS certifiedBy, r.validFrom AS validFrom, r.validTo AS validTo
ORDER BY type, fromUid, toUid
