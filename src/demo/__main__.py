"""The standards demo: the same canonical request, with the presenter choosing which
standard or implementation carries each hop.

  uv run demo                                  one run with the defaults
  uv run demo --principal portfolio_manager --route http --engines opa --token obo
  uv run demo --gateway agentgateway --a2a delegate --lineage --skills --exchange
  uv run demo menu                             interactive menu
  uv run demo matrix [--full] [--json]         the modularity proof
  uv run demo visual [--no-export] [--port N]  the 3D visual, from freshly recorded runs

Gateways run on demand:  docker compose --profile agentgateway --profile agent-router up -d
"""

from __future__ import annotations

import argparse
import json
import sys

from .options import CHOICES, HELP, SWITCHES, Options


def _add_option_flags(ap: argparse.ArgumentParser) -> None:
    d = Options()
    ap.add_argument("--principal", default=d.principal,
                    help=f"{HELP['principal']}: {', '.join(CHOICES['principal'])}, "
                         "or a user id (u_...)")  # fmt: skip
    for name in ("route", "a2a", "gateway", "engines", "token"):
        ap.add_argument(f"--{name}", choices=CHOICES[name], default=getattr(d, name),
                        help=HELP[name])  # fmt: skip
    for name in SWITCHES:
        ap.add_argument(f"--{name}", action=argparse.BooleanOptionalAction,
                        default=getattr(d, name), help=HELP[name])  # fmt: skip


def options_from(args: argparse.Namespace) -> Options:
    return Options(**{k: getattr(args, k) for k in (*CHOICES, *SWITCHES)})


def run_once(opts: Options, as_json: bool, query: bool = True) -> int:
    from . import render
    from .run import execute, to_json

    result = execute(opts)
    print(to_json(result) if as_json else render.text(result, query=query))
    return 0 if result.get("plan") else 1


def menu() -> int:
    opts = Options()
    keys = [*CHOICES, *SWITCHES]
    while True:
        print("\nStandards demo: the same request, your choice of standard per hop\n")
        for i, k in enumerate(keys, 1):
            v = getattr(opts, k)
            shown = ("on" if v else "off") if isinstance(v, bool) else v
            extra = f" -> {opts.user}" if k == "principal" and opts.user else ""
            print(f"  {i:>2}. {k:<10} {shown:<18}{extra:<16} {HELP[k][:70]}")
        print("\n  number: change   r: run   m: run the matrix   q: quit")
        try:
            pick = input("> ").strip().lower()
        except EOFError:
            return 0
        if pick in ("q", "quit", "exit"):
            return 0
        if pick == "r":
            try:
                run_once(opts, as_json=False)
            except Exception as exc:
                print(f"run failed: {exc}")
            continue
        if pick == "m":
            matrix(full=False, as_json=False)
            continue
        if not pick.isdigit() or not 1 <= int(pick) <= len(keys):
            continue
        k = keys[int(pick) - 1]
        if k in SWITCHES:
            opts = opts.with_(**{k: not getattr(opts, k)})
            continue
        choices = CHOICES[k]
        for i, c in enumerate(choices, 1):
            print(f"     {i}. {c}")
        sel = input(f"  {k}> ").strip()
        if sel.isdigit() and 1 <= int(sel) <= len(choices):
            opts = opts.with_(**{k: choices[int(sel) - 1]})


def matrix(full: bool, as_json: bool, workers: int = 4) -> int:
    from . import matrix as m

    options = m.options_matrix(full=full)
    print(f"running {len(options)} combinations ({'full' if full else 'factored'})...",
          file=sys.stderr)  # fmt: skip

    def progress(o, r):
        mark = "ok " if r.get("plan") else "ERR"
        print(f"  {mark} {o.label()}", file=sys.stderr)

    results = m.run_matrix(options, workers=workers, progress=progress)
    report = m.check(results)
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(f"\nMODULARITY {'PASSED' if report['ok'] else 'FAILED'}: {report['runs']} runs")
        for p, s in report["principals"].items():
            print(
                f"  {p:<18} {s['runs']:>3} runs, {s['distinctPlans']} distinct plan(s), "
                f"mandates {s['mandates']}"
            )
        for f in report["failures"]:
            print(f"  FAIL {f}")
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> None:
    import logging

    # The MCP client logs a warning when a proxy answers session DELETE with 202.
    logging.getLogger("mcp.client.streamable_http").setLevel(logging.ERROR)
    ap = argparse.ArgumentParser(prog="demo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument(
        "command", nargs="?", default="run", choices=["run", "menu", "matrix", "visual"]
    )
    _add_option_flags(ap)
    ap.add_argument("--json", action="store_true", help="print the run as JSON")
    ap.add_argument("--no-query", action="store_true", help="omit the Neo4j Browser query")
    ap.add_argument("--full", action="store_true", help="matrix: the full cartesian product")
    ap.add_argument("--workers", type=int, default=4, help="matrix: parallel runs")
    ap.add_argument(
        "--no-export",
        action="store_true",
        help="visual: serve the last recorded runs instead of recording new ones",
    )
    ap.add_argument("--port", type=int, default=8770, help="visual: local port")
    ap.add_argument("--no-open", action="store_true", help="visual: don't open a browser")
    args = ap.parse_args(argv)
    if args.command == "menu":
        sys.exit(menu())
    if args.command == "matrix":
        sys.exit(matrix(args.full, args.json, args.workers))
    if args.command == "visual":
        from . import visual

        if not args.no_export:
            visual.export(progress=lambda m: print(m, file=sys.stderr))
        visual.serve(args.port, open_browser=not args.no_open)
        return
    sys.exit(run_once(options_from(args), args.json, not args.no_query))


if __name__ == "__main__":
    main()
