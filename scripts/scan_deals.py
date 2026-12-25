"""Scan eBay and Shopify for watchlist cards listed under market.

Reads the watchlist the daily job published, asks eBay for its newest
fixed-price Pokémon singles and Shopify stores for a rotating slice of the
watchlist, keeps what still pays after fees, paper-trades it, sends a Discord
alert with a link to each listing, and saves site/deals.json.

It only reads listings. It cannot bid, add to cart or check out.

Environment:
  EBAY_CLIENT_ID, EBAY_CLIENT_SECRET  production keys from developer.ebay.com
  EBAY_ZIP                            optional, for shipping quotes to you
  DISCORD_WEBHOOK_URL                 optional, where alerts go
"""
import argparse
import json
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sniper import config
from sniper.deals import notify, scan
from sniper.deals.ledger import now_iso
from sniper.deals.sources import EbayClient, ShopClient

VOID_FILE = "data/deal_voids.txt"


def load_watchlist(source, session):
    if source.startswith("https://") or source.startswith("http://"):
        resp = session.get(source, timeout=config.REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return None
        return resp.json()
    if not os.path.exists(source):
        return None
    with open(source) as f:
        return json.load(f)


def load_state(path):
    if not os.path.exists(path):
        return scan.new_state()
    with open(path) as f:
        return json.load(f)


def load_voids(path=VOID_FILE):
    """Deal IDs, one per line, that should be struck from the paper ledger."""
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [line.split("#", 1)[0].strip() for line in f if line.split("#", 1)[0].strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--watchlist",
                        default=f"{config.SITE_URL}/{config.WATCHLIST_FILE}",
                        help="URL or path of watchlist.json")
    parser.add_argument("--state", default=config.DEALS_STATE_PATH)
    parser.add_argument("--no-ebay", action="store_true")
    parser.add_argument("--no-shopify", action="store_true")
    parser.add_argument("--dry-run", action="store_true",
                        help="print what was found; save nothing and send nothing")
    args = parser.parse_args(argv)

    session = requests.Session()
    session.headers["User-Agent"] = config.USER_AGENT
    watchlist = load_watchlist(args.watchlist, session)
    if not watchlist or not watchlist.get("cards"):
        # Not an error: the daily job has simply not published one yet.
        print(f"No watchlist at {args.watchlist} yet; nothing to scan.")
        return 0

    state = load_state(args.state)
    before = scan.fingerprint(state)
    last_saved = state.get("updated_at")

    client_id, secret = os.environ.get("EBAY_CLIENT_ID"), os.environ.get("EBAY_CLIENT_SECRET")
    ebay = None
    if not args.no_ebay and client_id and secret:
        ebay = EbayClient(client_id, secret, session, os.environ.get("EBAY_ZIP") or None)
    shop = None if args.no_shopify else ShopClient(session)

    now = now_iso()
    new_deals, events = scan.run_scan(state, watchlist, now, ebay=ebay, shop=shop,
                                      void_ids=load_voids())

    s = state["scan"]
    print(f"watchlist {s['watchlist_cards']} cards as of {s['watchlist_as_of']}; "
          f"ebay: {s['ebay']['status']} ({s['ebay'].get('fetched', 0)} listings); "
          f"shopify: {s['shopify']['status']} ({s['shopify'].get('fetched', 0)} listings); "
          f"{s['matched']} matched a card; {len(new_deals)} new deals")
    for d in new_deals:
        print(f"  [{d['status']}] {d['card']['name']} | ${d['cost']:.2f} all-in vs "
              f"${d['market']:.2f} | {d['profit']:+.2f} | {d['url']}")
    print(state["summary"]["verdict"])

    if args.dry_run:
        return 0

    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if webhook:
        payloads = notify.deal_messages(new_deals) + [notify.text_message(e) for e in events]
        notify.send(webhook, payloads, session)

    if scan.should_save(before, state, last_saved, now):
        state["updated_at"] = now
        os.makedirs(os.path.dirname(args.state) or ".", exist_ok=True)
        with open(args.state, "w") as f:
            json.dump(state, f, indent=1, sort_keys=True)
        print(f"Saved {args.state}")
    else:
        print("Nothing new; state file left as it is.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
