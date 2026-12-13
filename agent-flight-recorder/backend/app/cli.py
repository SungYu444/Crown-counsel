"""afr-admin: key management, pricing and maintenance commands."""
from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select

from app.auth import create_api_key, revoke_api_key
from app.config import get_settings
from app.costs import load_pricing_file, upsert_pricing
from app.db import SessionLocal
from app.models import ApiKey
from app.services import analyze_recent, apply_retention


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="afr-admin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("create-key", help="create an API key (printed once)")
    ck.add_argument("--name", required=True)
    ck.add_argument("--scopes", required=True, help="comma separated: read,write,admin,chat")
    ck.add_argument("--agent-id", default=None,
                    help="registered agent this write key may poll and reply as")
    sub.add_parser("list-keys")
    rk = sub.add_parser("revoke-key")
    rk.add_argument("key_id", type=int)
    lp = sub.add_parser("load-pricing", help="load a pricing YAML file")
    lp.add_argument("path")
    sub.add_parser("analyze", help="run detection rules over recent runs")
    sub.add_parser("retention", help="apply the retention policy now")
    args = ap.parse_args(argv)

    db = SessionLocal()
    try:
        if args.cmd == "create-key":
            try:
                key = create_api_key(
                    db, args.name, [s.strip() for s in args.scopes.split(",") if s.strip()],
                    agent_id=args.agent_id,
                )
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(key)
            print("Store this key now; it cannot be shown again.", file=sys.stderr)
        elif args.cmd == "list-keys":
            for k in db.execute(select(ApiKey).order_by(ApiKey.id)).scalars():
                print(json.dumps({"id": k.id, "name": k.name, "prefix": k.prefix,
                                  "scopes": k.scopes, "agent_id": k.agent_id,
                                  "revoked": k.revoked_at is not None,
                                  "last_used_at": str(k.last_used_at) if k.last_used_at
                                  else None}))
        elif args.cmd == "revoke-key":
            print("revoked" if revoke_api_key(db, args.key_id) else "not found or already revoked")
        elif args.cmd == "load-pricing":
            n = upsert_pricing(db, load_pricing_file(args.path), "cli")
            print(f"upserted {n} price entries")
        elif args.cmd == "analyze":
            print(f"new detections: {analyze_recent(db, get_settings())}")
        elif args.cmd == "retention":
            print(json.dumps(apply_retention(db, get_settings())))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
