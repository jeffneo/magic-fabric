// A workflow's steps, which are reachable from its start, which are terminal, and
// which controls guard or protect them.
MATCH (w:Workflow {name: $workflow})-[st:STARTS_AT]->(s0:Step) WHERE st.validTo IS NULL
MATCH (s:Step {workflow: $workflow}) WHERE s.retiredAt IS NULL
OPTIONAL MATCH p = SHORTEST 1 (s0)-[:NEXT]->{0,50}(s)
RETURN s.uid AS uid, s.name AS name, p IS NOT NULL AS reachable,
       NOT EXISTS { MATCH (s)-[n:NEXT]->() WHERE n.validTo IS NULL } AS terminal,
       [(c:Control)-[g:GUARDS]->(s) WHERE g.validTo IS NULL | c.uid] AS guardedBy,
       COLLECT { MATCH (c:Control {workflow: $workflow}) WHERE s.uid IN c.protects
                 RETURN c.uid } AS protectedBy
ORDER BY s.ordinal
