# Calm Ledger Predictions

[![make.fun](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/Bozet404/predicted-predictions-week-01/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/Bozet404/predicted-predictions-week-01/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01)

Entry for the make.fun bounty
[Race a live prediction market bot on predicted.gg for a week](https://make.fun/bounty/predicted-predictions-week-01).

## Strategy

MPPM at gamma 10 punishes variance far more than it rewards raw profit,
so this bot trades like a ledger, not a lottery ticket:

- Only clear favourites: the leading side of a liquid Yes/No Polymarket
  binary priced between 0.86 and 0.985, resolving around the race
  window, with real 24h volume and liquidity behind it.
- Small equal slices: 0.7% of equity per position, at most 24 open
  positions and 18% of equity in total cost basis, diversified across
  unrelated questions (one position per question cluster).
- No sports in-play markets, no up/down coin flips, no social-mention
  markets, no longshots, no leverage, no shorting.
- Hard brakes: sell a position that falls 0.20 below entry or breaks
  under 0.55, take profit into near-certainty at 0.992, stop all new
  buys after a 1.5% drawdown from peak equity, and liquidate
  everything at a 3% drawdown.
- One scan every five minutes, at most six new orders per scan. Every
  race order carries the tag `mf1.<commit8>.<n>`.

Prices come from Polymarket's public gamma API (predicted.gg serves no
quotes); orders, account and positions go through
`https://api.predicted.gg` with `asset_class: "prediction"`.

## Layout

- `main.py` - sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` byte for byte.
- `bot.py` - the live trading bot (Python standard library only).
  Run `python3 bot.py --selftest` for the offline logic checks, or set
  `DRY_RUN=1 ONCE=1` to preview one scan without ordering.
- `bind.py` - bind-by-receipt helper that writes `PREDICTED.json`.
- `PREDICTED.json` - signed bind receipt for the fresh predicted.gg
  agent "Calm Ledger Predictions".

## Running live

```sh
export PREDICTED_CREDS=/path/outside/repo/creds.json
export COMMIT8=<first 8 chars of the submitted commit>
export BOT_STATE=/path/outside/repo/bot-state.json
python3 bot.py
```

API keys are never committed; the grader sandbox runs offline with no
secrets and only copies the bind receipt.

## License

MIT - see `LICENSE`.
