"""Is a matched listing a deal once every cost is counted? And why.

All-in cost = price + shipping + sales tax.
What you keep = market price x (1 - selling fees) - fixed cost per sale.
A deal must clear a dollar profit and a return on cost. Something far too
cheap is treated as a warning, not a win.
"""
from sniper import config


def economics(price, shipping, market):
    shipping_known = shipping is not None
    ship = shipping if shipping_known else config.DEAL_UNKNOWN_SHIPPING
    tax = round((price + ship) * config.DEAL_BUY_TAX_RATE, 2)
    cost = round(price + ship + tax, 2)
    net_sale = round(market * (1 - config.DEAL_SELL_FEE_RATE) - config.DEAL_SELL_FIXED_COST, 2)
    profit = round(net_sale - cost, 2)
    return {"price": price, "shipping": ship, "shipping_known": shipping_known, "tax": tax,
            "cost": cost, "market": market, "net_sale": net_sale, "profit": profit,
            "roi": round(profit / cost, 4) if cost > 0 else 0.0,
            "discount": round(1 - cost / market, 4) if market > 0 else 0.0}


def net_sale_value(market):
    """What one copy is worth to you sold at `market` today, never below zero."""
    return max(0.0, round(market * (1 - config.DEAL_SELL_FEE_RATE)
                          - config.DEAL_SELL_FIXED_COST, 2))


def evaluate(listing, card, as_of=None, found_at=None):
    """
    Return (deal, None) with deal["status"] "deal" or "suspicious", or
    (None, reason) when the listing is not worth showing.
    """
    if listing["source"] == "ebay":
        pct, score = listing.get("feedback_pct"), listing.get("feedback_score")
        if pct is None or score is None or pct < config.EBAY_MIN_FEEDBACK_PCT \
                or score < config.EBAY_MIN_FEEDBACK_SCORE:
            return None, "seller feedback too low or unknown"
    e = economics(listing["price"], listing["shipping"], card["market"])
    if e["profit"] < config.DEAL_MIN_PROFIT or e["roi"] < config.DEAL_MIN_ROI:
        return None, "not enough profit after fees"

    flags = []
    status = "deal"
    floor = (config.SHOP_TOO_CHEAP_RATIO if listing["source"] == "shopify"
             else config.DEAL_TOO_CHEAP_RATIO)
    if e["cost"] < card["market"] * floor:
        status = "suspicious"
        flags.append(f"All-in cost is under {floor:.0%} of market: "
                     "more likely the wrong card, a rough copy or a scam than a bargain.")
    for sib in card.get("siblings") or []:
        if sib["market"] < card["market"] * 0.8 and \
                abs(listing["price"] - sib["market"]) <= sib["market"] * config.DEAL_SIBLING_BAND:
            status = "suspicious"
            flags.append(f"Priced like the {sib['printing']} printing "
                         f"(${sib['market']:,.2f}), not the {card['printing']}.")
            break
    if not e["shipping_known"]:
        flags.append(f"Shipping not stated; ${config.DEAL_UNKNOWN_SHIPPING:,.2f} assumed.")
    if listing.get("best_offer"):
        flags.append("Accepts offers: you may get it for less.")

    deal = {
        "id": listing["id"], "source": listing["source"], "status": status,
        "found_at": found_at, "listed_at": listing.get("created"),
        "title": listing["title"], "url": listing["url"], "image": listing.get("image"),
        "store": listing.get("store"),
        "feedback_pct": listing.get("feedback_pct"), "feedback_score": listing.get("feedback_score"),
        "card": {k: card.get(k) for k in ("product_id", "printing", "name", "set", "number")},
        "market_as_of": as_of, "flags": flags, **e,
    }
    deal["reasoning"] = reasoning(deal)
    return deal, None


def signed_money(x):
    return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}"


def reasoning(d):
    parts = [f"${d['price']:,.2f}"]
    parts.append(f"${d['shipping']:,.2f} shipping" + ("" if d["shipping_known"] else " (assumed)"))
    if d["tax"]:
        parts.append(f"${d['tax']:,.2f} tax")
    lines = [
        f"{' + '.join(parts)} = ${d['cost']:,.2f} all-in.",
        f"TCGplayer market for the {d['card']['printing']} is ${d['market']:,.2f}"
        + (f" ({d['market_as_of']})" if d.get("market_as_of") else "")
        + f", so this is {d['discount']:.0%} under.",
        f"Resold at market you keep ${d['net_sale']:,.2f} after {config.DEAL_SELL_FEE_RATE:.0%} "
        f"fees and ${config.DEAL_SELL_FIXED_COST:,.2f} costs: {signed_money(d['profit'])}, "
        f"a {d['roi']:.0%} return.",
    ]
    if d.get("feedback_pct") is not None:
        lines.append(f"Seller feedback {d['feedback_pct']:.1f}% on {d['feedback_score']:,} ratings.")
    elif d.get("store"):
        lines.append(f"Sold by {d['store']}.")
    lines.append("Before you buy: check the photos show this exact printing in near-mint shape.")
    return " ".join(lines)
