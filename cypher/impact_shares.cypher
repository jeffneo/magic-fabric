// Shares exposing any of $assets or $metrics, the tenant they go to, and its terms.
MATCH p = (sh:Share)-[e:EXPOSES]->(x)
WHERE (x.uid IN $assets OR x.uid IN $metrics) AND e.validTo IS NULL
MATCH (sh)-[t:TO]->(tenant:Principal) WHERE t.validTo IS NULL
RETURN sh.name AS share, x.uid AS exposes, tenant.name AS tenant,
       p, [sh.uid, 'TO', tenant.uid] AS to
