"""Graph admin, the certification workflow and time-bounded queries.

  uv run python -m graph schema
  uv run python -m graph pending [--type BOUND_TO] [--domain compliance]
  uv run python -m graph certify CID --by USER --reason TEXT
  uv run python -m graph deprecate CID --by USER --reason TEXT
  uv run python -m graph propose TYPE FROM_UID TO_UID --by USER [--props JSON]
  uv run python -m graph history CID
  uv run python -m graph as-of UID [--at ISO] [--type TYPE]
  uv run python -m graph changes --since ISO [--until ISO]
  uv run python -m graph bindings [--concept NAME] [--at ISO]
  uv run python -m graph certify-scenario      # stewards' decisions from scenario.yaml
  uv run python -m graph impact ASSET [--field COLUMN]
  uv run python -m graph audit AGENT DATA_CLASS [--decide]
  uv run python -m graph verify WORKFLOW

USER is a principal id such as u_an_sam. Times are ISO 8601; default now.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime

from . import certification as cert
from . import history
from .driver import NEO4J_DATABASE, driver
from .sync import apply_schema


def _when(s: str | None) -> datetime:
    if not s:
        return datetime.now(UTC)
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _fmt(v) -> str:
    if hasattr(v, "iso_format"):
        return v.iso_format()[:19]
    return "" if v is None else str(v)


def _table(rows: list[dict], cols: list[str]) -> None:
    if not rows:
        print("(none)")
        return
    widths = {c: max(len(c), *(len(_fmt(r.get(c))) for r in rows)) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        print("  ".join(_fmt(r.get(c)).ljust(widths[c]) for c in cols))


def _report(out: dict, as_json: bool, sections: list[str]) -> None:
    if as_json:
        print(json.dumps(out, indent=2, default=str))
        return
    for k, v in out.items():
        if k not in sections and not isinstance(v, list | dict):
            print(f"{k}: {v}")
    for k in sections:
        items = out.get(k) or []
        print(f"\n{k} ({len(items)})")
        for it in items:
            label = next((str(it[f]) for f in ("name", "tenant", "share", "loop", "terminal",
                                                  "classifiedAsset") if f in it), "")  # fmt: skip
            path = it.get("path") or (it.get("paths") or [[]])[0]
            extra = f"  dominates={it['dominates']}" if "dominates" in it else ""
            print(f"  {label}{extra}")
            if path:
                print("    " + " ".join(x.split(":", 1)[-1][-48:] if i % 2 == 0 else f"-{x}-"
                                        for i, x in enumerate(path)))  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument("--database", default=NEO4J_DATABASE)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("schema")
    p = sub.add_parser("pending")
    p.add_argument("--type")
    p.add_argument("--domain")
    for name in ("certify", "deprecate"):
        c = sub.add_parser(name)
        c.add_argument("cid")
        c.add_argument("--by", required=True)
        c.add_argument("--reason", required=True)
    pr = sub.add_parser("propose")
    pr.add_argument("type")
    pr.add_argument("from_uid")
    pr.add_argument("to_uid")
    pr.add_argument("--by", required=True)
    pr.add_argument("--props", default="{}")
    pr.add_argument("--method", default="declared")
    h = sub.add_parser("history")
    h.add_argument("cid")
    a = sub.add_parser("as-of")
    a.add_argument("uid")
    a.add_argument("--at")
    a.add_argument("--type")
    ch = sub.add_parser("changes")
    ch.add_argument("--since", required=True)
    ch.add_argument("--until")
    sub.add_parser("certify-scenario")
    im = sub.add_parser("impact")
    im.add_argument("asset")
    im.add_argument("--field")
    au = sub.add_parser("audit")
    au.add_argument("agent")
    au.add_argument("data_class")
    au.add_argument("--decide", action="store_true", help="ask the engines about each asset")
    ve = sub.add_parser("verify")
    ve.add_argument("workflow")
    for p_ in (im, au, ve):
        p_.add_argument("--json", action="store_true")
    b = sub.add_parser("bindings")
    b.add_argument("--concept")
    b.add_argument("--at")
    args = ap.parse_args()

    db = args.database
    with driver() as d:
        try:
            if args.command == "schema":
                print(f"applied {apply_schema(d, database=db)} schema statements to '{db}'")
            elif args.command == "pending":
                _table(cert.pending(d, db, rel_type=args.type, domain=args.domain),
                       ["cid", "domain", "type", "fromUid", "toUid", "assertedBy"])  # fmt: skip
            elif args.command in ("certify", "deprecate"):
                fn = cert.certify if args.command == "certify" else cert.deprecate
                out = fn(d, db, args.cid, by=args.by, reason=args.reason)
                print(f"{out.status}: {out.cid} (supersedes {out.supersedes}); "
                      f"domain {out.domain}; {out.decision.ref}")  # fmt: skip
            elif args.command == "propose":
                out = cert.propose(d, db, rel_type=args.type, from_uid=args.from_uid,
                                   to_uid=args.to_uid, by=args.by, method=args.method,
                                   props=json.loads(args.props))  # fmt: skip
                print(f"candidate: {out.cid} (domain {out.domain})")
            elif args.command == "history":
                _table(history.versions(d, db, args.cid),
                       ["cid", "status", "validFrom", "validTo", "certifiedBy",
                        "deprecatedBy", "reason"])  # fmt: skip
            elif args.command == "as-of":
                _table(history.as_of(d, db, args.uid, _when(args.at), args.type),
                       ["type", "fromUid", "toUid", "status", "validFrom", "validTo"])  # fmt: skip
            elif args.command == "changes":
                _table(history.changes(d, db, _when(args.since), _when(args.until)),
                       ["at", "event", "type", "fromUid", "toUid", "by", "reason"])  # fmt: skip
            elif args.command == "certify-scenario":
                from seed.scenario import load_scenario

                decisions = load_scenario().get("certifications", [])
                print(cert.apply_scenario(d, db, decisions))
            elif args.command == "impact":
                from .impact import impact

                out = impact(d, db, args.asset, field=args.field)
                _report(out, args.json, ["concepts", "metrics", "tools", "steps", "workflows",
                                         "agents", "tenants", "shares"])  # fmt: skip
            elif args.command == "audit":
                from .audit import audit

                decide = None
                if args.decide:
                    from authz.decision import evaluate

                    def decide(actor, asset):
                        req = {"subject": {"type": "agent", "id": actor},
                               "action": {"name": "read"},
                               "resource": {"type": "asset", "id": asset}}  # fmt: skip
                        return evaluate(req, driver=d, database=db).as_dict()

                out = audit(d, db, args.agent, args.data_class, decide=decide)
                _report(out, args.json, ["paths", "shares"])
            elif args.command == "verify":
                from .process import verify

                out = verify(d, db, args.workflow)
                _report(out, args.json, ["cycles", "dominance"])
            elif args.command == "bindings":
                rows = history.certified_bindings(d, db, _when(args.at), args.concept)
                _table(rows, ["concept", "asset", "route", "mode", "certifiedBy", "certifiedAt"])
        except cert.CertificationError as e:
            sys.exit(f"refused: {e}")


if __name__ == "__main__":
    main()
