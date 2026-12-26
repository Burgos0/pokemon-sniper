# pokemon-sniper

A Pokémon card **paper-trading** bot. It trades a virtual $1,000 bankroll on
real daily TCGplayer prices (via [TCGCSV](https://tcgcsv.com)), never buys
anything real, and publishes everything to one dashboard page.
Paper trading. Returns before fees.

**New here? Read the guide:** [`docs/Pokemon-Sniper-guide.pdf`](docs/Pokemon-Sniper-guide.pdf)
(six pages: how it works, the rules, the results, the code map and what to
build next; written 2026-12-25 for version 2.1).

See [`SNIPER_BUILD_SPEC.md`](SNIPER_BUILD_SPEC.md) for the full spec.

## Setup

```sh
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
brew install p7zip   # or apt-get install p7zip-full; needed for the backfill
```

## Data

- `python -m scripts.backfill_archive` loads the full price history from
  TCGCSV's daily archives (2024-02-08 to yesterday). It is resumable: stop it
  and re-run any time. Every archive is cached in `data/archive_cache/` and
  never downloaded twice.
- `python -m scripts.fetch_prices` fetches today's prices from the live API.
- `python -m scripts.restore_snapshot` / `publish_snapshot` move
  `data/prices.db` to and from GitHub Release assets.
- All tunable numbers live in `sniper/config.py`.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -t .
```

## Version 2.0 (paper bot)

Version 1.0 lost 54.5% in 31 days. It bought old, rarely-sold cards whose
cheapest listing was nowhere near the market price, then sold at market.

Version 2.0 changes three things, all in `sniper/config.py`:

1. **Clean market** (`UNIVERSE_LOW_MIN_RATIO`, `UNIVERSE_LOW_MAX_RATIO`): a
   card is tradeable only while its cheapest listing is within 85% to 110% of
   its market price. Far below, the listings are played copies. Far above,
   nothing is for sale at the market price.
2. **Jump limit** (`C_MAX_JUMP`): rule C no longer buys a card whose price
   jumped past 1.5x its flat price in 3 days. That is one odd sale, not a turn.

3. **Sell to make room, not to lock in profit.** Three sell rules, first to
   hit: a winner that falls 10% from its peak after being up 20%
   (`TRAIL_DROP`), a loser at -20% (`HARD_STOP`), or 60 days held
   (`TIME_STOP_DAYS`, was 90). The fixed +40% take-profit is gone
   (`TAKE_PROFIT = None`). These came from replaying 2,275 sell-rule
   combinations against buy-and-hold in 2024, 2025 and 2026 separately. The
   best exact combination changed every year; what held every year was that
   selling sooner than 90 days beats holding longer. This is paper trading:
   sales are free here, and real selling fees would punish this much trading.

Each version trades its own account (`LIVE_ACCOUNT`) from a fresh $1,000.
Version 1.0's account stays in the ledger exactly as it ended and is shown on
the dashboard under "Earlier versions".

## Version 2.1: up to 30 cards

Version 2.1 (2026-12-26) raises `MAX_OPEN_POSITIONS` from 10 to 30. Nothing
else changes, and it keeps version 2.0's account.

Why: with 10 slots about half the money sat idle. Replayed over the price
history with only this number changed:

| Most cards held | Beats holding (20 rolling one-year windows) | Median lead | Cash idle |
|---|---|---|---|
| 10 | 16 of 20 | +16.8 pts | 18% |
| 20 | 17 of 20 | +21.3 pts | 6% |
| 30 | 17 of 20 | +29.7 pts | 4% |
| 40 or 100 | same as 30 | same as 30 | 4% |

Above 30 nothing changes in a one-year window: a $1,000 account is out of
cash by then. Raising the per-set limit from 2 to 3 or 4 did not help
consistently, so it stays at 2. Worst drawdown is about the same (-10% to
-11%). The bot sells about 100 times a year instead of 56, which is free on
paper and would not be with real fees. This number was picked on the same
history the other rules were tuned on, so treat the gain as optimistic.

## Two pages: video and back end

`scripts/build_dashboard.py` writes two pages from the same data.

- `site/index.html` is the **video page**: totals, daily value, Inventory
  (open positions) and Cards Sold (closed trades). No intro text or
  explanations, so it is clean on screen. It does not link to the back end.
  Its footer still says it is paper trading.
- `site/backend.html` is the **back end**: everything on the video page plus
  the intro and explanations, earlier versions, room to buy (slots, idle cash, sets at the per-set limit), each card's sell
  levels, today's signals, the rule scoreboard, data health and the backtest.
  Address: `https://burgos0.github.io/pokemon-sniper/backend.html`.

"Back end" means off camera, not secret: both files are public on the site.
To move a section between the pages, edit `render_live` in
`scripts/build_dashboard.py`.

## Deal scanner (off for now)

**Switched off on 2026-12-24.** The project is TCGplayer paper trading first,
eBay later. The code and tests are here, but nothing runs on a schedule and the
dashboard does not show a deals page. To switch it on: add the eBay secrets,
set `DEALS_ENABLED = True` in `sniper/config.py`, and follow the note at the top
of `.github/workflows/deals.yml`. When it is on, this is what it does.

A second job (`.github/workflows/deals.yml`, twice an hour) looks for real
listings priced under market. It only reads listings: it cannot bid, add to
cart or check out. You open the link and decide.

1. A daily step (`python -m scripts.export_watchlist`, to be added back to
   `daily.yml` when the scanner is switched on) writes `site/watchlist.json`:
   liquid cards only (priced
   almost every day, price moving often, no spike, copies really for sale
   near market).
2. `python -m scripts.scan_deals` reads eBay's newest fixed-price Pokémon
   singles (Browse API) and searches Shopify stores (Shop MCP) for a rotating
   slice of the watchlist.
3. A listing must name the card's collector number and full name, and must
   not be graded, foreign, played, a stamped variant or a lot.
4. A deal must still pay after 10% sales tax on the buy and 13% fees plus
   $1.50 on the sale. Anything under 45% of market is flagged as suspicious
   instead.
5. Each deal goes to Discord (if `DISCORD_WEBHOOK_URL` is set) and to
   `deals.html`, with the maths and a link to the listing.
6. Every deal is paper-bought from a pretend $1,000 and paper-sold 14 days
   later at that day's market price minus fees, tracked against buying and
   holding the 20 priciest watchlist cards.

Repository secrets: `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` (production keys
from developer.ebay.com), and optionally `DISCORD_WEBHOOK_URL` and `EBAY_ZIP`.
Shopify needs no key.

To strike a paper trade that was not real (wrong card, rough copy, already
sold), add its ID from the deals page to `data/deal_voids.txt`, one per line.

Try it locally without saving or alerting:

```sh
python -m scripts.export_watchlist            # needs data/prices.db
python -m scripts.scan_deals --watchlist site/watchlist.json --dry-run
```

Every number above lives in `sniper/config.py`.
