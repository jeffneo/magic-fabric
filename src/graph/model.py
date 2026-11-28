"""The graph's vocabulary: every node label and relationship type it may hold.

One registry drives the schema (constraints and indexes) and validates everything
a connector writes. Labels and types cannot be query parameters, so this whitelist
is what makes it safe to interpolate them into Cypher.
"""

from __future__ import annotations

# Mirror nodes: identities mirrored from a home system. Every one carries uid,
# homeSystem, externalId, version and syncedAt.
MIRROR_LABELS: dict[str, tuple[str, ...]] = {
    "semantic": ("Domain", "Concept", "Metric", "Dimension"),
    "catalog": ("Asset", "Dataset", "Field", "ApiEndpoint", "Event", "VirtualView",
                "DataProduct", "Owner"),
    "physical": ("Source", "Jurisdiction"),
    "policy": ("Principal", "Host", "Tenant", "Process", "User", "Persona", "Scope",
               "DataClass", "PolicyRef", "BusinessLine", "Mandate"),
    "agent_platform": ("Agent", "Tool", "Action", "Workflow", "Step", "Control"),
    "memory": ("Episode", "Skill"),
    "distribution": ("Share",),
}  # fmt: skip

# Graph-native records: created by the graph itself (plans, the knowledge gate).
RECORD_LABELS: tuple[str, ...] = (
    "Candidate", "KnowledgeItem", "Ratification", "Request", "ContextPlan",
)  # fmt: skip

# Subtype labels ride on a primary label and are never used to MERGE.
SUBTYPE_OF: dict[str, str] = {
    "Dataset": "Asset", "Field": "Asset", "ApiEndpoint": "Asset", "Event": "Asset",
    "VirtualView": "Asset", "DataProduct": "Asset",
    "Host": "Principal", "Tenant": "Principal", "Process": "Principal", "User": "Principal",
}  # fmt: skip

ALL_MIRROR_LABELS: tuple[str, ...] = tuple(x for group in MIRROR_LABELS.values() for x in group)
ALL_LABELS: tuple[str, ...] = ALL_MIRROR_LABELS + RECORD_LABELS

# Crossings: governed relationships. Each carries status, method, assertedBy,
# certifiedBy, validFrom and validTo.
CROSSING_TYPES: tuple[str, ...] = (
    # CLAUDE.md
    "BOUND_TO", "SERVED_BY", "LOCATED_IN", "VIRTUALIZED_BY", "CLASSIFIED_AS", "GOVERNS",
    "IN_DOMAIN", "DERIVED_FROM", "ACTS_AS", "HAS_CEILING", "GRANTED", "COVERS", "MEMBER_OF",
    "READS", "PRODUCES", "REQUIRES", "STARTS_AT", "NEXT", "USES", "GUARDS", "ABOUT",
    "PROMOTED_FROM", "RATIFIES", "SCOPED_TO", "PUBLISHED_AS", "MAY_DELEGATE_TO",
    "EXPOSES", "TO", "CONTRACT_ALLOWS",
    # Added for the connectors in milestone 2
    "HAS_DIMENSION",     # (:Concept)->(:Dimension)
    "DEFINED_ON",        # (:Metric)->(:Concept), dataset-scoped metric
    "RELATES_TO",        # (:Concept)->(:Concept), a semantic-model join
    "HAS_FIELD",         # (:Asset)->(:Asset:Field)
    "FEEDS",             # (:Asset)->(:Asset), lineage other than virtualization
    "SAME_AS",           # (:Asset)->(:Asset), DataHub siblings
    "OWNED_BY",          # (:Asset)->(:Owner)
    "OF_TENANT",         # (:Mandate)->(:Tenant)
    "IN_BUSINESS_LINE",  # (:Mandate)->(:BusinessLine)
    # Added in milestone 4
    "HOLDS_PERSONA",     # (:Principal)->(:Persona)
    # Added in milestone 6
    "EXECUTES",          # (:Agent)->(:Workflow)
    # Added in milestone 7
    "FOLLOWED",          # (:Episode)->(:ContextPlan): the run executed that plan
    "USED",              # (:Episode)->(:Tool): tools the run called (observed)
)  # fmt: skip

# Runtime-record relationships: immutable facts about one plan, not crossings.
RECORD_REL_TYPES: tuple[str, ...] = ("BY", "FOR", "SELECTED", "APPLIED", "INCLUDED")

CROSSING_STATUSES = ("candidate", "certified", "deprecated")
CROSSING_METHODS = ("declared", "inferred", "observed")


def check_label(label: str) -> str:
    if label not in ALL_LABELS:
        raise ValueError(f"unknown label: {label!r}")
    return label


def check_crossing(rel_type: str) -> str:
    if rel_type not in CROSSING_TYPES:
        raise ValueError(f"unknown crossing type: {rel_type!r}")
    return rel_type
