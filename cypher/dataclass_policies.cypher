// The policies that govern each of the given data classes at $at.
MATCH (dc:DataClass)<-[g:GOVERNS]-(pr:PolicyRef)
WHERE dc.name IN $classes AND g.status = 'certified'
  AND g.validFrom <= $at AND (g.validTo IS NULL OR g.validTo > $at)
RETURN dc.name AS dataClass, pr.uid AS policy
ORDER BY dataClass, policy
