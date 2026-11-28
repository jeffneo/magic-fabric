"""The demo's run-time choices: one per hop, each naming which standard carries it.

The canonical request never changes. Only the principal may change the scope and plan;
every other choice swaps the standard or implementation behind one hop.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace

AGENT = "a_portfolio_analyst"
WORKFLOW = "portfolio-review"
INTENT = "Show the holdings and market value of my portfolios, and any failed settlements"
SECOND_AGENT = "a_settlement_ops"
SECOND_SKILL = "settlement_monitoring"

# "Delegated to a chosen persona": one user per persona from the scenario.
PERSONAS = {"portfolio_manager": "u_pm_jordan", "analyst": "u_an_sam",
            "operations": "u_ops_casey", "compliance": "u_cmp_dana"}  # fmt: skip

CHOICES: dict[str, tuple[str, ...]] = {
    "principal": ("autonomous", *PERSONAS),
    "route": ("mcp", "http"),
    "a2a": ("none", "delegate", "human"),
    "gateway": ("none", "agentgateway", "agent-router"),
    "engines": ("both", "openfga", "opa"),
    "token": ("rfc8693", "obo"),
}
SWITCHES = ("telemetry", "lineage", "skills", "exchange")

HELP = {
    "principal": "autonomous agent, or the agent delegated to a persona's user",
    "route": "agent -> planner: an MCP tool call, or direct HTTP (POST /plan)",
    "a2a": "agent -> agent: none, A2A delegation to a second agent, or A2A hand-off "
           "to the human review queue",
    "gateway": "none, agentgateway, or Agent Router in front of the planner's MCP server",
    "engines": "which engine decides behind AuthZEN (both: both must permit)",
    "token": "delegation token: RFC 8693 token exchange, or the IETF agent "
             "on-behalf-of draft (experimental)",
    "telemetry": "OpenTelemetry GenAI spans, ingested as an Episode",
    "lineage": "OpenLineage events for the agent's reads, sent to DataHub",
    "skills": "the agent follows a ratified procedure loaded as an Agent Skill",
    "exchange": "export the model to Ossie YAML, re-import it, show the diff",
}  # fmt: skip


@dataclass(frozen=True)
class Options:
    principal: str = "autonomous"
    route: str = "mcp"
    a2a: str = "none"
    gateway: str = "none"
    engines: str = "both"
    token: str = "rfc8693"
    telemetry: bool = True
    lineage: bool = False
    skills: bool = False
    exchange: bool = False

    def __post_init__(self):
        for name, allowed in CHOICES.items():
            value = getattr(self, name)
            if name == "principal" and value.startswith("u_"):
                continue  # a user id directly
            if value not in allowed:
                raise ValueError(f"{name} must be one of {allowed}, not {value!r}")

    @property
    def user(self) -> str | None:
        if self.principal == "autonomous":
            return None
        return PERSONAS.get(self.principal, self.principal)

    @property
    def engine_list(self) -> list[str]:
        return ["openfga", "opa"] if self.engines == "both" else [self.engines]

    @property
    def delegated(self) -> bool:
        return self.user is not None

    def label(self) -> str:
        on = [s for s in SWITCHES if getattr(self, s)]
        return (f"{self.principal} {self.route} gw={self.gateway} engines={self.engines} "
                f"token={self.token if self.delegated else '-'} a2a={self.a2a}"
                + (f" +{'+'.join(on)}" if on else ""))  # fmt: skip

    def as_dict(self) -> dict:
        return asdict(self)

    def with_(self, **changes) -> Options:
        return replace(self, **changes)


def field_names() -> list[str]:
    return [f.name for f in fields(Options)]
