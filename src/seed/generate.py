"""Deterministic generator for the synthetic investment-operations estate.

Pure function of the scenario: no I/O, same output for the same scenario + seed.
The output is split by where each table lives in the estate:

- ``ops``       : Postgres, current state (reference data, positions, recent trades)
                  plus the source's own entitlement table for row-level security
- ``warehouse`` : Iceberg namespace, one year of history plus precomputed analytics
- ``archive``   : Iceberg namespace, cold history (older trades and compliance
                  checks, full price history) behind a time boundary

Simplifications, on purpose: position quantities drift monthly instead of
reconciling to trades, and FX rates are static.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

# --- Containers ----------------------------------------------------------------


@dataclass
class Table:
    columns: tuple[str, ...]
    rows: list[tuple] = field(default_factory=list)

    def add(self, *values) -> None:
        if len(values) != len(self.columns):
            raise ValueError(f"expected {len(self.columns)} values, got {len(values)}")
        self.rows.append(values)

    def dicts(self) -> list[dict]:
        return [dict(zip(self.columns, r, strict=True)) for r in self.rows]


@dataclass
class Estate:
    # Insertion order is load order (foreign keys).
    ops: dict[str, Table]
    warehouse: dict[str, Table]
    archive: dict[str, Table]


# --- Synthetic vocabularies ------------------------------------------------------

_ISSUER_STEMS = [
    "Acrux", "Bellweather", "Calder", "Driftwood", "Elmstead", "Fenwick", "Galloway",
    "Hollis", "Ironvale", "Jarrow", "Kingsmere", "Larkspur", "Marlow", "Norbury",
    "Oakhurst", "Pemberton", "Quayside", "Rookwood", "Saltash", "Tamsin", "Upland",
    "Valemont", "Westerly", "Yarrow", "Zennor", "Ashdown", "Brackley", "Corrigan",
    "Dunmore", "Everly", "Foxley", "Greystoke", "Hartwell", "Islay", "Kestwick",
    "Lowther", "Mordaunt", "Nettlebed", "Ormsby", "Pryor", "Quenby", "Radley", "Sefton",
    "Thornbury", "Ulverston", "Varley", "Wexcombe", "Yelverton", "Alderney", "Blakeney",
    "Coniston", "Dalwhinnie", "Eskdale", "Frampton", "Grisedale", "Hambleton",
]  # fmt: skip
_ISSUER_SUFFIXES = {
    "Technology": "Systems",
    "Industrials": "Industries",
    "Energy": "Energy",
    "Health Care": "Biosciences",
    "Consumer": "Brands",
    "Financials": "Capital",
    "Materials": "Materials",
    "Utilities": "Power",
    "Logistics": "Logistics",
}
_PRIVATE_BORROWERS = [
    "Bramblewood Healthcare",
    "Cinderford Packaging",
    "Dovecote Software",
    "Elderbrook Foods",
    "Farrowdale Logistics",
    "Glenbarrow Dental Group",
    "Hazelmere Education",
    "Inchcape Field Services",
    "Juniper Hollow Vets",
    "Kilnworth Chemicals",
    "Lindenfold Aerospace Parts",
    "Mossgiel Waste Services",
    "Netherby Data Centres",
    "Orchardleigh Care Homes",
]
_COUNTRY_BY_CCY = {"USD": ["US"], "EUR": ["DE", "FR", "NL", "LU"], "GBP": ["GB"], "JPY": ["JP"]}
_SOVEREIGN = {"US": "US Treasury", "DE": "Bundesrepublik", "FR": "Republique", "NL": "Netherlands",
              "LU": "Luxembourg", "GB": "UK Gilt", "JP": "Japan Govt"}  # fmt: skip
_BROKERS = ["Lockridge Securities", "Penhallow & Co", "Strand Street Markets",
            "Tidewater Brokerage", "Vantage Row Capital Markets", "Whitlock Prime"]  # fmt: skip
_FAIL_REASONS = ["insufficient securities", "SSI mismatch", "counterparty cash shortfall",
                 "late affirmation"]  # fmt: skip
_SETTLE_LAG = {"equity": 1, "govt_bond": 1, "corp_bond": 2, "loan": 7}  # business days
_PRICE_START = {"equity": (20.0, 300.0), "govt_bond": (92.0, 104.0),
                "corp_bond": (90.0, 106.0), "loan": (96.0, 100.5)}  # fmt: skip
_IDIO_VOL = {"equity": 0.013, "govt_bond": 0.0008, "corp_bond": 0.0018, "loan": 0.0010}
_PUBLIC_RULES = ["MANDATE_ELIGIBILITY", "CONCENTRATION_LIMIT", "RESTRICTED_LIST"]
_PRIVATE_RULES = ["MANDATE_ELIGIBILITY", "CONCENTRATION_LIMIT", "INFORMATION_BARRIER"]


# --- Calendar helpers ------------------------------------------------------------


def business_days(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def add_business_days(d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def month_ends(days: list[date]) -> list[date]:
    """Last business day of each complete month in ``days`` (sorted input)."""
    out = [d for i, d in enumerate(days) if i + 1 < len(days) and days[i + 1].month != d.month]
    if days and _is_month_end(days[-1]):
        out.append(days[-1])
    return out


def _is_month_end(d: date) -> bool:
    return add_business_days(d, 1).month != d.month


def _month_key(d: date) -> tuple[int, int]:
    return (d.year, d.month)


# --- Generator -------------------------------------------------------------------


class _Gen:
    def __init__(self, sc: dict):
        self.sc = sc
        self.rng = random.Random(sc["seed"])
        self.as_of: date = sc["as_of"]
        w = sc["windows"]
        self.ops_start = self.as_of - timedelta(days=w["ops_trade_days"])
        self.wh_start = self.as_of - timedelta(days=w["warehouse_history_days"])
        self.days = business_days(w["archive_start"], self.as_of)
        self.day_index = {d: i for i, d in enumerate(self.days)}
        self.fx = sc["fx_to_usd"]

        self.bl = {b["id"]: b for b in sc["business_lines"]}
        self.mandates = {m["id"]: m for m in sc["mandates"]}
        self.portfolios = {p["id"]: p for p in sc["portfolios"]}
        self.custodians = {c["id"]: c for c in sc["custodians"]}

    # Helpers
    def side_of(self, portfolio_id: str) -> str:
        m = self.mandates[self.portfolios[portfolio_id]["mandate"]]
        return self.bl[m["business_line"]]["wall_side"]

    def base_ccy(self, portfolio_id: str) -> str:
        return self.mandates[self.portfolios[portfolio_id]["mandate"]]["base_currency"]

    def to_base(self, amount: float, ccy: str, base: str) -> float:
        return amount * self.fx[ccy] / self.fx[base]

    # Instruments ---------------------------------------------------------------
    def instruments(self) -> None:
        rng, uni = self.rng, self.sc["instrument_universe"]
        stems = rng.sample(_ISSUER_STEMS, len(_ISSUER_STEMS))
        sectors = list(_ISSUER_SUFFIXES)
        self.instr: list[dict] = []
        used_tickers: set[str] = set()

        def ticker_for(stem: str) -> str:
            base = stem[:4].upper()
            t, n = base, 1
            while t in used_tickers:
                t, n = f"{base[:3]}{n}", n + 1
            used_tickers.add(t)
            return t

        equity_issuers = []
        for ccy, count in uni["equity"].items():
            for _ in range(count):
                stem, sector = stems.pop(), rng.choice(sectors)
                issuer = f"{stem} {_ISSUER_SUFFIXES[sector]}"
                country = rng.choice(_COUNTRY_BY_CCY[ccy])
                equity_issuers.append((issuer, sector, country, ccy))
                self._add_instr("equity", ticker_for(stem), f"{issuer} Ord", issuer, country, ccy,
                                sector, None, None)  # fmt: skip

        for ccy, count in uni["govt_bond"].items():
            for _ in range(count):
                country = rng.choice(_COUNTRY_BY_CCY[ccy])
                coupon = round(rng.uniform(1.0, 4.75), 3)
                mat = date(self.as_of.year + rng.randint(1, 25), rng.randint(1, 12), 15)
                issuer = _SOVEREIGN[country]
                self._add_instr("govt_bond", None, f"{issuer} {coupon:.3f}% {mat.year}", issuer,
                                country, ccy, "Sovereign", mat, coupon)  # fmt: skip

        for ccy, count in uni["corp_bond"].items():
            for _ in range(count):
                same_ccy = [e for e in equity_issuers if e[3] == ccy]
                if same_ccy and rng.random() < 0.6:
                    issuer, sector, country, _ = rng.choice(same_ccy)
                else:
                    stem, sector = stems.pop(), rng.choice(sectors)
                    issuer = f"{stem} {_ISSUER_SUFFIXES[sector]}"
                    country = rng.choice(_COUNTRY_BY_CCY[ccy])
                coupon = round(rng.uniform(2.0, 7.5), 3)
                mat = date(self.as_of.year + rng.randint(2, 12), rng.randint(1, 12), 1)
                self._add_instr("corp_bond", None, f"{issuer} {coupon:.3f}% {mat.year}", issuer,
                                country, ccy, sector, mat, coupon)  # fmt: skip

        # Loans: the first N borrowers are public-equity issuers (wall crossings).
        n_cross = self.sc["wall_crossing_borrowers"]
        crossing = rng.sample(equity_issuers, n_cross)
        self.wall_crossing_issuers = [c[0] for c in crossing]
        private = rng.sample(_PRIVATE_BORROWERS, len(_PRIVATE_BORROWERS))
        loan_ccys = [ccy for ccy, n in uni["loan"].items() for _ in range(n)]
        for i, ccy in enumerate(loan_ccys):
            if i < n_cross:
                borrower, sector, country, _ = crossing[i]
                if country not in _COUNTRY_BY_CCY[ccy]:
                    country = rng.choice(_COUNTRY_BY_CCY[ccy])
            else:
                borrower, sector = private.pop(), rng.choice(sectors)
                country = rng.choice(_COUNTRY_BY_CCY[ccy])
            margin = round(rng.uniform(3.25, 6.5), 3)
            mat = date(self.as_of.year + rng.randint(3, 7), rng.randint(1, 12), 28)
            self._add_instr("loan", None, f"{borrower} Term Loan B {mat.year}", borrower,
                            country, ccy, sector, mat, margin)  # fmt: skip

        self.instr_by_id = {i["instrument_id"]: i for i in self.instr}
        # Every public security of a wall-crossing issuer is restricted for the public side.
        self.restricted = [
            i for i in self.instr
            if i["asset_class"] in ("equity", "corp_bond")
            and i["issuer"] in self.wall_crossing_issuers
        ]  # fmt: skip

    def _add_instr(self, ac, ticker, name, issuer, country, ccy, sector, mat, coupon):
        prefix = {"equity": "EQ", "govt_bond": "GB", "corp_bond": "CB", "loan": "LN"}[ac]
        n = sum(1 for i in self.instr if i["asset_class"] == ac) + 1
        self.instr.append({
            "instrument_id": f"{prefix}{n:04d}", "ticker": ticker, "name": name,
            "asset_class": ac, "issuer": issuer, "country": country, "currency": ccy,
            "sector": sector, "maturity_date": mat, "coupon": coupon,
        })  # fmt: skip

    # Prices --------------------------------------------------------------------
    def prices(self) -> None:
        """Random walks driven by shared factors plus idiosyncratic noise.

        Equities load on a market factor (beta 0.7-1.3); bonds and loans load on a
        rates/credit factor and mean-revert toward their starting price.
        """
        market = [self.rng.gauss(0.0003, 0.009) for _ in self.days]
        rates = [self.rng.gauss(0.0, 0.0025) for _ in self.days]
        self.px: dict[str, list[float]] = {}
        for ins in self.instr:
            ac = ins["asset_class"]
            p = self.rng.uniform(*_PRICE_START[ac])
            beta = self.rng.uniform(0.7, 1.3)
            idio, anchor, series = _IDIO_VOL[ac], p, []
            for k in range(len(self.days)):
                if ac == "equity":
                    shock = beta * market[k] + self.rng.gauss(0, idio)
                else:
                    loading = {"govt_bond": 1.0, "corp_bond": 0.8, "loan": 0.2}[ac]
                    shock = loading * beta * rates[k] + self.rng.gauss(0, idio)
                    shock += 0.02 * (anchor - p) / anchor
                p = max(1.0, p * (1 + shock))
                series.append(round(p, 4))
            self.px[ins["instrument_id"]] = series

    def price(self, instrument_id: str, d: date) -> float:
        return self.px[instrument_id][self.day_index[d]]

    # Holdings ------------------------------------------------------------------
    def holdings(self) -> None:
        restricted_ids = {i["instrument_id"] for i in self.restricted}
        first_wh_day = next(d for d in self.days if d >= self.wh_start)
        months = sorted({_month_key(d) for d in self.days})
        self.hold: dict[str, list[str]] = {}
        self.qty: dict[tuple[str, str, tuple[int, int]], float] = {}
        for pid, p in self.portfolios.items():
            strat = self.sc["strategies"][self.mandates[p["mandate"]]["strategy"]]
            pool = [
                i for i in self.instr
                if i["asset_class"] in strat["asset_classes"]
                and i["currency"] in strat.get("currencies", self.fx)
                and not (self.side_of(pid) == "public" and i["instrument_id"] in restricted_ids)
            ]  # fmt: skip
            chosen = self.rng.sample(pool, min(strat["holdings"], len(pool)))
            weights = [self.rng.uniform(0.5, 1.5) for _ in chosen]
            total_w, base = sum(weights), self.base_ccy(pid)
            self.hold[pid] = [c["instrument_id"] for c in chosen]
            for ins, w in zip(chosen, weights, strict=True):
                iid = ins["instrument_id"]
                px_base = self.to_base(self.price(iid, first_wh_day), ins["currency"], base)
                base_qty = p["nav"] * w / total_w / px_base
                for m in months:
                    drift = 1 + self.rng.gauss(0, 0.03)
                    self.qty[(pid, iid, m)] = round(
                        base_qty * drift, 0 if ins["asset_class"] == "equity" else 2
                    )  # noqa: E501

    def position_value(self, pid: str, iid: str, d: date) -> tuple[float, float, float]:
        ins = self.instr_by_id[iid]
        q = self.qty[(pid, iid, _month_key(d))]
        px = self.price(iid, d)
        mv_local = q * px
        return q, px, self.to_base(mv_local, ins["currency"], self.base_ccy(pid))

    # Trades, settlements, compliance --------------------------------------------
    def trades(self) -> None:
        rng = self.rng
        self.trade_rows: list[dict] = []
        seq = 0
        for d in self.days:
            for pid in self.portfolios:
                is_loans = self.instr_by_id[self.hold[pid][0]]["asset_class"] == "loan"
                p_trade = 0.15 if is_loans else 0.9
                n = (rng.random() < p_trade) + (not is_loans and rng.random() < 0.4)
                for _ in range(n):
                    seq += 1
                    iid = rng.choice(self.hold[pid])
                    ins = self.instr_by_id[iid]
                    q_full = self.qty[(pid, iid, _month_key(d))]
                    qty = max(1.0, round(q_full * rng.uniform(0.01, 0.08), 0))
                    price = round(self.price(iid, d) * (1 + rng.gauss(0, 0.001)), 4)
                    settle = add_business_days(d, _SETTLE_LAG[ins["asset_class"]])
                    r = rng.random()
                    if settle > self.as_of:
                        status = "pending"
                    elif r < 0.03:
                        status = "failed"
                    elif r < 0.04:
                        status = "cancelled"
                    else:
                        status = "settled"
                    self.trade_rows.append({
                        "trade_id": f"TRD-{d:%Y%m%d}-{seq:06d}", "portfolio_id": pid,
                        "instrument_id": iid, "side": rng.choice(["buy", "sell"]),
                        "quantity": qty, "price": price, "currency": ins["currency"],
                        "trade_date": d, "settle_date": settle, "status": status,
                        "counterparty": rng.choice(_BROKERS),
                        "custodian_id": self.portfolios[pid]["custodian"],
                    })  # fmt: skip

        self.check_rows: list[dict] = []
        for t in self.trade_rows:
            rules = _PUBLIC_RULES if self.side_of(t["portfolio_id"]) == "public" else _PRIVATE_RULES
            checked = datetime.combine(t["trade_date"], time(9, 0), UTC) + timedelta(
                minutes=self.rng.randint(0, 480)
            )
            for k, rule in enumerate(rules, start=1):
                r = self.rng.random()
                result = "breach" if r < 0.005 else "warning" if r < 0.035 else "pass"
                note = None if result == "pass" else f"{rule.lower().replace('_', ' ')} {result}"
                self.check_rows.append({
                    "check_id": f"CHK-{t['trade_id'][4:]}-{k}", "trade_id": t["trade_id"],
                    "rule_code": rule, "result": result, "checked_at": checked, "notes": note,
                })  # fmt: skip

    # Assemble ------------------------------------------------------------------
    def build(self) -> Estate:
        self.instruments()
        self.prices()
        self.holdings()
        self.trades()
        return Estate(ops=self.ops_tables(), warehouse=self.warehouse_tables(),
                      archive=self.archive_tables())  # fmt: skip

    def ops_tables(self) -> dict[str, Table]:
        sc, rng = self.sc, self.rng
        t: dict[str, Table] = {}

        bl = t["reference.business_line"] = Table(("business_line_id", "name", "wall_side"))
        for b in sc["business_lines"]:
            bl.add(b["id"], b["name"], b["wall_side"])

        tn = t["reference.tenant"] = Table(("tenant_id", "name", "domicile"))
        for x in sc["tenants"]:
            tn.add(x["id"], x["name"], x["domicile"])

        md = t["reference.mandate"] = Table(("mandate_id", "tenant_id", "business_line_id", "name",
                                            "strategy", "base_currency", "benchmark"))  # fmt: skip
        for m in sc["mandates"]:
            md.add(m["id"], m["tenant"], m["business_line"], m["name"], m["strategy"],
                   m["base_currency"], m["benchmark"])  # fmt: skip

        st = t["reference.staff"] = Table(("staff_id", "full_name", "persona", "business_line_id"))
        for s in sc["staff"]:
            st.add(s["id"], s["name"], s["persona"], s["business_line"])

        cu = t["reference.custodian"] = Table(("custodian_id", "name", "country"))
        for c in sc["custodians"]:
            cu.add(c["id"], c["name"], c["country"])

        pf = t["reference.portfolio"] = Table(("portfolio_id", "mandate_id", "name", "manager_id",
                                              "custodian_id", "inception_date"))  # fmt: skip
        for p in sc["portfolios"]:
            pf.add(p["id"], p["mandate"], p["name"], p["manager"], p["custodian"], p["inception"])

        it = t["reference.instrument"] = Table(("instrument_id", "ticker", "name", "asset_class",
                                               "issuer", "country", "currency", "sector",
                                               "maturity_date", "coupon"))  # fmt: skip
        for i in self.instr:
            it.add(*(i[c] for c in it.columns))

        cc = t["reference.client_contact"] = Table(("contact_id", "tenant_id", "full_name", "role",
                                                   "email", "phone"))  # fmt: skip
        firsts = ["Avery", "Blake", "Cameron", "Devon", "Emerson", "Finley", "Harper", "Kai"]
        lasts = ["Ashford", "Bancroft", "Carrow", "Delacey", "Ellery", "Fairbairn", "Gresham"]
        n = 0
        for x in sc["tenants"]:
            for role in ("Chief Investment Officer", "Operations Contact"):
                n += 1
                f, last = rng.choice(firsts), rng.choice(lasts)
                slug = x["id"].removeprefix("t_")
                cc.add(f"CC{n:03d}", x["id"], f"{f} {last}", role,
                       f"{f.lower()}.{last.lower()}@{slug}.example.com",
                       f"+1-555-01{n:02d}")  # fmt: skip

        pos = t["trading.position"] = Table(("portfolio_id", "instrument_id", "quantity", "price",
                                            "market_value_local", "market_value_base",
                                            "as_of_date"))  # fmt: skip
        for pid, iids in self.hold.items():
            for iid in iids:
                q, px, mv_base = self.position_value(pid, iid, self.as_of)
                pos.add(pid, iid, q, px, round(q * px, 2), round(mv_base, 2), self.as_of)

        recent = [x for x in self.trade_rows if x["trade_date"] >= self.ops_start]
        tr = t["trading.trade"] = Table(("trade_id", "portfolio_id", "instrument_id", "side",
                                        "quantity", "price", "currency", "trade_date",
                                        "settle_date", "status", "counterparty"))  # fmt: skip
        for x in recent:
            tr.add(*(x[c] for c in tr.columns))

        ca = t["custody.custody_account"] = Table(("account_id", "portfolio_id", "custodian_id",
                                                  "account_number", "opened_date"))  # fmt: skip
        for k, p in enumerate(sc["portfolios"], start=1):
            ca.add(f"ACCT{k:03d}", p["id"], p["custodian"], f"{rng.randint(10**9, 10**10 - 1)}",
                   p["inception"])  # fmt: skip

        se = t["custody.settlement"] = Table(("settlement_id", "trade_id", "custodian_id", "status",
                                             "expected_date", "actual_date",
                                             "fail_reason"))  # fmt: skip
        for x in recent:
            if x["status"] == "cancelled":
                continue
            actual = x["settle_date"] if x["status"] == "settled" else None
            if actual and rng.random() < 0.08:
                actual = min(add_business_days(actual, rng.randint(1, 3)), self.as_of)
            reason = rng.choice(_FAIL_REASONS) if x["status"] == "failed" else None
            se.add(f"STL-{x['trade_id'][4:]}", x["trade_id"], x["custodian_id"], x["status"],
                   x["settle_date"], actual, reason)  # fmt: skip

        rl = t["compliance.restricted_list"] = Table(("instrument_id", "issuer", "reason",
                                                     "restricted_for", "added_date"))  # fmt: skip
        for i in self.restricted:
            rl.add(i["instrument_id"], i["issuer"], "Private-side lending relationship (MNPI)",
                   "bl_public", self.sc["windows"]["archive_start"])  # fmt: skip

        recent_ids = {x["trade_id"] for x in recent}
        ck = t["compliance.compliance_check"] = Table(("check_id", "trade_id", "rule_code",
                                                      "result", "checked_at", "notes"))  # fmt: skip
        for c in self.check_rows:
            if c["trade_id"] in recent_ids:
                ck.add(*(c[k] for k in ck.columns))

        dp = t["deals.deal_pipeline"] = Table(("deal_id", "business_line_id", "borrower",
                                              "linked_public_issuer", "facility_type", "amount",
                                              "currency", "stage", "expected_close",
                                              "mnpi"))  # fmt: skip
        borrowers = [(b, b) for b in self.wall_crossing_issuers] + [
            (b, None) for b in rng.sample(_PRIVATE_BORROWERS, 7)
        ]
        stages = ["origination", "due_diligence", "credit_committee", "documentation"]
        for k, (borrower, linked) in enumerate(borrowers, start=1):
            dp.add(f"DEAL-{k:03d}", "bl_private", borrower, linked,
                   rng.choice(["unitranche", "senior secured TLB", "revolver", "delayed draw TL"]),
                   round(rng.uniform(25, 400), 1) * 1_000_000, rng.choice(["USD", "EUR"]),
                   rng.choice(stages), self.as_of + timedelta(days=rng.randint(14, 150)),
                   linked is not None)  # fmt: skip

        t["security.principal_scope"] = self.principal_scope()
        return t

    def principal_scope(self) -> Table:
        """The source's own entitlements, used by row-level security in ops."""
        ps = Table(("principal_id", "principal_type", "business_line_id", "mandate_id"))
        all_bls = [b["id"] for b in self.sc["business_lines"]]
        for s in self.sc["staff"]:
            if s["persona"] == "compliance":
                for bl in all_bls:
                    ps.add(s["id"], "user", bl, None)
            elif s["persona"] == "portfolio_manager":
                managed = sorted({p["mandate"] for p in self.sc["portfolios"]
                                  if p["manager"] == s["id"]})  # fmt: skip
                for m in managed:
                    ps.add(s["id"], "user", self.mandates[m]["business_line"], m)
            else:
                ps.add(s["id"], "user", s["business_line"], None)
        for a in self.sc["agents"]:
            for bl in a["ceiling"]["business_lines"]:
                ps.add(a["id"], "agent", bl, None)
        # Trino's connector role: per-caller enforcement happens in Trino (OPA).
        for bl in all_bls:
            ps.add("trino_connector", "service", bl, None)
        return ps

    def warehouse_tables(self) -> dict[str, Table]:
        sc = self.sc
        t: dict[str, Table] = {}

        dpf = t["dim_portfolio"] = Table(("portfolio_id", "portfolio_name", "mandate_id",
                                                   "mandate_name", "tenant_id", "tenant_name",
                                                   "business_line_id", "strategy",
                                                   "base_currency"))  # fmt: skip
        tenants = {x["id"]: x for x in sc["tenants"]}
        for p in sc["portfolios"]:
            m = self.mandates[p["mandate"]]
            dpf.add(p["id"], p["name"], m["id"], m["name"], m["tenant"],
                    tenants[m["tenant"]]["name"], m["business_line"], m["strategy"],
                    m["base_currency"])  # fmt: skip

        di = t["dim_instrument"] = Table(("instrument_id", "ticker", "name",
                                                   "asset_class", "issuer", "country", "currency",
                                                   "sector"))  # fmt: skip
        for i in self.instr:
            di.add(*(i[c] for c in di.columns))

        dc = t["dim_custodian"] = Table(("custodian_id", "name", "country"))
        for c in sc["custodians"]:
            dc.add(c["id"], c["name"], c["country"])

        wh_days = [d for d in self.days if d >= self.wh_start]
        prev_day = {d: self.days[self.day_index[d] - 1] for d in wh_days}
        ends = month_ends(wh_days)
        if self.as_of not in ends:
            ends.append(self.as_of)

        nav_t = t["nav_daily"] = Table(("portfolio_id", "as_of_date", "nav",
                                               "daily_return"))  # fmt: skip
        snap = t["position_snapshot"] = Table(("portfolio_id", "instrument_id",
                                                      "as_of_date", "quantity", "price",
                                                      "market_value_base"))  # fmt: skip
        perf = t["portfolio_performance"] = Table(("portfolio_id", "as_of_date", "period",
                                                            "portfolio_return", "benchmark_return",
                                                            "active_return"))  # fmt: skip
        risk = t["portfolio_risk"] = Table(("portfolio_id", "as_of_date",
                                                     "volatility_ann", "var_95_1d",
                                                     "max_drawdown"))  # fmt: skip
        expo = t["exposure"] = Table(("portfolio_id", "as_of_date", "dimension",
                                               "bucket", "weight"))  # fmt: skip

        for pid in self.portfolios:
            base = self.base_ccy(pid)
            rets, navs, bench = {}, {}, {}
            for d in wh_days:
                pd_ = prev_day[d]
                now = prev = 0.0
                for iid in self.hold[pid]:
                    q, _, mv = self.position_value(pid, iid, d)
                    now += mv
                    ccy = self.instr_by_id[iid]["currency"]
                    prev += self.to_base(q * self.price(iid, pd_), ccy, base)
                rets[d] = now / prev - 1
                navs[d] = now
                bench[d] = rets[d] + self.rng.gauss(0, 0.0015)
                nav_t.add(pid, d, round(now, 2), round(rets[d], 8))

            for e in ends:
                for iid in self.hold[pid]:
                    q, px, mv = self.position_value(pid, iid, e)
                    snap.add(pid, iid, e, q, px, round(mv, 2))
                for period, start in _periods(e).items():
                    window = [d for d in wh_days if start < d <= e]
                    pr = _compound(rets[d] for d in window)
                    br = _compound(bench[d] for d in window)
                    perf.add(pid, e, period, round(pr, 6), round(br, 6), round(pr - br, 6))
                trailing = [d for d in wh_days if d <= e][-63:]
                vol = _stdev([rets[d] for d in trailing])
                year = [d for d in wh_days if d <= e][-252:]
                risk.add(pid, e, round(vol * math.sqrt(252), 6),
                         round(1.645 * vol * navs[e], 2),
                         round(_max_drawdown([rets[d] for d in year]), 6))  # fmt: skip

            buckets: dict[tuple[str, str], float] = defaultdict(float)
            total = 0.0
            for iid in self.hold[pid]:
                _, _, mv = self.position_value(pid, iid, self.as_of)
                ins = self.instr_by_id[iid]
                for dim in ("asset_class", "country", "currency"):
                    buckets[(dim, ins[dim])] += mv
                total += mv
            for (dim, bucket), mv in sorted(buckets.items()):
                expo.add(pid, self.as_of, dim, bucket, round(mv / total, 6))

        months = sorted({_month_key(d) for d in wh_days})
        fr = t["settlement_fail_rate"] = Table(("custodian_id", "month",
                                                         "settled_or_failed", "fails",
                                                         "fail_rate"))  # fmt: skip
        agg: dict[tuple[str, tuple[int, int]], list[int]] = defaultdict(lambda: [0, 0])
        for x in self.trade_rows:
            if x["status"] in ("settled", "failed") and _month_key(x["settle_date"]) in months:
                a = agg[(x["custodian_id"], _month_key(x["settle_date"]))]
                a[0] += 1
                a[1] += x["status"] == "failed"
        for (cid, (y, m)), (n, f) in sorted(agg.items()):
            fr.add(cid, date(y, m, 1), n, f, round(f / n, 6))

        cb = t["compliance_breach_summary"] = Table(("mandate_id", "month", "checks",
                                                              "warnings", "breaches"))  # fmt: skip
        trade_mandate = {x["trade_id"]: self.portfolios[x["portfolio_id"]]["mandate"]
                         for x in self.trade_rows}  # fmt: skip
        cagg: dict[tuple[str, tuple[int, int]], list[int]] = defaultdict(lambda: [0, 0, 0])
        for c in self.check_rows:
            mk = _month_key(c["checked_at"].date())
            if mk in months:
                a = cagg[(trade_mandate[c["trade_id"]], mk)]
                a[0] += 1
                a[1] += c["result"] == "warning"
                a[2] += c["result"] == "breach"
        for (mid, (y, m)), (n, w, b) in sorted(cagg.items()):
            cb.add(mid, date(y, m, 1), n, w, b)
        return t

    def archive_tables(self) -> dict[str, Table]:
        """Cold history before the ops window. Iceberg partitions these by year."""
        t: dict[str, Table] = {}
        ta = t["trades"] = Table(("trade_id", "portfolio_id", "instrument_id", "side", "quantity",
                                 "price", "currency", "trade_date", "settle_date", "status",
                                 "counterparty", "custodian_id"))  # fmt: skip
        archived = set()
        for x in self.trade_rows:
            if x["trade_date"] < self.ops_start:
                archived.add(x["trade_id"])
                ta.add(*(x[c] for c in ta.columns))

        ca = t["compliance_checks"] = Table(("check_id", "trade_id", "rule_code", "result",
                                            "checked_at", "notes"))  # fmt: skip
        for c in self.check_rows:
            if c["trade_id"] in archived:
                ca.add(*(c[k] for k in ca.columns))

        pr = t["prices_daily"] = Table(("instrument_id", "price_date", "close_price", "currency"))
        for ins in self.instr:
            iid = ins["instrument_id"]
            for d, px in zip(self.days, self.px[iid], strict=True):
                pr.add(iid, d, px, ins["currency"])
        return t


# --- Small numeric helpers --------------------------------------------------------


def _periods(e: date) -> dict[str, date]:
    def months_back(n: int) -> date:
        y, m = e.year, e.month - n
        while m <= 0:
            y, m = y - 1, m + 12
        return date(y, m, min(e.day, 28))

    return {"1M": months_back(1), "3M": months_back(3), "YTD": date(e.year - 1, 12, 31),
            "1Y": months_back(12)}  # fmt: skip


def _compound(rets) -> float:
    acc = 1.0
    for r in rets:
        acc *= 1 + r
    return acc - 1


def _stdev(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    mu = sum(xs) / len(xs)
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (len(xs) - 1))


def _max_drawdown(rets: list[float]) -> float:
    level = peak = 1.0
    worst = 0.0
    for r in rets:
        level *= 1 + r
        peak = max(peak, level)
        worst = min(worst, level / peak - 1)
    return worst


def generate(scenario: dict) -> Estate:
    return _Gen(scenario).build()
