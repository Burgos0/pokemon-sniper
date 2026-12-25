"""Send new deals to a Discord channel through a webhook (optional).

One message per batch, one embed per deal, each titled with the card and
linking straight to the listing: tap it on a phone to open the listing and
decide. Nothing here buys anything.
"""
from sniper import config
from sniper.deals.score import signed_money

MAX_EMBEDS = 10  # Discord's limit per message


def _clip(text, n):
    text = text or ""
    return text if len(text) <= n else text[:n - 1] + "…"


def deal_embed(d):
    where = "eBay" if d["source"] == "ebay" else (d.get("store") or "Shopify store")
    embed = {
        "title": _clip(f"{d['card']['name']} · {d['discount']:.0%} under · "
                       f"{signed_money(d['profit'])}", 256),
        "url": d["url"],
        "description": _clip(d["reasoning"], 2000),
        "fields": [
            {"name": "All-in", "value": f"${d['cost']:,.2f}", "inline": True},
            {"name": "Market", "value": f"${d['market']:,.2f}", "inline": True},
            {"name": "Where", "value": _clip(where, 100), "inline": True},
            {"name": "Listing title", "value": _clip(d["title"], 300), "inline": False},
        ],
        "footer": {"text": _clip(f"{d['card']['set']} · {d['card']['printing']} · "
                                 f"paper: {d.get('paper', 'n/a')} · {d['id']}", 300)},
    }
    if d["flags"]:
        embed["fields"].append({"name": "Notes", "value": _clip(" ".join(d["flags"]), 600),
                                "inline": False})
    if d.get("image"):
        embed["thumbnail"] = {"url": d["image"]}
    return embed


def deal_messages(deals):
    """Discord webhook payloads for these deals (suspicious ones are never sent)."""
    real = [d for d in deals if d["status"] == "deal"]
    messages = []
    for i in range(0, len(real), MAX_EMBEDS):
        batch = real[i:i + MAX_EMBEDS]
        messages.append({
            "content": f"{len(batch)} card{'s' if len(batch) != 1 else ''} under market. "
                       "Tap a title to open the listing.",
            "embeds": [deal_embed(d) for d in batch],
            "allowed_mentions": {"parse": []},  # a listing title can never ping anyone
        })
    return messages


def text_message(text):
    return {"content": _clip(text, 1900), "allowed_mentions": {"parse": []}}


def send(webhook_url, payloads, session):
    """Post payloads; returns how many were accepted. Never raises."""
    sent = 0
    for payload in payloads:
        try:
            resp = session.post(webhook_url, json=payload, timeout=config.REQUEST_TIMEOUT)
            sent += resp.status_code in (200, 204)
        except Exception:  # an alert that fails must not sink the scan
            pass
    return sent
