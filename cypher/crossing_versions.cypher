// Every version of one crossing (same endpoints, type, key and asserter), oldest first.
MATCH (a)-[r]->(b) WHERE r.cid = $cid
MATCH (a)-[v]->(b)
WHERE type(v) = type(r) AND v.crossingKey = r.crossingKey AND v.assertedBy = r.assertedBy
RETURN v.cid AS cid, v.supersedes AS supersedes, v.status AS status,
       v.validFrom AS validFrom, v.validTo AS validTo, v.version AS version,
       v.certifiedBy AS certifiedBy, v.deprecatedBy AS deprecatedBy,
       v.statusReason AS reason, v.decisionRef AS decisionRef
ORDER BY v.validFrom
