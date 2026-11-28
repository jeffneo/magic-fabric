# METADATA
# title: Data-class policies
# description: >-
#   Contextual rules over data classes. Each rule's annotation names the classes it
#   governs (custom.governs); the graph's OPA connector mirrors that as
#   (:PolicyRef)-[:GOVERNS]->(:DataClass). The graph supplies context; OPA decides.
#   Input, assembled by the AuthZEN adapter from the graph, one principal at a time:
#     subject  {kind: user|agent, id, persona, business_lines: [...], tenant, external}
#     resource {data_classes: [...], tenant}
#     context  {aggregated, anonymized}
#   The side of the wall comes from OPA's own data (data.seam.org.business_lines).
package seam.dataclass

# The sides of the wall the subject's business lines sit on.
wall_sides contains data.seam.org.business_lines[bl].wall_side if {
	some bl in input.subject.business_lines
}

# METADATA
# title: No MNPI across the regulatory wall
# description: >-
#   dc_mnpi reaches only principals scoped wholly to the private side, and compliance.
#   Anyone scoped to the public side, even partly, is refused.
# custom:
#   governs: [dc_mnpi]
deny_mnpi_cross_wall if {
	"dc_mnpi" in input.resource.data_classes
	input.subject.persona != "compliance"
	wall_sides != {"private"}
}

# METADATA
# title: Client personal data on a need-to-know basis
# description: dc_client_pii reaches operations and compliance only.
# custom:
#   governs: [dc_client_pii]
deny_pii_without_need if {
	"dc_client_pii" in input.resource.data_classes
	not input.subject.persona in {"operations", "compliance"}
}

# METADATA
# title: External holdings only aggregated and anonymized
# description: >-
#   An external tenant sees dc_holdings only aggregated and anonymized, and only its
#   own (the tenant's contract terms come from the graph as context).
# custom:
#   governs: [dc_holdings]
deny_external_holdings_detail if {
	"dc_holdings" in input.resource.data_classes
	input.subject.external
	not external_holdings_ok
}

external_holdings_ok if {
	input.context.aggregated
	input.context.anonymized
	input.subject.tenant == input.resource.tenant
}

# METADATA
# title: Performance shared only under contract
# description: An external tenant sees dc_performance only for its own portfolios.
# custom:
#   governs: [dc_performance]
deny_external_performance_of_others if {
	"dc_performance" in input.resource.data_classes
	input.subject.external
	input.subject.tenant != input.resource.tenant
}

# METADATA
# title: Data-class decision
# description: Permit unless a data-class rule denies.
# custom:
#   governs: [dc_mnpi, dc_client_pii, dc_holdings, dc_performance, dc_reference]
default allow := false

allow if {
	not deny_mnpi_cross_wall
	not deny_pii_without_need
	not deny_external_holdings_detail
	not deny_external_performance_of_others
}
