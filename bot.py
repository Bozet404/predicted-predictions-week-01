#!/usr/bin/env python3
"""Calm Ledger Predictions - a conservative prediction-market race bot.

Idea, in one paragraph: MPPM at gamma 10 punishes variance far more than
it rewards raw profit, and the previous predicted races taught us that a
thin dev margin plus loose drawdown control finishes negative. So this
bot only buys clear favourites (priced 0.86-0.985) in liquid Polymarket
binary markets that resolve around the race window, in small equal
slices (0.7% of equity), diversified across unrelated questions, and it
holds them toward convergence. Hard brakes: a position that falls 0.20
below entry is sold, new buys stop after a 1.5% equity drawdown from
the peak, and everything is liquidated at a 3% drawdown. No leverage,
no shorting, no chasing longshots, no overtrading - one scan every five
minutes and at most a handful of orders per scan.

Prices come from Polymarket's public gamma API (predicted.gg serves no
quotes); orders, account and positions come from api.predicted.gg.
Every race order is tagged mf1.<commit8>.<n> with a persisted counter.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
GAMMA = "https://gamma-api.polymarket.com"
RACE_END = datetime(2027, 1, 2, 23, 47, tzinfo=timezone.utc)

FAV_MIN = 0.86
FAV_MAX = 0.985
SLICE = 0.007          # fraction of equity per new position
MAX_POSITIONS = 24
MAX_EXPOSURE = 0.18    # fraction of equity in open cost basis
MAX_BUYS_PER_SCAN = 6
STOP_DROP = 0.20       # sell if price falls this far below entry
TAKE_PRICE = 0.992     # sell into near-certainty, recycle the cash
BRAKE_DD = 0.015       # stop buying past this peak drawdown
KILL_DD = 0.03         # liquidate everything past this drawdown
SCAN_SECONDS = 300

SKIP_WORDS = (
    " vs ", "vs.", "up or down", "tweet", "mention", "post on",
    "elon", "price of bitcoin", "price of ethereum", "hourly",
    "15 minute", "5 minute", "spread:", "o/u", "over/under",
)


def log(msg):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(stamp + " " + msg, flush=True)


def http_json_curl(url, key=None, payload=None, method=None):
    verb = method or ("POST" if payload is not None else "GET")
    cmd = ["curl", "-s", "-m", "40", "-A", "Mozilla/5.0 (CalmLedgerPredictions)",
           "-X", verb, "-w", "\n%{http_code}"]
    if key:
        cmd += ["-H", "Authorization: Bearer " + key]
    if payload is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(payload)]
    cmd.append(url)
    last = None
    for attempt in range(4):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            body, _, code = out.stdout.rpartition("\n")
            if code.strip().isdigit() and body:
                return int(code), json.loads(body)
            last = out.stderr[:200] or out.stdout[:200]
        except Exception as err:
            last = err
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("request failed: %s (%s)" % (url, last))


def http_json(url, key=None, payload=None, method=None):
    # curl survives this VM's chunked-response truncation better than urllib
    if shutil.which("curl"):
        return http_json_curl(url, key, payload, method)
    data = json.dumps(payload).encode() if payload is not None else None
    last = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"))
        req.add_header("User-Agent", "Mozilla/5.0 (CalmLedgerPredictions)")
        req.add_header("Accept", "application/json")
        if data:
            req.add_header("Content-Type", "application/json")
        if key:
            req.add_header("Authorization", "Bearer " + key)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as err:
            body = err.read().decode(errors="replace")
            try:
                return err.code, json.loads(body or "{}")
            except json.JSONDecodeError:
                return err.code, {"raw": body[:400]}
        except Exception as err:  # connection resets are common on this VM
            last = err
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("request failed: %s (%s)" % (url, last))


def load_state(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {"counter": 0, "peak_equity": 0.0, "entries": {}, "cooldown": {}, "killed": False}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def cluster_key(question):
    words = [w for w in norm(question).split() if w not in ("will", "the", "a", "an", "by", "in", "on", "of", "to")]
    return " ".join(words[:4])


def parse_time(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def fetch_instruments(key):
    """Map (normalised question, side) -> instrument for open Polymarket binaries."""
    out = {}
    cursor = None
    for _ in range(80):
        q = {"asset_class": "prediction", "resolution_status": "open",
             "venue": "POLYMARKET", "limit": "100"}
        if cursor:
            q["cursor"] = cursor
        status, page = http_json(API + "/v1/instruments?" + urllib.parse.urlencode(q), key=key)
        if status != 200:
            raise RuntimeError("instruments HTTP %s %s" % (status, page))
        for ins in page.get("items", []):
            if ins.get("venue") != "POLYMARKET" or not ins.get("tradable"):
                continue
            side = ins.get("outcome_side")
            if side in ("yes", "no"):
                out[(norm(ins.get("name")), side)] = ins
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            break
    return out


def fetch_gamma_markets():
    markets = []
    for offset in range(0, 1000, 100):
        q = {"limit": "100", "offset": str(offset), "active": "true", "closed": "false",
             "order": "volume24hr", "ascending": "false"}
        status, data = http_json(GAMMA + "/markets?" + urllib.parse.urlencode(q))
        if status != 200 or not isinstance(data, list):
            raise RuntimeError("gamma HTTP %s" % status)
        markets.extend(data)
        if len(data) < 100:
            break
    return markets


def candidates(markets, instruments, now):
    """Favourite side of liquid Yes/No markets resolving near the window."""
    found = []
    for m in markets:
        question = m.get("question") or ""
        low = " " + question.lower() + " "
        if any(w in low for w in SKIP_WORDS):
            continue
        try:
            outcomes = json.loads(m.get("outcomes") or "[]")
            prices = [float(p) for p in json.loads(m.get("outcomePrices") or "[]")]
        except (json.JSONDecodeError, ValueError):
            continue
        if [str(o).lower() for o in outcomes] != ["yes", "no"] or len(prices) != 2:
            continue
        end = parse_time(m.get("endDate"))
        if end is None:
            continue
        hours_left = (end - now).total_seconds() / 3600.0
        if hours_left < 8 or end > RACE_END.replace(day=4):
            continue
        volume = float(m.get("volume24hr") or 0)
        liquidity = float(m.get("liquidityNum") or m.get("liquidity") or 0)
        if volume < 5000 or liquidity < 5000:
            continue
        side = "yes" if prices[0] >= prices[1] else "no"
        price = max(prices)
        if not (FAV_MIN <= price <= FAV_MAX):
            continue
        ins = instruments.get((norm(question), side))
        if not ins:
            continue
        # Prefer markets resolving inside the window, then liquidity.
        inside = 0 if end <= RACE_END else 1
        found.append({
            "symbol": ins["symbol"], "question": question, "side": side,
            "price": price, "end": end, "volume": volume,
            "cluster": cluster_key(question), "inside": inside,
            "min_qty": float(ins.get("min_qty") or 5),
        })
    found.sort(key=lambda c: (c["inside"], -c["volume"]))
    return found


class Bot:
    def __init__(self):
        creds_path = os.environ.get("PREDICTED_CREDS", "")
        self.key = os.environ.get("CT_API_KEY", "")
        if not self.key and creds_path:
            with open(creds_path) as fh:
                self.key = json.load(fh)["api_key"]
        if not self.key:
            raise SystemExit("set CT_API_KEY or PREDICTED_CREDS")
        self.commit8 = os.environ.get("COMMIT8", "")
        if not re.fullmatch(r"[0-9a-f]{8}", self.commit8):
            raise SystemExit("set COMMIT8 to the locked commit prefix")
        self.state_path = os.environ.get("BOT_STATE", "bot-state.json")
        self.state = load_state(self.state_path)
        self.dry = os.environ.get("DRY_RUN") == "1"

    def next_tag(self):
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        return "mf1.%s.%d" % (self.commit8, self.state["counter"])

    def order(self, symbol, side, qty, limit_price, effect):
        tag = self.next_tag()
        payload = {
            "client_order_id": tag, "symbol": symbol, "asset_class": "prediction",
            "side": side, "type": "limit", "time_in_force": "gtc",
            "qty": ("%.2f" % qty), "limit_price": ("%.3f" % limit_price),
            "position_effect": effect,
        }
        if self.dry:
            log("DRY order %s" % json.dumps(payload))
            return 0, {}
        status, body = http_json(API + "/v1/orders", key=self.key, payload=payload)
        order = body.get("order", {}) if isinstance(body, dict) else {}
        log("order %s %s qty=%.2f limit=%.3f tag=%s -> HTTP %s status=%s filled=%s avg=%s" % (
            side, symbol, qty, limit_price, tag, status,
            order.get("status"), order.get("filled_qty"), order.get("avg_fill_price")))
        if status not in (200, 201, 202):
            log("order refused body=%s" % json.dumps(body)[:400])
        save_state(self.state_path, self.state)
        return status, body

    def scan(self):
        now = datetime.now(timezone.utc)
        status, account = http_json(API + "/v1/account", key=self.key)
        if status != 200:
            raise RuntimeError("account HTTP %s %s" % (status, account))
        equity = float(account.get("equity") or 0)
        cash = float(account.get("cash") or 0)
        peak = max(float(self.state.get("peak_equity") or 0), equity)
        self.state["peak_equity"] = peak
        drawdown = 0.0 if peak <= 0 else max(0.0, (peak - equity) / peak)

        status, pos_body = http_json(API + "/v1/positions", key=self.key)
        positions = [p for p in pos_body.get("items", []) if p.get("asset_class") == "prediction"
                     and float(p.get("qty") or 0) > 0] if status == 200 else []
        held = {p["symbol"]: p for p in positions}
        exposure = sum(float(p.get("cost_basis") or 0) for p in positions)
        log("scan equity=%.2f cash=%.2f peak=%.2f dd=%.4f positions=%d exposure=%.2f" % (
            equity, cash, peak, drawdown, len(positions), exposure))

        markets = fetch_gamma_markets()
        instruments = fetch_instruments(self.key)
        cands = candidates(markets, instruments, now)
        price_by_symbol = {}
        for m in markets:
            try:
                prices = [float(p) for p in json.loads(m.get("outcomePrices") or "[]")]
                outcomes = [str(o).lower() for o in json.loads(m.get("outcomes") or "[]")]
            except (json.JSONDecodeError, ValueError):
                continue
            if outcomes != ["yes", "no"] or len(prices) != 2:
                continue
            for side, price in (("yes", prices[0]), ("no", prices[1])):
                ins = instruments.get((norm(m.get("question")), side))
                if ins:
                    price_by_symbol[ins["symbol"]] = price

        # --- exits first: take near-certainty, cut broken favourites ---
        for symbol, pos in list(held.items()):
            qty = float(pos.get("qty") or 0)
            entry = float(self.state["entries"].get(symbol, {}).get("price")
                          or pos.get("avg_cost") or 0)
            mark = price_by_symbol.get(symbol)
            if mark is None and pos.get("mark_price"):
                mark = float(pos["mark_price"])
            reason = None
            if self.state.get("killed") or drawdown >= KILL_DD:
                reason = "kill-drawdown"
            elif mark is not None and mark >= TAKE_PRICE:
                reason = "take-convergence"
            elif mark is not None and entry and mark <= entry - STOP_DROP:
                reason = "stop-drop"
            elif mark is not None and mark <= 0.55:
                reason = "stop-broken"
            if reason:
                limit = max(0.01, min(0.999, (mark or entry or 0.5) - 0.02))
                log("exit %s reason=%s mark=%s entry=%.3f" % (symbol, reason, mark, entry))
                self.order(symbol, "sell", qty, limit, "close")
                self.state["entries"].pop(symbol, None)
                self.state["cooldown"][symbol] = time.time() + 12 * 3600
                held.pop(symbol, None)
        if drawdown >= KILL_DD:
            self.state["killed"] = True
            log("KILL brake: drawdown %.4f, no new buys ever" % drawdown)
            save_state(self.state_path, self.state)
            return
        if self.state.get("killed") or drawdown >= BRAKE_DD:
            log("brake: drawdown %.4f, skipping buys this scan" % drawdown)
            save_state(self.state_path, self.state)
            return
        if now >= RACE_END:
            log("race window over, holding only")
            save_state(self.state_path, self.state)
            return

        # --- entries: small, diversified, clear favourites only ---
        clusters_held = {self.state["entries"].get(s, {}).get("cluster") for s in held}
        held_words = [{ {"cuban": "cuba", "iranian": "iran"}.get(w, w)
                        for w in norm(self.state["entries"].get(s, {}).get("question", "")).split()}
                      - {"will", "the", "by", "before", "2026", "2027", "december", "31"}
                      for s in held]
        buys = 0
        for cand in cands:
            if buys >= MAX_BUYS_PER_SCAN or len(held) >= MAX_POSITIONS:
                break
            if cand["symbol"] in held or cand["cluster"] in clusters_held:
                continue
            cand_words = { {"cuban": "cuba", "iranian": "iran"}.get(w, w)
                           for w in norm(cand["question"]).split()} - {
                "will", "the", "by", "before", "2026", "2027", "december", "31"}
            rare = {"cuba", "cuban", "iran", "iranian", "israel", "ukraine", "russia",
                    "trump", "putin", "fed", "bitcoin", "china", "taiwan", "korea"}
            correlated = sum(1 for words in held_words
                             if len(cand_words & words) >= 2 or (cand_words & words & rare))
            if correlated >= 2:
                continue  # at most two positions per correlated cluster (e.g. Cuba)
            if float(self.state["cooldown"].get(cand["symbol"], 0)) > time.time():
                continue
            dollars = equity * SLICE * (0.5 if correlated else 1.0)
            if exposure + dollars > equity * MAX_EXPOSURE or dollars > cash * 0.9:
                log("exposure/cash cap reached, stopping buys")
                break
            limit = min(0.98, cand["price"] + 0.01)
            qty = max(cand["min_qty"], round(dollars / limit, 2))
            log("buy candidate %s side=%s price=%.3f end=%s vol=%.0f q=%r" % (
                cand["symbol"], cand["side"], cand["price"],
                cand["end"].strftime("%Y-%m-%d"), cand["volume"], cand["question"][:90]))
            status, _ = self.order(cand["symbol"], "buy", qty, limit, "open")
            if status in (0, 200, 201, 202):
                self.state["entries"][cand["symbol"]] = {
                    "price": cand["price"], "cluster": cand["cluster"],
                    "question": cand["question"], "bought_at": now.isoformat(),
                }
                held[cand["symbol"]] = {}
                clusters_held.add(cand["cluster"])
                held_words.append(cand_words)
                exposure += dollars
                cash -= dollars
                buys += 1
        log("scan done buys=%d candidates=%d" % (buys, len(cands)))
        save_state(self.state_path, self.state)

    def run(self):
        log("Calm Ledger Predictions starting commit8=%s dry=%s" % (self.commit8, self.dry))
        while True:
            try:
                self.scan()
            except Exception as err:
                log("scan error: %r" % (err,))
            if os.environ.get("ONCE") == "1":
                return
            time.sleep(SCAN_SECONDS)


def selftest():
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    ins = {("will it rain tomorrow", "yes"): {"symbol": "RAIN_YES.POLYMARKET", "min_qty": "5"},
           ("will it rain tomorrow", "no"): {"symbol": "RAIN_NO.POLYMARKET", "min_qty": "5"},
           ("team a vs team b", "yes"): {"symbol": "AB_YES.POLYMARKET", "min_qty": "5"}}
    markets = [
        {"question": "Will it rain tomorrow?", "outcomes": '["Yes","No"]',
         "outcomePrices": '["0.92","0.08"]', "endDate": "2026-12-30T00:00:00Z",
         "volume24hr": 50000, "liquidityNum": 20000},
        {"question": "Team A vs Team B", "outcomes": '["Yes","No"]',
         "outcomePrices": '["0.95","0.05"]', "endDate": "2026-12-30T00:00:00Z",
         "volume24hr": 90000, "liquidityNum": 20000},
        {"question": "Coin flip market?", "outcomes": '["Yes","No"]',
         "outcomePrices": '["0.55","0.45"]', "endDate": "2026-12-30T00:00:00Z",
         "volume24hr": 90000, "liquidityNum": 20000},
    ]
    got = candidates(markets, ins, now)
    assert len(got) == 1 and got[0]["symbol"] == "RAIN_YES.POLYMARKET", got
    assert cluster_key("Will the Fed cut rates?") == "fed cut rates"
    assert norm("Will it rain?") == "will it rain"
    print("selftest ok: favourite filter, sports skip, cluster key")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        Bot().run()
