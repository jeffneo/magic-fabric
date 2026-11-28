// Change a crossing's status by versioning it: end the open version and open a copy
// with the new status, linked by `supersedes`. History keeps both. The new version's
// properties are built as one map (cid is unique per type, so it is never copied).
MATCH (a)-[r]->(b)
WHERE r.cid = $cid AND r.validTo IS NULL
WITH a, r, b, properties(r) AS old
SET r.validTo = $now
WITH a, b, old
CREATE (a)-[rel:$($type)]->(b)
SET rel = old {
  .*,
  cid: $newCid, supersedes: old.cid,
  validFrom: $now, validTo: null,
  status: $status, statusReason: $reason, decisionRef: $decisionRef,
  decidedBy: $by, decidedAt: $now,
  certifiedBy: CASE WHEN $status = 'certified' THEN $by ELSE old.certifiedBy END,
  certifiedAt: CASE WHEN $status = 'certified' THEN $now ELSE old.certifiedAt END,
  deprecatedBy: CASE WHEN $status = 'deprecated' THEN $by END,
  deprecatedAt: CASE WHEN $status = 'deprecated' THEN $now END
}
RETURN rel.cid AS cid
