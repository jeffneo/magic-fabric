// Workflow steps using any of $tools, the workflow they sit in, and the agent that
// executes it. One shortest path from the workflow's start to each step.
MATCH (ag:Agent)-[e:EXECUTES]->(w:Workflow)-[st:STARTS_AT]->(s0:Step)
WHERE e.validTo IS NULL AND st.validTo IS NULL
MATCH p = SHORTEST 1 (s0)-[:NEXT]->{0,50}(s:Step)
MATCH (s)-[u:USES]->(t:Tool)
WHERE t.uid IN $tools AND u.validTo IS NULL
RETURN ag.uid AS agent, ag.agentId AS agentId, w.uid AS workflow, w.name AS workflowName,
       s.uid AS step, s.name AS stepName, t.uid AS tool,
       [ag.uid, 'EXECUTES', w.uid, 'STARTS_AT'] + [n IN nodes(p) | n.uid] AS head
