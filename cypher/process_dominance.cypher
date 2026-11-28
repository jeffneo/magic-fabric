// Does $control dominate $terminal? Look for a counterexample: a path from the start
// to the terminal step that passes no step the control guards. Each step entered is
// filtered inside the quantified pattern, so the shortest search only walks bypasses.
MATCH (w:Workflow {name: $workflow})-[st:STARTS_AT]->(s0:Step) WHERE st.validTo IS NULL
  AND NOT EXISTS { MATCH (:Control {uid: $control})-[g:GUARDS]->(s0) WHERE g.validTo IS NULL }
MATCH (t:Step {uid: $terminal})
MATCH p = SHORTEST 1 (s0)(()-[x:NEXT]->(n:Step)
  WHERE x.validTo IS NULL AND NOT EXISTS {
    MATCH (:Control {uid: $control})-[g:GUARDS]->(n) WHERE g.validTo IS NULL }){0,50}(t)
RETURN [m IN nodes(p) | m.name] AS bypass, p
