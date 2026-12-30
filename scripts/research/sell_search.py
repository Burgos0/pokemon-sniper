"""Sell-rule search with a selling fee (research only; never used by live trading).

Buy signals do not depend on the sell rules, so they are computed once per day
(rules.compute_signals, exactly what the backtest feeds the engine) and cached.
`simulate` is a line-by-line copy of engine.run_step's trading logic in plain
Python, so one sell rule over one window takes milliseconds. Before using it,
`validate` checks it against the real engine's backtest ledgers.

Run from the repo root (results and caches go to data/research/, git-ignored):
  python scripts/research/sell_search.py signals          # compute + cache signals
  python scripts/backtest.py --rolling --sell-fee 0.10 --ledger-db data/research/bt_fee10.db
  python scripts/research/sell_search.py validate data/research/bt_fee10.db 0.10
  python scripts/research/sell_search.py search           # the grid at 0% and 10%
  python scripts/research/analyze.py > scripts/research/analysis.md
"""
import itertools
import json
import multiprocessing as mp
import os
import pickle
import sqlite3
import statistics
import sys
import time
from datetime import date

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
os.chdir(REPO)  # config paths (data/prices.db) are relative to the repo root
import numpy as np  # noqa: E402

from scripts import backtest  # noqa: E402
from sniper import config, panel as panel_mod, rules  # noqa: E402

OUT_DIR = os.path.join(REPO, "data", "research")
os.makedirs(OUT_DIR, exist_ok=True)
CACHE = os.path.join(OUT_DIR, "signals.pkl")
EPS = 1e-9

# --- data ---------------------------------------------------------------------

_G = {}


def _load_panel():
    prices_db = config.PRICES_DB_PATH
    data_start, end = backtest.fetch_range(prices_db)
    meta = panel_mod.Metadata.load(prices_db)
    boxes = rules.choose_boxes(meta)
    panel = panel_mod.load_panel(prices_db, end, data_start,
                                 product_ids=[b["product_id"] for b in boxes.values()])
    ctx = rules.build_context(panel, meta)
    return data_start, end, meta, panel, ctx


def _signals_for(day):
    panel, ctx = _G["panel"], _G["ctx"]
    view = panel.upto(day)
    if not view.fetched[-1]:
        return day, None
    out = []
    for s in rules.compute_signals(view, ctx):
        j = view.col[(s.product_id, s.printing)]
        out.append((j, rules.buy_price(view.market[-1, j], view.low[-1, j]),
                    float(view.market[-1, j]), int(ctx.group[j]), s.rule))
    return day, out


def build_cache():
    t0 = time.time()
    data_start, end, meta, panel, ctx = _load_panel()
    windows = all_windows(data_start, end)
    first_day = min(f for f, _ in windows.values())
    days = panel_mod.calendar_days(first_day, end)
    _G.update(panel=panel, ctx=ctx)
    with mp.get_context("fork").Pool(8) as pool:
        sig = dict(pool.map(_signals_for, days, chunksize=8))
    # Benchmark: set up on a window's first fetch day that has picks (engine logic).
    bench = {}
    for name, (first, last) in windows.items():
        for day in panel_mod.calendar_days(first, last):
            view = panel.upto(day)
            if not view.fetched[-1]:
                continue
            picks = rules.benchmark_picks(view, ctx)
            if picks:
                each = config.STARTING_BANKROLL / len(picks)
                bench[name] = (day, [(j, each / rules.buy_price(view.market[-1, j], view.low[-1, j]))
                                     for j in picks])
                break
    t = {d: i for i, d in enumerate(panel.dates)}
    data = {"dates": panel.dates, "market": panel.market, "fetched": panel.fetched,
            "signals": {t[d]: v for d, v in sig.items() if v is not None},
            "bench": {n: (t[d], h) for n, (d, h) in bench.items()},
            "windows": {n: (t[f], t[l]) for n, (f, l) in windows.items()},
            "window_dates": windows}
    with open(CACHE, "wb") as f:
        pickle.dump(data, f)
    print(f"cached {len(data['signals'])} signal days, {len(bench)} benchmarks "
          f"in {time.time() - t0:.0f}s")


def all_windows(data_start, end):
    w = backtest.build_windows(data_start, end)
    w.update(backtest.rolling_windows(data_start, end))
    return w


# --- the simulator (mirrors engine.run_step) ----------------------------------

def exit_reason(r, peak_r, drawdown, held, p):
    tp, trail, hs, timer = p
    if tp is not None and r >= tp - EPS:
        return True
    if hs is not None and r <= hs + EPS:
        return True
    if trail is not None and peak_r >= trail[0] - EPS and drawdown <= -trail[1] + EPS:
        return True
    if timer is not None and held >= timer:
        return True
    return False


def simulate(D, window, p, fee):
    market, fetched, signals = D["market"], D["fetched"], D["signals"]
    t0, t1 = D["windows"][window]
    b_day, b_hold = D["bench"][window]
    start_cash = config.STARTING_BANKROLL
    max_pos = start_cash * config.MAX_POSITION_FRACTION
    cash = start_cash
    pos = {}      # j -> [buy_t, buy_price, peak, last_price, gid]
    bench_last = None
    sells = []
    totals, cash_share = [], []
    for t in range(t0, t1 + 1):
        if fetched[t]:
            row = market[t]
            for q in pos.values():
                v = row[q[5]]
                if v == v:
                    q[3] = v
            if bench_last is None and t >= b_day:
                bench_last = {j: (sh, float(row[j])) for j, sh in b_hold}
            elif bench_last is not None:
                for j, (sh, last) in bench_last.items():
                    v = row[j]
                    if v == v:
                        bench_last[j] = (sh, float(v))
            sold_today = set()
            for j in sorted(pos):
                q = pos[j]
                price = row[j]
                if price != price:
                    continue
                price = float(price)
                peak = max(q[2], price)
                buy = q[1]
                if exit_reason(price / buy - 1, peak / buy - 1, price / peak - 1, t - q[0], p):
                    proceeds = price * (1 - fee)
                    cash += proceeds
                    sells.append(proceeds / buy - 1)
                    del pos[j]
                    sold_today.add(j)
                else:
                    q[2] = peak
            per_set = {}
            for q in pos.values():
                per_set[q[4]] = per_set.get(q[4], 0) + 1
            bought = set()
            for j, price, mkt, gid, _ in signals.get(t, ()):
                if j in bought or j in pos or j in sold_today:
                    continue
                if len(pos) >= config.MAX_OPEN_POSITIONS:
                    continue
                if per_set.get(gid, 0) >= config.MAX_POSITIONS_PER_SET:
                    continue
                if price > max_pos or price > cash:
                    continue
                cash -= price
                pos[j] = [t, price, mkt, mkt, gid, j]
                per_set[gid] = per_set.get(gid, 0) + 1
                bought.add(j)
        pv = sum(q[3] for q in pos.values())
        total = cash + pv
        totals.append(total)
        cash_share.append(cash / total if total > 0 else 0)
    bench_total = (sum(sh * last for sh, last in bench_last.values())
                   if bench_last is not None else start_cash)
    peak, worst = totals[0], 0.0
    for v in totals:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    bot_fee = cash + pv * (1 - fee)
    bench_fee = bench_total * (1 - fee)
    days = t1 - t0 + 1
    return {"bot": bot_fee / start_cash - 1, "hold": bench_fee / start_cash - 1,
            "hold_unsold": bench_total / start_cash - 1,
            "lead": (bot_fee - bench_fee) / start_cash,
            "bot_end": bot_fee, "bench_end": bench_fee,
            "sells": len(sells), "sells_per_year": len(sells) * 365 / days,
            "avg_sell": statistics.mean(sells) if sells else None,
            "max_dd": worst, "idle": statistics.mean(cash_share), "open_end": len(pos)}


# --- grid -----------------------------------------------------------------------

TPS = [None, 0.40, 0.60, 1.00]
TRAILS = [None] + [(a, d) for a in (0.20, 0.30, 0.50) for d in (0.10, 0.15, 0.20, 0.25)]
HSS = [None, -0.20, -0.30]
TIMERS = [30, 60, 90, 120, 180, 365, None]
CURRENT = (config.TAKE_PROFIT, (config.TRAIL_ACTIVATE, config.TRAIL_DROP),
           config.HARD_STOP, config.TIME_STOP_DAYS)
GRID = list(itertools.product(TPS, TRAILS, HSS, TIMERS))
assert CURRENT in GRID


def label(p):
    tp, trail, hs, timer = p
    if p == (None, None, None, None):
        return "never sell"
    parts = ["TP " + ("none" if tp is None else f"+{tp:.0%}"),
             "trail " + ("none" if trail is None else f"+{trail[0]:.0%}/-{trail[1]:.0%}"),
             "stop " + ("none" if hs is None else f"{hs:.0%}"),
             "timer " + ("none" if timer is None else f"{timer}d")]
    return ", ".join(parts)


def _run_combo(args):
    p, fee = args
    D = _G["D"]
    return p, {w: simulate(D, w, p, fee) for w in D["windows"]}


def run_grid(D, combos, fee):
    _G["D"] = D
    with mp.get_context("fork").Pool(8) as pool:
        return dict(pool.map(_run_combo, [(p, fee) for p in combos], chunksize=4))


def load():
    with open(CACHE, "rb") as f:
        return pickle.load(f)


def validate(ledger_db, fee):
    D = load()
    rep = backtest.build_report(ledger_db, D["window_dates"], sell_fee=fee)["windows"]
    worst = 0.0
    for w in D["windows"]:
        s = simulate(D, w, CURRENT, fee)
        e = rep[w]
        diffs = (abs(s["bot_end"] - e["bot_end_after_fee"]),
                 abs(s["bench_end"] - e["benchmark_end_after_fee"]),
                 abs(s["sells"] - e["sells"]),
                 abs(s["max_dd"] - e["bot_max_drawdown"]),
                 abs(s["idle"] - e["idle_cash_share"]))
        worst = max(worst, max(diffs))
        if max(diffs) > 1e-6:
            print("MISMATCH", w, diffs)
    print(f"validated {len(D['windows'])} windows at fee {fee}: largest difference {worst:.2e}")


def search():
    D = load()
    out = {}
    for fee in (0.0, 0.10):
        t0 = time.time()
        out[fee] = run_grid(D, GRID, fee)
        print(f"grid at {fee:.0%}: {len(GRID)} combos in {time.time() - t0:.0f}s")
    with open(os.path.join(OUT_DIR, "grid.pkl"), "wb") as f:
        pickle.dump(out, f)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "signals":
        build_cache()
    elif cmd == "validate":
        validate(sys.argv[2], float(sys.argv[3]))
    elif cmd == "search":
        search()
