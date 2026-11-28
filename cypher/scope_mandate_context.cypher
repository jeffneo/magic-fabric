// Each mandate's tenant and business line, and whether the tenant is on the host.
MATCH (m:Mandate)-[ot:OF_TENANT]->(t:Tenant)
MATCH (m)-[ib:IN_BUSINESS_LINE]->(bl:BusinessLine)
OPTIONAL MATCH (t)-[th:MEMBER_OF]->(h:Host)
  WHERE th.status = 'certified' AND th.validFrom <= $at AND (th.validTo IS NULL OR th.validTo > $at)
WITH m, t, bl, ot, ib, collect(h.name) AS hosts
WHERE all(r IN [ot, ib] WHERE r.status = 'certified'
          AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN m.name AS mandate, t.name AS tenant, bl.name AS businessLine, hosts
