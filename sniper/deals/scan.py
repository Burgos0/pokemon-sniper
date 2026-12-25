"""One scan: read new listings, match them to the watchlist, keep the deals.

`run_scan` is pure bookkeeping over a state dict (what lives in deals.json);
the clients that talk to eBay and Shopify are passed in, so it can be tested
without a network.
"""
import json
from datetime import datetime, timedelta

from sniper import config
from sniper.deals import ledger as ledger_mod
from sniper.deals.match import CardIndex, split_name
from sniper.deals.score import evaluate
from sniper.deals.sources import SourceError

OFF_EBAY = "off: add EBAY_CLIENT_ID and EBAY_CLIENT_SECRET"
OFF_SHOP = "off"


def new_state():
    return {"version": 1, "updated_at": None,
            "scan": {"ebay": {"status": "never run", "cursor": None},
                     "shopify": {"status": "never run", "offset": 0}},
            "deals": [], "seen": {}, "ledger": ledger_mod.new_ledger(), "summary": None}


def assumptions():
    return {"sell_fee_rate": config.DEAL_SELL_FEE_RATE,
            "sell_fixed_cost": config.DEAL_SELL_FIXED_COST,
            "buy_tax_rate": config.DEAL_BUY_TAX_RATE,
            "unknown_shipping": config.DEAL_UNKNOWN_SHIPPING,
            "min_profit": config.DEAL_MIN_PROFIT, "min_roi": config.DEAL_MIN_ROI,
            "hold_days": config.DEAL_HOLD_DAYS,
            "shop_price_fresh_minutes": config.SHOP_PRICE_FRESH_MINUTES}


def _parse(iso):
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")


def shop_query(card):
    core, _ = split_name(card["name"])
    return f"{' '.join(core)} {card['number']} pokemon card"


def shop_max_price(card):
    """The highest shelf price that could still clear the profit bar."""
    keep = card["market"] * (1 - config.DEAL_SELL_FEE_RATE) - config.DEAL_SELL_FIXED_COST
    return (keep - config.DEAL_MIN_PROFIT) / (1 + config.DEAL_BUY_TAX_RATE) \
        - config.DEAL_UNKNOWN_SHIPPING


def _read_ebay(state, ebay):
    scan = state["scan"]["ebay"]
    if ebay is None:
        scan.update(status=OFF_EBAY, fetched=0)
        return []
    try:
        listings, cursor = ebay.newest(scan.get("cursor"))
    except SourceError as exc:
        scan.update(status=f"error: {exc}", fetched=0)
        return []
    scan.update(status="ok", fetched=len(listings), cursor=cursor)
    if not listings and not scan.get("cursor"):
        scan["status"] = "ok, but eBay returned no listings: check the search filters"
    return listings


def _read_shop(state, shop, watchlist):
    scan = state["scan"]["shopify"]
    if shop is None:
        scan.update(status=OFF_SHOP, fetched=0)
        return []
    cards = sorted(watchlist["cards"],
                   key=lambda c: (-c["market"], c["product_id"], c["printing"]))
    if not cards:
        scan.update(status="ok", fetched=0)
        return []
    offset = scan.get("offset", 0) % len(cards)
    listings, done, status = [], 0, "ok"
    for i in range(min(config.SHOP_QUERIES_PER_SCAN, len(cards))):
        card = cards[(offset + i) % len(cards)]
        ceiling = shop_max_price(card)
        if ceiling > 0:
            if done:
                shop.sleep(config.SHOP_REQUEST_INTERVAL)
            try:
                listings += shop.search(shop_query(card), ceiling)
            except SourceError as exc:
                status = f"error: {exc}"
                break
        done += 1
    scan.update(status=status, fetched=len(listings), offset=(offset + done) % len(cards))
    return listings


def run_scan(state, watchlist, now_iso, ebay=None, shop=None, void_ids=()):
    """
    Advance `state` by one scan. Returns (new_deals, events) where events are
    plain-text notes about a source breaking or recovering.
    """
    before = {k: (state["scan"][k].get("status") or "") for k in ("ebay", "shopify")}
    index = CardIndex(watchlist["cards"])
    listings = _read_ebay(state, ebay) + _read_shop(state, shop, watchlist)

    new_deals, matched = [], 0
    for listing in listings:
        if listing["id"] in state["seen"]:
            continue
        card, _ = index.match(listing["title"])
        if card is None:
            continue
        matched += 1
        state["seen"][listing["id"]] = now_iso
        deal, _ = evaluate(listing, card, as_of=watchlist.get("as_of"), found_at=now_iso)
        if deal:
            new_deals.append(deal)
    new_deals.sort(key=lambda d: (-d["roi"], d["id"]))
    state["scan"]["matched"] = matched
    state["scan"]["watchlist_cards"] = len(index)
    state["scan"]["watchlist_as_of"] = watchlist.get("as_of")

    ledger = state["ledger"]
    ledger_mod.void(ledger, void_ids)
    ledger_mod.buy(ledger, new_deals)
    state["summary"] = ledger_mod.mark(ledger, watchlist, now_iso)
    state["assumptions"] = assumptions()

    cutoff = (_parse(now_iso) - timedelta(hours=config.DEALS_KEEP_HOURS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    kept = [d for d in state["deals"] if d["found_at"] >= cutoff and d["id"] not in ledger["voided"]]
    state["deals"] = (new_deals + kept)[:config.DEALS_MAX_LISTED]

    seen_cutoff = (_parse(now_iso) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = sorted(((t, i) for i, t in state["seen"].items() if t >= seen_cutoff), reverse=True)
    state["seen"] = {i: t for t, i in seen[:config.DEALS_SEEN_MAX]}

    events = []
    for name in ("ebay", "shopify"):
        was_bad = before[name].startswith("error")
        is_bad = state["scan"][name]["status"].startswith("error")
        if is_bad and not was_bad:
            events.append(f"Deal scanner: {name} stopped working. {state['scan'][name]['status']}")
        elif was_bad and not is_bad and state["scan"][name]["status"].startswith("ok"):
            events.append(f"Deal scanner: {name} is working again.")
    return new_deals, events


def fingerprint(state):
    """What must change for the file to be worth saving again."""
    return json.dumps({
        "deals": [(d["id"], d.get("paper")) for d in state["deals"]],
        "ledger": state["ledger"],
        "status": {k: state["scan"][k].get("status") for k in ("ebay", "shopify")},
    }, sort_keys=True)


def should_save(old_fingerprint, state, last_saved_iso, now_iso):
    if old_fingerprint != fingerprint(state) or not last_saved_iso:
        return True
    age = _parse(now_iso) - _parse(last_saved_iso)
    return age >= timedelta(hours=config.DEALS_HEARTBEAT_HOURS)
