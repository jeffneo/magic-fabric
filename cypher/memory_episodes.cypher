// Episodes and the plans they followed (the miner's evidence).
MATCH (e:Episode)-[f:FOLLOWED]->(p:ContextPlan)
WHERE f.validTo IS NULL
RETURN e.uid AS episode, e.agent AS agent, e.workflow AS workflow, e.status AS status,
       e.toolCalls AS toolCalls, e.startedAt AS startedAt, p.uid AS plan, p.body AS body
ORDER BY e.startedAt
