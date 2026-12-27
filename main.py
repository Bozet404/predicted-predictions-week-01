#!/usr/bin/env python3
"""Sandbox entrypoint for Calm Ledger Predictions.

The grader runs this file offline. Its only job is to hand the signed
bind receipt to the scorer, byte for byte, so the live window snapshot
can be matched to this repository. All trading happens outside the
sandbox in bot.py.
"""

import json
import os
import shutil
import sys


def find_receipt():
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(here, "PREDICTED.json"), "/bot/PREDICTED.json"):
        if os.path.isfile(candidate):
            return candidate
    return None


def main():
    source = find_receipt()
    if source is None:
        print("PREDICTED.json not found next to main.py or in /bot", file=sys.stderr)
        return 1
    with open(source, "rb") as fh:
        raw = fh.read()
    if len(raw) > 16384:
        print("PREDICTED.json exceeds the 16384 byte bind limit", file=sys.stderr)
        return 1
    record = json.loads(raw.decode("utf-8"))
    if not record.get("handle") or not record.get("receipt", {}).get("signature"):
        print("PREDICTED.json lacks handle or signed receipt", file=sys.stderr)
        return 1
    out_dir = os.environ.get("OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "PREDICTED.json")
    shutil.copyfile(source, target)
    print("copied bind receipt to " + target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
