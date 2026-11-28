// Is a binding version still the current one? (For drift in explain_plan.)
MATCH ()-[b:BOUND_TO]->() WHERE b.cid = $cid
OPTIONAL MATCH ()-[n:BOUND_TO]->() WHERE n.supersedes = $cid
RETURN b.validTo AS endedAt, n.status AS supersededBy
