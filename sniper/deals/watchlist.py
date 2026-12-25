"""Build the watchlist: liquid cards worth hunting, with today's market price.

Liquid means the price is there almost every day, moves often (TCGplayer's
market price only moves when copies sell), has not spiked, and the cheapest
TCGplayer listing sits near it. Thin cards are left out on purpose: their
"market price" is one old sale and their asking prices are fantasy.

Uses only sqlite3, so it runs anywhere prices.db does.
"""
import sqlite3
from contextlib import closing
from datetime import date, timedelta

from sniper import config


def _start(as_of, days):
    return (date.fromisoformat(as_of) - timedelta(days=days - 1)).isoformat()


def latest_fetch_date(conn):
    row = conn.execute(
        "SELECT MAX(date) FROM fetch_log WHERE status = 'ok'").fetchone()
    return row[0] if row else None


def build_watchlist(db_path, as_of=None):
    """Return {"as_of", "cards": [...]} for the latest fetched day (or `as_of`)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        as_of = as_of or latest_fetch_date(conn)
        if not as_of:
            return {"as_of": None, "cards": []}
        start = _start(as_of, config.WATCH_WINDOW_DAYS)

        stats = {}
        prev = {}
        for r in conn.execute(
                "SELECT product_id, printing, date, market_price FROM printing_prices "
                "WHERE date BETWEEN ? AND ? AND market_price IS NOT NULL "
                "ORDER BY product_id, printing, date", (start, as_of)):
            key = (r["product_id"], r["printing"])
            s = stats.setdefault(key, {"days": 0, "changes": 0, "min": r["market_price"],
                                       "max": r["market_price"]})
            s["days"] += 1
            s["min"] = min(s["min"], r["market_price"])
            s["max"] = max(s["max"], r["market_price"])
            if key in prev and prev[key] != r["market_price"]:
                s["changes"] += 1
            prev[key] = r["market_price"]

        today = conn.execute(
            "SELECT p.product_id, p.printing, p.market_price, p.low_price, r.name, "
            "r.card_number, r.rarity, r.is_sealed, g.name AS set_name "
            "FROM printing_prices p JOIN products r ON r.product_id = p.product_id "
            "LEFT JOIN groups g ON g.group_id = r.group_id WHERE p.date = ?", (as_of,)).fetchall()

    siblings = {}
    for r in today:
        siblings.setdefault(r["product_id"], []).append(
            {"printing": r["printing"], "market": round(r["market_price"], 2)})

    cards = []
    for r in today:
        market, low = r["market_price"], r["low_price"]
        s = stats.get((r["product_id"], r["printing"]))
        if r["is_sealed"] or not r["card_number"] or s is None:
            continue
        if not (config.WATCH_MIN_PRICE <= market <= config.WATCH_MAX_PRICE):
            continue
        if s["days"] < config.WATCH_MIN_PRICED_DAYS or s["changes"] < config.WATCH_MIN_CHANGE_DAYS:
            continue
        if s["max"] > s["min"] * config.WATCH_MAX_RANGE:
            continue
        if low is None or not (market * config.WATCH_LOW_MIN_RATIO <= low
                               <= market * config.WATCH_LOW_MAX_RATIO):
            continue
        cards.append({
            "product_id": r["product_id"], "printing": r["printing"], "name": r["name"],
            "set": r["set_name"], "number": r["card_number"], "rarity": r["rarity"],
            "market": round(market, 2), "low": round(low, 2), "change_days": s["changes"],
            "siblings": [x for x in siblings[r["product_id"]] if x["printing"] != r["printing"]],
        })
    # Most actively traded first; the cap drops the quietest cards.
    cards.sort(key=lambda c: (-c["change_days"], -c["market"], c["product_id"], c["printing"]))
    return {"as_of": as_of, "cards": cards[:config.WATCH_MAX_CARDS]}
