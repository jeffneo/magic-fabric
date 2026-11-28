// What changed in [$from, $to): crossings opened and ended. An opened version that
// supersedes an earlier one is either a person's decision (decided when it opened:
// certified / deprecated) or a change at the source ('changed').
MATCH (a)-[r]->(b)
WHERE r.cid IS NOT NULL
  AND ((r.validFrom >= $from AND r.validFrom < $to)
       OR (r.validTo IS NOT NULL AND r.validTo >= $from AND r.validTo < $to))
OPTIONAL MATCH (a)-[prev]->(b) WHERE prev.cid = r.supersedes
WITH a, r, b, prev,
     [e IN [
        CASE WHEN r.validFrom >= $from AND r.validFrom < $to THEN
          {at: r.validFrom,
           event: CASE
             WHEN prev IS NULL THEN 'opened'
             WHEN r.decidedAt IS NOT NULL AND r.decidedAt = r.validFrom THEN r.status
             ELSE 'changed' END}
        END,
        CASE WHEN r.validTo IS NOT NULL AND r.validTo >= $from AND r.validTo < $to
                  AND NOT EXISTS { MATCH (a)-[nx]->(b) WHERE nx.supersedes = r.cid } THEN
          {at: r.validTo, event: 'ended'}
        END
     ] WHERE e IS NOT NULL] AS events
UNWIND events AS e
RETURN e.at AS at, e.event AS event, type(r) AS type, a.uid AS fromUid, b.uid AS toUid,
       r.cid AS cid, r.status AS status,
       CASE e.event WHEN 'certified' THEN r.certifiedBy WHEN 'deprecated' THEN r.deprecatedBy
                    ELSE r.assertedBy END AS by,
       r.statusReason AS reason
ORDER BY at, type, fromUid
