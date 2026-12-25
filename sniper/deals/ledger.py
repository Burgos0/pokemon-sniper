"""Paper ledger for deals: pretend to buy every deal, see if it beats holding.

- Starts with DEAL_BANKROLL in cash. Buys one copy of each new deal at its
  all-in cost (price + shipping + tax) while cash and slots allow.
- Sells each copy DEAL_HOLD_DAYS later at that day's market price, minus
  selling fees and the fixed cost per sale.
- Open copies are valued at what they would fetch today after those costs, so
  the total is always "what I would have if I sold everything now".
- Benchmark: the same bankroll split evenly across the priciest watchlist
  cards on day one, bought at market, never sold, valued at market with no
  costs taken off. That is a deliberately hard bar.

This assumes every alert was the right card in near-mint shape and that you
got there first. Real results will be worse; void the ones that were not real.
"""
from datetime import date, datetime, timezone

from sniper import config
from sniper.deals.score import net_sale_value


def _day(iso):
    return iso[:10]


def _key(product_id, printing):
    return f"{product_id}|{printing}"


def new_ledger():
    return {"start_date": None, "cash": config.DEAL_BANKROLL, "positions": [], "closed": [],
            "voided": [], "equity": [], "benchmark": None}


def _prices(watchlist):
    return {_key(c["product_id"], c["printing"]): c["market"] for c in watchlist["cards"]}


def _setup_benchmark(ledger, watchlist, today):
    picks = sorted(watchlist["cards"],
                   key=lambda c: (-c["market"], c["product_id"], c["printing"]))
    picks = picks[:config.DEAL_BENCHMARK_SIZE]
    if not picks:
        return
    each = config.DEAL_BANKROLL / len(picks)
    ledger["benchmark"] = {"start_date": today, "holdings": [
        {"product_id": c["product_id"], "printing": c["printing"], "name": c["name"],
         "entry": c["market"], "shares": each / c["market"], "last": c["market"]}
        for c in picks]}


def buy(ledger, deals):
    """Paper-buy new deals in the order given. Sets deal['paper'] on each."""
    held = {_key(p["product_id"], p["printing"]) for p in ledger["positions"]}
    for d in deals:
        key = _key(d["card"]["product_id"], d["card"]["printing"])
        if d["status"] != "deal":
            d["paper"] = "not bought: flagged suspicious"
        elif d["id"] in ledger["voided"]:
            d["paper"] = "not bought: voided"
        elif key in held:
            d["paper"] = "not bought: already holding this card"
        elif len(ledger["positions"]) >= config.DEAL_MAX_OPEN:
            d["paper"] = f"not bought: {config.DEAL_MAX_OPEN} copies already open"
        elif d["cost"] > ledger["cash"]:
            d["paper"] = "not bought: not enough paper cash"
        else:
            ledger["cash"] = round(ledger["cash"] - d["cost"], 2)
            held.add(key)
            ledger["positions"].append({
                "deal_id": d["id"], "source": d["source"], "url": d["url"],
                "product_id": d["card"]["product_id"], "printing": d["card"]["printing"],
                "name": d["card"]["name"], "set": d["card"]["set"],
                "bought_at": d["found_at"], "cost": d["cost"], "market_at_buy": d["market"],
                "last_market": d["market"], "last_market_date": d.get("market_as_of"),
            })
            d["paper"] = "bought"


def void(ledger, deal_ids):
    """Undo paper trades the owner says were not real (wrong card, gone, bad copy)."""
    wanted = {i for i in deal_ids if i and i not in ledger["voided"]}
    if not wanted:
        return 0
    undone = 0
    for p in [p for p in ledger["positions"] if p["deal_id"] in wanted]:
        ledger["positions"].remove(p)
        ledger["cash"] = round(ledger["cash"] + p["cost"], 2)
        undone += 1
    for t in [t for t in ledger["closed"] if t["deal_id"] in wanted]:
        ledger["closed"].remove(t)
        ledger["cash"] = round(ledger["cash"] + t["cost"] - t["proceeds"], 2)
        undone += 1
    ledger["voided"] = sorted(set(ledger["voided"]) | wanted)
    return undone


def mark(ledger, watchlist, now_iso):
    """Reprice everything, sell copies that have been held long enough, log the day."""
    today = _day(now_iso)
    if ledger["start_date"] is None:
        ledger["start_date"] = today
    prices = _prices(watchlist)
    as_of = watchlist.get("as_of")
    if ledger["benchmark"] is None:
        _setup_benchmark(ledger, watchlist, today)

    still_open = []
    for p in ledger["positions"]:
        price = prices.get(_key(p["product_id"], p["printing"]))
        if price is not None:
            p["last_market"], p["last_market_date"] = price, as_of
        held = (date.fromisoformat(today) - date.fromisoformat(_day(p["bought_at"]))).days
        if held >= config.DEAL_HOLD_DAYS:
            proceeds = net_sale_value(p["last_market"])
            ledger["cash"] = round(ledger["cash"] + proceeds, 2)
            ledger["closed"].append({
                "deal_id": p["deal_id"], "source": p["source"], "url": p["url"],
                "product_id": p["product_id"], "printing": p["printing"], "name": p["name"],
                "set": p["set"], "bought_at": p["bought_at"], "sold_at": now_iso,
                "cost": p["cost"], "market_at_buy": p["market_at_buy"],
                "market_at_sale": p["last_market"], "proceeds": proceeds,
                "profit": round(proceeds - p["cost"], 2),
                "return_pct": round(proceeds / p["cost"] - 1, 4), "hold_days": held,
            })
        else:
            still_open.append(p)
    ledger["positions"] = still_open

    bench = ledger["benchmark"]
    if bench:
        for h in bench["holdings"]:
            price = prices.get(_key(h["product_id"], h["printing"]))
            if price is not None:
                h["last"] = price

    s = summary(ledger)
    point = [today, s["total"], s["benchmark_total"]]
    if ledger["equity"] and ledger["equity"][-1][0] == today:
        ledger["equity"][-1] = point
    else:
        ledger["equity"].append(point)
    return s


def summary(ledger):
    open_value = round(sum(net_sale_value(p["last_market"]) for p in ledger["positions"]), 2)
    total = round(ledger["cash"] + open_value, 2)
    bench = ledger["benchmark"]
    bench_total = round(sum(h["shares"] * h["last"] for h in bench["holdings"]), 2) \
        if bench else config.DEAL_BANKROLL
    closed = ledger["closed"]
    wins = sum(t["profit"] > 0 for t in closed)
    bot_ret = total / config.DEAL_BANKROLL - 1
    bench_ret = bench_total / config.DEAL_BANKROLL - 1
    need = config.DEAL_READY_MIN_CLOSED
    if len(closed) < need:
        verdict = (f"Not proven yet: {len(closed)} of {need} paper trades closed. "
                   "Keep it on paper money.")
    elif bot_ret > bench_ret:
        verdict = (f"Ahead of buy-and-hold after fees ({bot_ret:+.1%} vs {bench_ret:+.1%}) over "
                   f"{len(closed)} closed paper trades. Check the voided count before trusting it.")
    else:
        verdict = (f"Behind buy-and-hold after fees ({bot_ret:+.1%} vs {bench_ret:+.1%}) over "
                   f"{len(closed)} closed paper trades. Not worth real money.")
    return {"cash": round(ledger["cash"], 2), "open_value": open_value, "total": total,
            "benchmark_total": bench_total, "return": round(bot_ret, 4),
            "benchmark_return": round(bench_ret, 4), "open": len(ledger["positions"]),
            "closed": len(closed), "wins": wins, "voided": len(ledger["voided"]),
            "realized_profit": round(sum(t["profit"] for t in closed), 2), "verdict": verdict}


def now_iso(now=None):
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
