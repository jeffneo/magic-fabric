# Placeholder attribute-based policy. Real rules (data class, jurisdiction,
# persona) land in milestone 4. Default is deny. Rule annotations (# METADATA) are
# what the graph's OPA connector mirrors as PolicyRef nodes.
package seam.authz

# METADATA
# title: Platform access decision (placeholder)
# description: Persona and jurisdiction rules arrive with milestone 4. Default deny.
default allow := false
