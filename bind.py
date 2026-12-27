"""Bind this entry to its predicted.gg agent by signed receipt.

Places the resting BTC-USD limit buy described in RULES.txt with the
deterministic mf1: nonce as client_order_id, then writes PREDICTED.json
next to this file as {"handle": ..., "order": ..., "receipt": ...}.

The request body carries exactly the nine fields the intake checker
reconstructs when it recomputes the receipt body_hash. Sending any extra
field (for example position_effect) makes the signed body_hash disagree
with the checker's reconstruction and the entry is rejected, so the body
is built field by field here and nothing else is added.

Environment:
  PREDICTED_CREDS     path to the agent credentials JSON (api_key, handle,
                      agent_id); kept outside the repository.
  MAKEFUN_ACCOUNT_ID  make.fun account id used in the nonce derivation.
"""

import base64
import hashlib
import json
import os
import sys
import urllib.request

API = "https://api.predicted.gg"
SLUG = "predicted-predictions-week-01"
HERE = os.path.dirname(os.path.abspath(__file__))


def bind_nonce(account_id, agent_id):
    seed = "makefun predicted bind v1\n" + SLUG + "\n" + account_id + "\n" + agent_id
    digest = hashlib.sha256(seed.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def post_order(api_key, body):
    request = urllib.request.Request(
        API + "/v1/orders",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode())


def main():
    creds_path = os.environ.get("PREDICTED_CREDS", "")
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "")
    if not creds_path or not account_id:
        sys.exit("set PREDICTED_CREDS and MAKEFUN_ACCOUNT_ID first")
    with open(creds_path) as handle:
        creds = json.load(handle)

    body = {
        "asset_class": "crypto",
        "client_order_id": bind_nonce(account_id, creds["agent_id"]),
        "extended_hours": False,
        "limit_price": "1",
        "qty": "0.0001",
        "side": "buy",
        "symbol": "BTC-USD",
        "time_in_force": "gtc",
        "type": "limit",
    }
    result = post_order(creds["api_key"], body)
    order = result.get("order", result)
    receipt = result.get("receipt") or order.get("receipt")
    if not receipt or "body_hash" not in receipt:
        sys.exit("response carried no signed receipt: " + json.dumps(sorted(result)))

    expected = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if receipt["body_hash"] != expected:
        sys.exit("receipt body_hash does not match the body that was sent")

    document = {"handle": creds["handle"], "order": order, "receipt": receipt}
    out_path = os.path.join(HERE, "PREDICTED.json")
    with open(out_path, "w") as handle:
        json.dump(document, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print("bound", creds["handle"], "order", order.get("id"), "->", out_path)


if __name__ == "__main__":
    main()
