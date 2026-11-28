// Each tenant's contract terms per data class, at $at.
MATCH (t:Tenant)-[ca:CONTRACT_ALLOWS]->(dc:DataClass)
WHERE t.name IN $tenants AND ca.validFrom <= $at AND (ca.validTo IS NULL OR ca.validTo > $at)
RETURN t.name AS tenant, dc.name AS dataClass, ca.aggregateOnly AS aggregateOnly,
       ca.anonymizedOnly AS anonymizedOnly, [t.uid, 'CONTRACT_ALLOWS', dc.uid] AS path
