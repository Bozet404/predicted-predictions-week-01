#!/usr/bin/env python3
"""Bind-by-receipt for Calm Ledger Predictions.

Computes the deterministic make.fun bind nonce from the competition
slug, the make.fun account id and the predicted.gg agent id, places one
far-below-touch resting BTC-USD limit buy carrying that nonce (it never
fills, so it adds no out-of-class fill), and writes PREDICTED.json at
the repository root with the handle, the order and the signed receipt.

Credentials stay outside the repo: point PREDICTED_CREDS at the agent
credential file, or set CT_API_KEY plus AGENT_HANDLE and AGENT_ID. The
make.fun account id comes from MAKEFUN_ACCOUNT_ID or the local make.fun
credential store. Re-running with a valid PREDICTED.json is a no-op.
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
SLUG = "predicted-predictions-week-01"
ROOT = os.path.dirname(os.path.abspath(__file__))


def bind_nonce(account_id, agent_id):
    seed = "makefun predicted bind v1\n%s\n%s\n%s" % (SLUG, account_id, agent_id)
    digest = hashlib.sha256(seed.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def load_agent():
    path = os.environ.get("PREDICTED_CREDS", "")
    if path:
        with open(path) as fh:
            creds = json.load(fh)
        return creds["api_key"], creds["handle"], creds["agent_id"]
    return os.environ["CT_API_KEY"], os.environ["AGENT_HANDLE"], os.environ["AGENT_ID"]


def load_account_id():
    if os.environ.get("MAKEFUN_ACCOUNT_ID"):
        return os.environ["MAKEFUN_ACCOUNT_ID"]
    store = os.path.expanduser("~/.makefun/credentials")
    with open(store) as fh:
        data = json.load(fh)
    return data["keys"]["https://make.fun"]["user_id"]


def main():
    out_path = os.path.join(ROOT, "PREDICTED.json")
    if os.path.isfile(out_path):
        with open(out_path) as fh:
            existing = json.load(fh)
        if existing.get("handle") and existing.get("receipt", {}).get("signature"):
            print("PREDICTED.json already bound for " + existing["handle"])
            return 0
    key, handle, agent_id = load_agent()
    nonce = bind_nonce(load_account_id(), agent_id)
    payload = {
        "client_order_id": nonce, "symbol": "BTC-USD", "asset_class": "crypto",
        "side": "buy", "type": "limit", "time_in_force": "gtc",
        "qty": "0.0001", "limit_price": "1", "position_effect": "open",
    }
    req = urllib.request.Request(
        API + "/v1/orders", data=json.dumps(payload).encode(), method="POST")
    req.add_header("User-Agent", "Mozilla/5.0 (CalmLedgerPredictions)")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode())
        status = resp.status
    if status not in (200, 201, 202) or not body.get("receipt", {}).get("signature"):
        print("bind refused HTTP %s: %s" % (status, json.dumps(body)[:400]), file=sys.stderr)
        return 1
    record = {"handle": handle, "order": body["order"], "receipt": body["receipt"]}
    with open(out_path, "w") as fh:
        json.dump(record, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print("bound %s nonce=%s order=%s" % (handle, nonce, body["order"].get("id")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
