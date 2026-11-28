// Knowledge items valid at $at, with what they are about and the scope they cover.
// Demotion sets validTo, so inside its window an item was certified: "certified at $at"
// is decided by the window, not by today's status.
MATCH (ki:KnowledgeItem)-[:PROMOTED_FROM]->(k:Candidate)
WHERE ($status IS NULL OR (
        ki.validFrom <= $at AND (ki.validTo IS NULL OR ki.validTo > $at)
        AND ($status = 'certified' OR ki.status = $status)))
MATCH (ki)-[st:SCOPED_TO]->(sc:Scope)-[cv:COVERS]->(target)
  WHERE st.validTo IS NULL AND cv.validTo IS NULL
OPTIONAL MATCH (k)-[a:ABOUT]->(c:Concept) WHERE a.validTo IS NULL
OPTIONAL MATCH (r:Ratification)-[:RATIFIES]->(k)
RETURN ki.uid AS uid, ki.kind AS kind, ki.statement AS statement, ki.procedure AS procedure,
       ki.workflow AS workflow, ki.agent AS agent, ki.status AS status,
       ki.validFrom AS validFrom, ki.ratifiedBy AS ratifiedBy, sc.covers AS scope,
       target.uid AS covers, k.uid AS candidate, collect(DISTINCT c.uid) AS about,
       collect(DISTINCT r.uid) AS ratifications, k.evidence AS evidence
ORDER BY uid
