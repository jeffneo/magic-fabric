// A persisted plan with its request, what it selected and what it applied.
MATCH (p:ContextPlan {uid: $planId})-[:FOR]->(r:Request)
OPTIONAL MATCH (p)-[s:SELECTED]->(a:Asset)
WITH p, r, collect(CASE WHEN a IS NULL THEN NULL ELSE
       {concept: s.concept, asset: a.qualifiedName, bindingCid: s.bindingCid, rank: s.rank}
     END) AS selected
OPTIONAL MATCH (p)-[x:APPLIED]->(pr:PolicyRef)
WITH p, r, selected, collect(CASE WHEN pr IS NULL THEN NULL ELSE
       {policy: pr.uid, decision: x.decision, engine: x.engine, principal: x.principal,
        concept: x.concept} END) AS applied
OPTIONAL MATCH (p)-[:INCLUDED]->(ki:KnowledgeItem)
RETURN p.body AS body, p.createdAt AS createdAt, r.intent AS intent, selected, applied,
       collect(ki.uid) AS knowledge
