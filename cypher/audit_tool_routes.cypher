// How an agent (or an agent it may delegate to) reaches concepts through its
// workflows' tools: by reading a concept, or producing a metric derived from one.
MATCH head = (ag:Agent {uid: $agent})-[:MAY_DELEGATE_TO]->{0,3}(actor:Agent)
             -[:EXECUTES]->(w:Workflow)-[:STARTS_AT]->(s0:Step)
WHERE all(r IN relationships(head) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
MATCH walk = SHORTEST 1 (s0)-[:NEXT]->{0,50}(s:Step)
MATCH use = (s)-[:USES]->(t:Tool)
CALL (t) {
  MATCH reach = (t)-[:READS]->(c:Concept)
  RETURN c, reach, 'reads' AS how
  UNION
  MATCH reach = (t)-[:PRODUCES]->(:Metric)-[:DERIVED_FROM]->{1,5}(c:Concept)
  RETURN c, reach, 'produces' AS how
}
WITH ag, actor, c, how, head, walk, use, reach
WHERE all(r IN relationships(reach) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN actor.agentId AS actor, c.uid AS concept, 'tool:' + how AS route,
       head, walk, use, reach
