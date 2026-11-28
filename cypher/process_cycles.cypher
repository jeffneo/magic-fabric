// Cycles over NEXT in a workflow: every loop, as the path around it.
MATCH p = (s:Step {workflow: $workflow})-[:NEXT]->{1,50}(s)
WHERE all(r IN relationships(p) WHERE r.validTo IS NULL)
RETURN [n IN nodes(p) | n.name] AS loop, p
