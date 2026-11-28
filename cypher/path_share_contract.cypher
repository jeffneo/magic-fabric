// Shares to a tenant, what they expose, and the tenant's contract terms per class.
MATCH (sh:Share)-[t:TO]->(tenant:Principal:Tenant {name: $tenant})
MATCH p = (sh)-[e:EXPOSES]->(x)
OPTIONAL MATCH q = (x)-[:CLASSIFIED_AS]->(dc:DataClass)<-[ca:CONTRACT_ALLOWS]-(tenant)
WHERE ca.validTo IS NULL
RETURN sh.name AS share, coalesce(x.qualifiedName, x.name) AS exposes, labels(x) AS kind,
       dc.name AS dataClass, ca.aggregateOnly AS aggregateOnly,
       ca.anonymizedOnly AS anonymizedOnly, p, q
ORDER BY exposes
