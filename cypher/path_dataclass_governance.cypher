// Asset -> its data class -> the policies that govern that class, as of $at.
MATCH p = (a:Asset)-[c:CLASSIFIED_AS]->(dc:DataClass)<-[g:GOVERNS]-(pr:PolicyRef)
WHERE a.qualifiedName = $asset
  AND all(r IN relationships(p) WHERE r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at))
RETURN a.qualifiedName AS asset, a.platform AS platform, dc.name AS dataClass,
       pr.package + '.' + pr.rule AS policy, p
ORDER BY platform, policy
