"""Every tunable number for Project SNIPER lives here."""

# --- TCGCSV feed -----------------------------------------------------------
CATEGORY_ID = 3  # Pokémon (English) on TCGplayer/TCGCSV
BASE_API = "https://tcgcsv.com/tcgplayer"
ARCHIVE_URL_TEMPLATE = "https://tcgcsv.com/archive/tcgplayer/prices-{date}.ppmd.7z"
# When TCGCSV last refreshed its data (one ISO timestamp, ~20:00 UTC daily).
# Live fetches are dated by this, not by the clock: a fetch at 04:02 UTC on
# 2026-11-21 returned exactly the 2026-11-20 archive's prices.
LAST_UPDATED_URL = "https://tcgcsv.com/last-updated.txt"
USER_AGENT = "PokemonSniper/1.0 (paper-trading bot; github.com/Burgos0/pokemon-sniper)"
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 1
RATE_LIMIT_RETRY_DELAY = 5
TCGCSV_REQUEST_INTERVAL = 0.75  # seconds between live API requests
MAX_REQUEST_DELAY = 8.0

# --- Paths -----------------------------------------------------------------
PRICES_DB_PATH = "data/prices.db"
ARCHIVE_CACHE_DIR = "data/archive_cache"  # git-ignored; every archive kept here

# --- Storage ---------------------------------------------------------------
# Only price rows with market_price >= this are stored (per row, per day, so
# no lookahead). Storing every Pokémon row would make prices.db ~3-4 GB, too
# big for the daily snapshot cycle; this keeps it ~0.6 GB. It is 25% of the
# tradeable floor, so every row the trading rules can look at is kept. The
# raw archives stay in ARCHIVE_CACHE_DIR, so this can be lowered later by
# reloading from the cache with no re-downloads.
STORE_MIN_MARKET_PRICE = 5.00

# --- Daily row-count floors ------------------------------------------------
# Validated against ALL category-3 rows in the source (before the storage
# floor). The first live fetch (observation date 2026-11-21 UTC) returned
# 45,809 rows across 222 sets; this is 85% of that.
MIN_EXPECTED_DAILY_ROWS = 38_937
# Backfill uses a date-aware floor: 85% of the expected count, linearly
# interpolated between these observed archive counts.
BACKFILL_ROW_ANCHORS = (
    ("2024-02-08", 37_234),
    ("2025-05-01", 40_834),
    ("2026-11-19", 45_793),
)
BACKFILL_FLOOR_RATIO = 0.85

# --- Backfill --------------------------------------------------------------
BACKFILL_START_DATE = "2024-02-08"  # first date TCGCSV's FAQ documents
# Seconds between archive downloads. 3s triggered HTTP 429 after ~66
# downloads on 2026-11-20, so this is deliberately slow (~3 h for 1,000 days).
ARCHIVE_DOWNLOAD_INTERVAL = 10.0
# On HTTP 429: wait Retry-After if given, else back off from the first value,
# doubling up to the cap, then retry the same date. Stop the run after this
# many rate limits in a row.
RATE_LIMIT_BACKOFF_START = 120.0
RATE_LIMIT_BACKOFF_MAX = 1800.0
RATE_LIMIT_MAX_CONSECUTIVE = 6
# A 404 for a date older than this many days is recorded as missing and not
# re-requested unless --retry-missing is passed. Newer dates may simply not
# be published yet.
ARCHIVE_MISSING_GRACE_DAYS = 3

# --- Spike confirmation (copied from the Yu-Gi-Oh detect_spike) ------------
SPIKE_LATEST_VS_MEDIAN_MAX = 1.5  # latest raw > 1.5x recent 3-day median = spike
SPIKE_ELEVATED_RATIO = 1.10       # "elevated" = >= 10% above baseline
REVERSION_TOLERANCE = 1.10        # latest price within +10% of baseline = move already reverted
FLOOR_RISE_MIN = 1.15             # cheapest listing must rise >=15%...
FLOOR_SUPPORT_RATIO = 0.80        # ...or already sit within 20% of the new market price
MIN_PRICE_CHANGES = 2             # market price must move on 2+ separate days (not one sale)
MAX_LISTING_TO_MARKET = 2.0       # cheapest listing > 2x market = thin market, price is stale/erratic

# --- Paper trading (milestone 4) -------------------------------------------
VERSION = "2.1"   # 2.1 (2026-12-26): holds up to 30 cards, 10 before. Same account as 2.0.
# Each version trades its own account with a fresh bankroll. Older accounts
# stay in the ledger untouched, so their record is never rewritten.
LIVE_ACCOUNT = "live_v2"
# (account, version, why it was retired), oldest first.
RETIRED_ACCOUNTS = (
    ("live", "1.0", "Bought cards whose cheapest listing was far from the market price."),
)
SNIPER_DB_PATH = "data/sniper.db"      # live ledger
BACKTEST_DB_PATH = "data/backtest.db"  # backtest ledgers; never the live one
STARTING_BANKROLL = 1000.00
MAX_POSITION_FRACTION = 0.20  # of the starting bankroll per position ($200)
# 30 since version 2.1 (10 before). With $1,000 the bot runs out of cash at
# about 30 cards, so above this the limit no longer binds. Over 20 rolling
# one-year backtests, 30 beat holding in 17 (10: 16) with a median lead of
# 29.7 points (10: 16.8) and about 4% of the cash idle (10: 18%).
MAX_OPEN_POSITIONS = 30
MAX_POSITIONS_PER_SET = 2
# One copy per card. A "card" is a (product_id, printing) identity, the same
# identity used everywhere else, so a Holofoil and a Reverse Holofoil of one
# product are two cards.

# --- Calendar windows ------------------------------------------------------
# A window of N calendar days is valid only if prices exist on at least this
# share of its days (rounded up). A rule with an invalid window does not fire.
WINDOW_MIN_COVERAGE = 0.80
# Valuation only (open positions and benchmark): holdings are valued at their
# last known market price; one older than this many days is flagged stale.
# Thin cards can go weeks without a price, so stale is never valued at $0.
VALUATION_CARRY_DAYS = 7

# --- Universe --------------------------------------------------------------
UNIVERSE_MIN_PRICE = 20.00
UNIVERSE_MAX_PRICE = 200.00
UNIVERSE_MIN_SET_AGE_DAYS = 90
UNIVERSE_RECENT_DAYS = 12        # priced on at least...
UNIVERSE_RECENT_MIN_PRICED = 9   # ...9 of the last 12 days (the owner's rule, not 80%)
UNIVERSE_CHANGE_DAYS = 30        # market price changed on at least...
UNIVERSE_MIN_CHANGES = 2         # ...2 days in the last 30
# v2.0, the clean-market rule: the cheapest listing must sit within 85%..110%
# of the market price. Far below it, the listings are played copies and the
# market price is not what a copy costs. Far above it, nothing is for sale at
# the market price. A card with no listing price is not tradeable.
# v1 had no such rule: 16 of its 18 live buys broke it, and it lost 54.5%.
UNIVERSE_LOW_MIN_RATIO = 0.85
UNIVERSE_LOW_MAX_RATIO = 1.10

# --- Rule B: sealed lead ---------------------------------------------------
B_BOX_LOOKBACK_DAYS = 30
B_BOX_MIN_RISE = 0.10
B_TOP_SINGLES = 5
B_MEDIAN_DAYS = 3          # 3-day median of the single...
B_MEDIAN_OFFSET_DAYS = 7   # ...above its 3-day median from 7 days earlier
# Box choice per set: sealed products with live metadata whose name contains
# the first phrase and none of the exclusions; else the fallback. Shortest
# name wins (so "X Booster Box" beats "X Half Booster Box"), then lowest
# product_id. "Code Card" products are digital codes, not boxes.
B_BOX_NAME = "Booster Box"
B_BOX_EXCLUDE = ("Case", "Code Card")
B_FALLBACK_NAME = "Elite Trainer Box"
B_FALLBACK_EXCLUDE = ("Pokemon Center", "Pokémon Center", "Code Card")

# --- Rule C: bottoming -----------------------------------------------------
C_HIGH_DAYS = 60          # market price is >= 20% below its 60-day high...
C_MIN_DRAWDOWN = 0.20
C_FLAT_DAYS = 14          # ...stayed within +/-5% of its median for 14 days...
C_FLAT_BAND = 0.05
C_RISE_DAYS = 3           # ...then rose >= 5% over the next 3 days
C_MIN_RISE = 0.05
# v2.0: ...but not to more than 1.5x the flat price. A bigger jump in 3 days
# is one odd sale, not a turn: v1 and the filter-only v2 kept buying these
# (a $71 card "at" $150) and selling them ~48% lower. Same limit the spike
# check above uses.
C_MAX_JUMP = SPIKE_LATEST_VS_MEDIAN_MAX

# When signals exceed cash or slots: B, then C, then higher market price.
# Rule A (floor squeeze) was removed on 2026-11-22: it only "won" by buying at
# a market price below every listing, which no real buyer could get.
RULE_PRIORITY = ("B", "C")

# --- Exits -----------------------------------------------------------------
# v2.0 sells to make room, not to lock in a profit. Three rules, first to hit:
#   1. winner rolls over: once up 20%, sell on a 10% fall from its peak
#   2. loser: sell at -20% (in the backtest, stopped cards kept falling)
#   3. timer: sell after 60 days, so the slot goes to a fresh signal
# v1 also sold anything at +40% and held for 90 days. Chosen from a search of
# 2,275 combinations scored against buy-and-hold in 2024, 2025 and 2026
# separately and over 20 rolling 12-month windows (see SNIPER_V2 notes). The
# one finding that held for every year and start date: selling sooner than 90
# days beats holding longer. Paper only: every sale here is free, and real
# selling fees would punish this much trading.
TAKE_PROFIT = None      # None = no fixed take-profit (v1: 0.40)
TRAIL_ACTIVATE = 0.20   # once the peak is +20% over the buy price...
TRAIL_DROP = 0.10       # ...sell if the price falls 10% from the peak (v1: 0.15)
HARD_STOP = -0.20
TIME_STOP_DAYS = 60     # v1: 90

# --- Benchmark -------------------------------------------------------------
BENCHMARK_SIZE = 20  # equal-weight, fractional shares, never traded

# --- Backtest (milestone 5) ------------------------------------------------
# Trading starts this many days into the price history, so the longest rule
# window (60 days) can be valid on the first trading day.
BACKTEST_WARMUP_DAYS = 60
# Backtest only: the share of each sale price lost to selling fees. A sale pays
# out price x (1 - SELL_FEE_RATE); buys are unchanged. At the end of a window
# the bot's unsold cards and the holding benchmark are both valued as if sold
# at this fee, so the comparison is fair. 0 = free sales (the live rules and
# the frozen backtest). The live trading step never uses it.
SELL_FEE_RATE = 0.0
# The rolling windows: this many 12-month windows, starting on the first
# trading day and then on the same day of each following month.
BACKTEST_ROLLING_WINDOWS = 20

# --- Dashboard (milestone 6) -----------------------------------------------
SITE_DIR = "site"
# Backtest results for the frozen rules, committed so the daily build can show
# them without re-running the backtest.
BACKTEST_FROZEN_PATH = "data/backtest_frozen.json"
REPO_URL = "https://github.com/Burgos0/pokemon-sniper"
TCGPLAYER_PRODUCT_URL = "https://www.tcgplayer.com/product/{product_id}"
# A card's picture on TCGplayer's image server (200 px wide). The dashboard
# links to it; nothing is copied into this repo.
CARD_IMAGE_URL = "https://tcgplayer-cdn.tcgplayer.com/product/{product_id}_200w.jpg"
# The same picture, larger (446 x 620), shown when a picture in the Inventory is clicked.
CARD_IMAGE_LARGE_URL = "https://tcgplayer-cdn.tcgplayer.com/product/{product_id}_in_1000x1000.jpg"

# ===========================================================================
# Deal scanner (sniper/deals/): real listings priced under market.
# It never buys anything. It finds listings, explains them, and paper-trades
# them; a human opens the listing and decides.
# ===========================================================================
# Off for now: TCGplayer paper trading first, eBay later. While this is False
# the dashboard does not build or link the deals page, and the scan workflow
# has no schedule (see .github/workflows/deals.yml for how to switch it on).
DEALS_ENABLED = False
SITE_URL = "https://burgos0.github.io/pokemon-sniper"
# The name shown at the top of both pages and in the browser tab.
SITE_TITLE = "Project S.N.I.P.E.R"

# Dashboard: with fewer live days than this, the bot's and the benchmark's
# daily values are shown as a table. A line graph of a handful of points says
# nothing. From this many days on the equity graph is drawn instead.
EQUITY_GRAPH_MIN_DAYS = 14
WATCHLIST_FILE = "watchlist.json"   # built daily into the site, fetched by the scanner
DEALS_STATE_PATH = "site/deals.json"  # scanner state + what the deals page shows
DEFAULT_BRANCH = "main"

# --- Watchlist: liquid cards only (the thin-card trap is what sank rule C) ---
WATCH_MIN_PRICE = 25.00
WATCH_MAX_PRICE = 400.00
WATCH_WINDOW_DAYS = 30
WATCH_MIN_PRICED_DAYS = 25    # priced on at least 25 of the last 30 days
WATCH_MIN_CHANGE_DAYS = 8     # market price moved on 8+ of them (it only moves on sales)
WATCH_MAX_RANGE = 1.60        # 30-day max / min market price (no spikes)
# Cheapest TCGplayer listing must sit within 60%..115% of market. Above that,
# nothing is really for sale at the market price. Far below it, played copies
# sell for much less than near-mint ones, and an eBay title rarely says which
# it is, so a "bargain" there is usually just a played copy.
WATCH_LOW_MIN_RATIO = 0.60
WATCH_LOW_MAX_RATIO = 1.15
WATCH_MAX_CARDS = 1500
# Sibling printings (same product, other finish) are listed so a cheap
# Reverse Holofoil is never mistaken for an underpriced Holofoil.

# --- eBay Browse API (official search API; application token) ---------------
EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SCOPE = "https://api.ebay.com/oauth/api_scope"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
EBAY_MARKETPLACE = "EBAY_US"
EBAY_CATEGORY_ID = "183454"   # Collectible Card Games > CCG Individual Cards
EBAY_QUERY = "pokemon"
EBAY_CONDITION_IDS = ("4000",)  # trading cards: 4000 = Ungraded, 2750 = Graded
EBAY_PAGE_SIZE = 200            # API maximum
EBAY_MAX_PAGES = 5              # newest 1,000 listings per scan at most
EBAY_FIRST_RUN_PAGES = 1
# Default quota is 5,000 Browse calls/day. 48 scans x 5 pages = 240.
EBAY_MIN_FEEDBACK_PCT = 98.0
EBAY_MIN_FEEDBACK_SCORE = 25

# --- Shopify (Shop MCP catalog search; no API key) ---------------------------
SHOP_MCP_URL = "https://mcp.shop.com/"
SHOP_MCP_PROTOCOL = "2026-07-28"
SHOP_CLIENT_NAME = "pokemon-sniper"
SHOP_CLIENT_VERSION = "1.0.0"
SHOP_QUERIES_PER_SCAN = 20     # watchlist cards searched per scan, rotating
SHOP_RESULTS_PER_QUERY = 10
SHOP_REQUEST_INTERVAL = 1.0    # seconds between searches
# Shopify asks that prices shown to a shopper be under 10 minutes old, so the
# deals page hides a Shopify price once it is older than this.
SHOP_PRICE_FRESH_MINUTES = 10

# --- Deal maths --------------------------------------------------------------
DEAL_SELL_FEE_RATE = 0.13      # marketplace + payment fees when you resell
DEAL_SELL_FIXED_COST = 1.50    # supplies/postage you eat per sale
DEAL_BUY_TAX_RATE = 0.10       # sales tax added at checkout; 0 with a resale certificate
DEAL_UNKNOWN_SHIPPING = 5.00   # assumed when a listing does not state shipping
DEAL_MIN_PROFIT = 5.00         # dollars, after every cost above
DEAL_MIN_ROI = 0.15            # profit / all-in cost
# All-in cost under this share of market is more likely the wrong card, a bad
# copy or a scam than a bargain: shown as "suspicious", never paper-bought.
DEAL_TOO_CHEAP_RATIO = 0.45
DEAL_SIBLING_BAND = 0.30       # price within 30% of a cheaper printing = probably that printing
# A real card shop prices off TCGplayer, so half of market there is not a
# bargain. First live scan (2026-12-24): every Shopify result under 50% of
# market was a display case, a proxy, a clone storefront or a foreign card.
SHOP_TOO_CHEAP_RATIO = 0.65
# Stores on these country domains ship from abroad and often list non-English cards.
SHOP_SKIP_TLDS = ("de", "se", "uk", "fr", "es", "it", "nl", "be", "at", "ch", "dk", "no", "fi",
                  "pl", "pt", "ie", "au", "nz", "jp", "kr", "cn", "hk", "tw", "sg", "ca", "mx",
                  "br")

# --- State kept in deals.json -------------------------------------------------
DEALS_KEEP_HOURS = 24          # listings older than this drop off the page
DEALS_MAX_LISTED = 60
DEALS_SEEN_MAX = 1500          # listing IDs remembered so nothing alerts twice
DEALS_HEARTBEAT_HOURS = 6      # rewrite the file at least this often with no news

# --- Paper ledger for deals ---------------------------------------------------
DEAL_BANKROLL = 1000.00
DEAL_MAX_OPEN = 15
DEAL_HOLD_DAYS = 14            # days to receive, list and sell a card
DEAL_BENCHMARK_SIZE = 20       # buy-and-hold: the 20 priciest watchlist cards
# Verdict shown on the page: real money is not worth discussing before this.
DEAL_READY_MIN_CLOSED = 30
