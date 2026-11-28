"""The analytics tools: what each reads, produces and requires.

Declared in the MCP tool registry as `_meta` (see ``META_*``), so the graph's MCP
connector can mirror them as (:Tool)-[:READS]->(:Concept), -[:PRODUCES]->(:Metric) and
-[:REQUIRES]->(:Scope) without reading this code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

META_READS = "io.seam-graph/reads"
META_PRODUCES = "io.seam-graph/produces"
META_REQUIRES = "io.seam-graph/requires"


def concept(path: str) -> str:
    return f"ossie:{path}"


def metric(path: str) -> str:
    return f"ossie:{path}"


def domain_scope(domain: str) -> str:
    return f"openfga:scope/domain:{domain}"


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    reads: tuple[str, ...]  # concept uids; the first is the one the tool queries
    produces: tuple[str, ...] = ()
    requires: tuple[str, ...] = field(default=())

    def meta(self) -> dict:
        return {META_READS: list(self.reads), META_PRODUCES: list(self.produces),
                META_REQUIRES: list(self.requires)}  # fmt: skip


PM = "portfolio_management"
OPS = "trading_operations"
CMP = "compliance"

TOOLS: tuple[ToolDef, ...] = (
    ToolDef("get_portfolio_overview", "Portfolios with latest NAV, YTD return and risk.",
            (concept(f"{PM}/portfolio"),), (metric(f"{PM}/assets_under_management"),),
            (domain_scope(PM),)),
    ToolDef("get_positions", "Current holdings of the portfolios in the plan's scope.",
            (concept(f"{PM}/position"), concept(f"{PM}/instrument")),
            (metric(f"{PM}/position.market_value"), metric(f"{PM}/position.position_count"),
             metric(f"{PM}/invested_value")), (domain_scope(PM),)),
    ToolDef("get_exposure", "Portfolio weights by asset class, country and currency.",
            (concept(f"{PM}/exposure"),), (), (domain_scope(PM),)),
    ToolDef("get_performance", "Portfolio and benchmark returns over standard periods.",
            (concept(f"{PM}/portfolio_performance"),),
            (metric(f"{PM}/portfolio_performance.average_active_return"),), (domain_scope(PM),)),
    ToolDef("get_risk", "Volatility, value at risk and drawdown.",
            (concept(f"{PM}/portfolio_risk"),), (metric(f"{PM}/portfolio_risk.value_at_risk"),),
            (domain_scope(PM),)),
    ToolDef("check_restricted_list", "Securities the public side may not trade.",
            (concept(f"{PM}/restricted_security"),), (), (domain_scope(PM),)),
    ToolDef("get_settlements", "Live settlements with each custodian's monthly fail rate.",
            (concept(f"{OPS}/settlement"), concept(f"{OPS}/custodian")),
            (metric(f"{OPS}/settlement.failed_settlements"),
             metric(f"{OPS}/settlement_fail_ratio")), (domain_scope(OPS),)),
    ToolDef("get_trades", "Trades, current and archived.", (concept(f"{OPS}/trade"),),
            (metric(f"{OPS}/trade.trade_count"),), (domain_scope(OPS),)),
)  # fmt: skip
