"""Inspect and create the Action Gateway connections the C-like sessions need.

  python gateway_connect.py list
  python gateway_connect.py connect --actor ACTOR_ID
  python gateway_connect.py share --credential CREDENTIAL_ID

Uses the API token stored in doctl's CONFIRM_CONTEXT (default inject-test) and never prints it.
"""
import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from confirm_common import GW_BOARD, GW_LINGO

API = "https://api.digitalocean.com/v2/action-gateway"
CONTEXT = os.environ.get("CONFIRM_CONTEXT", "inject-test")
SECRET_KEYS = {"api_key", "client_secret", "token", "access_token", "refresh_token"}


def token():
    cfg = yaml.safe_load((Path.home() / ".config/doctl/config.yaml").read_text())
    return cfg["auth-contexts"][CONTEXT]


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token()}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def scrub(value):
    if isinstance(value, dict):
        return {k: ("<hidden>" if k in SECRET_KEYS else scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def show(label, status, data):
    print(f"=== {label} ({status}) ===")
    print(json.dumps(scrub(data), indent=1)[:4000])


def credentials(provider):
    status, data = call("GET", f"/provider-credentials?provider={provider}")
    return status, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["list", "connect", "share"])
    ap.add_argument("--actor")
    ap.add_argument("--credential")
    ap.add_argument("--lingo-credential")
    args = ap.parse_args()

    if args.action == "share":
        if not args.credential:
            raise SystemExit("--credential is required for share")
        show("credential before", *call("GET", f"/provider-credentials/{args.credential}"))
        show("share credential", *call("PATCH", f"/provider-credentials/{args.credential}",
                                       {"reusable_by_team": True}))
        return

    if args.action == "list":
        for provider in (GW_BOARD, GW_LINGO):
            show(f"mcp server {provider}", *call("GET", f"/mcp-servers/{provider}"))
            show(f"credentials for {provider}", *credentials(provider))
        show("connections", *call("GET", "/connections"))
        return

    if not args.actor:
        raise SystemExit("--actor is required for connect")
    cred_id = args.credential
    if not cred_id:
        status, data = credentials(GW_BOARD)
        creds = [c for c in data.get("credentials", []) if c.get("provider") in (GW_BOARD, None)]
        if status != 200 or not creds:
            show(f"credentials for {GW_BOARD}", status, data)
            raise SystemExit("No credential found for the board provider; pass --credential.")
        cred_id = creds[0]["id"]
    body = {"provider": GW_BOARD, "user_id": args.actor,
            "credential": {"team_credential": {"credential_id": cred_id}}}
    show(f"connect {GW_BOARD}", *call("POST", "/connections", body))
    lingo_cred = ({"team_credential": {"credential_id": args.lingo_credential}}
                  if args.lingo_credential else {"none": {}})
    body = {"provider": GW_LINGO, "user_id": args.actor, "credential": lingo_cred}
    show(f"connect {GW_LINGO}", *call("POST", "/connections", body))


if __name__ == "__main__":
    main()
