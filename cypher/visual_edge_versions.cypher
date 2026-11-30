// The 3D visual: every version of each crossing on a plan's paths, for the as-of slider.
UNWIND $edges AS e
MATCH (a {uid: e.from})-[r]->(b {uid: e.to})
WHERE type(r) = e.type
RETURN e.id AS id, r.status AS status, r.method AS method, r.assertedBy AS assertedBy,
       r.certifiedBy AS certifiedBy, toString(r.validFrom) AS validFrom,
       toString(r.validTo) AS validTo
ORDER BY id, validFrom
