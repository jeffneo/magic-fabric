// How an agent (or one it may delegate to) reaches concepts by planning: its
// principal works in a process whose scope covers the concept's domain.
MATCH head = (ag:Agent {uid: $agent})-[:MAY_DELEGATE_TO]->{0,3}(actor:Agent)
             -[:ACTS_AS]->(:Principal)-[:MEMBER_OF]->(:Process)-[:GRANTED]->(:Scope)
             -[:COVERS]->(:Domain)<-[:IN_DOMAIN]-(c:Concept)
WHERE all(r IN relationships(head) WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN DISTINCT actor.agentId AS actor, c.uid AS concept, 'planning' AS route, head
