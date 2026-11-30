// The 3D visual: asset -> data class <- policy, through an alias where classification sits.
MATCH (a:Asset) WHERE a.uid IN $assets
MATCH p = (a)-[:SAME_AS*0..1]-(:Asset)-[:CLASSIFIED_AS]->(:DataClass)<-[:GOVERNS]-(:PolicyRef)
WHERE all(r IN relationships(p) WHERE r.validTo IS NULL)
RETURN a.uid AS asset, p
