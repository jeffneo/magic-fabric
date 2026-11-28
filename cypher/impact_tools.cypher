// Tools that read any of $concepts or produce any of $metrics, at $at.
MATCH p = (t:Tool)-[r:READS|PRODUCES]->(x)
WHERE (x.uid IN $concepts OR x.uid IN $metrics)
  AND r.validFrom <= $at AND (r.validTo IS NULL OR r.validTo > $at)
RETURN t.uid AS tool, t.name AS name, type(r) AS via, x.uid AS target, p
