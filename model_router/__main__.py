"""Command line. Prints JSON; exits 0 on success, 1 on failure.

    python -m model_router connection                      # can we reach the endpoint?
    python -m model_router check gpt-4o                    # is this deployment answering?
    python -m model_router redact "Records for Abhinav - Ph: 8105674887" [--phi '{"firstname": "Abhinav"}']
    python -m model_router cost gpt-4o --input 1200 --output 300 [--cached 0]
    python -m model_router run gpt-4o --system "Be brief." --user "Which LOINC code is HbA1c?" [--phi ...]
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from model_router.common.config import RouterConfig
from model_router.common.pricing import compute_cost
from model_router.common.schemas import KnownPHI, Usage


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, default=str))


def _phi(raw: str | None, cfg: RouterConfig) -> KnownPHI | None:
    return KnownPHI.from_request(json.loads(raw), cfg.redaction.request_field_map) if raw else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m model_router", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="path to router_config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("connection", help="GET {endpoint}/openai/v1/models; no model call")
    p = sub.add_parser("check", help="config summary (no secrets) and a one-line test call")
    p.add_argument("model", nargs="?")
    p = sub.add_parser("redact", help="redact text locally; nothing is sent")
    p.add_argument("text")
    p.add_argument("--phi", help="request details as JSON")
    p = sub.add_parser("cost", help="price a token count")
    p.add_argument("model")
    p.add_argument("--input", type=int, required=True)
    p.add_argument("--output", type=int, required=True)
    p.add_argument("--cached", type=int, default=0)
    p = sub.add_parser("run", help="one call; prints result.to_dict()")
    p.add_argument("model")
    p.add_argument("--system", default="You are a helpful assistant.")
    p.add_argument("--user", required=True)
    p.add_argument("--phi", help="request details as JSON")
    p.add_argument("--summary", action="store_true", help="print summary() instead of JSON")
    args = parser.parse_args(argv)

    try:
        cfg = RouterConfig.load(args.config)
    except ValueError as e:
        _print({"ok": False, "error": str(e)})
        return 1

    if args.command == "cost":
        usage = Usage(input_tokens=args.input, cached_tokens=args.cached, output_tokens=args.output,
                      total_tokens=args.input + args.output)
        cost = compute_cost(usage, cfg, args.model)
        _print(cost.model_dump())
        return 0 if cost.usd is not None else 1

    from model_router.router import ModelRouter   # loads spaCy: only for commands that need it
    router = ModelRouter(cfg)

    if args.command == "redact":
        try:
            d = router.detect(args.text, _phi(args.phi, cfg))
        except Exception as e:
            _print({"ok": False, "error": str(e)})
            return 1
        _print({"text": d.text, "counts": d.counts})
        return 0

    if args.command == "connection":
        status = router.check_connection()
        _print(status.model_dump())
        return 0 if status.connected else 1

    if args.command == "check":
        out: dict[str, Any] = {"config": cfg.safe(), "auth": router.auth.describe(),
                               "connection": router.check_connection().model_dump()}
        ok = out["connection"]["connected"]
        if args.model:
            res = router.run(args.model, "Reply with the single word OK.", "Say OK.", max_tokens=16)
            out["model"] = {"deployed": res.ok, "error": res.error.model_dump() if res.error else None,
                            "text": res.text, "usage": res.usage.model_dump(), "cost": res.cost.model_dump()}
            ok = ok and res.ok
        _print(out)
        return 0 if ok else 1

    res = router.run(args.model, args.system, args.user, phi=_phi(args.phi, cfg))
    print(res.summary()) if args.summary else _print(res.to_dict())
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
