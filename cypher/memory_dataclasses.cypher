// How each data class may travel as knowledge (attributes OPA owns, mirrored).
MATCH (dc:DataClass) WHERE dc.name IN $classes
RETURN dc.name AS dataClass, coalesce(dc.tenantData, true) AS tenantData,
       coalesce(dc.neverShare, false) AS neverShare
