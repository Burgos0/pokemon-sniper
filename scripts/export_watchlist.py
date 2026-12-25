"""Write site/watchlist.json: the liquid cards the deal scanner hunts for.

Run once a day after prices are fetched. The file is deployed with the site,
and the scanner (a separate, much more frequent job) reads it from there, so
that job never has to restore the 0.6 GB price database.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sniper import config
from sniper.deals.watchlist import build_watchlist


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices-db", default=config.PRICES_DB_PATH)
    parser.add_argument("--out", default=os.path.join(config.SITE_DIR, config.WATCHLIST_FILE))
    args = parser.parse_args(argv)
    if not os.path.exists(args.prices_db):
        print(f"No price database at {args.prices_db}")
        return 1
    watchlist = build_watchlist(args.prices_db)
    watchlist["built_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not watchlist["cards"]:
        print("Watchlist is empty: refusing to publish it.")
        return 1
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(watchlist, f, separators=(",", ":"))
    print(f"Wrote {args.out}: {len(watchlist['cards'])} cards as of {watchlist['as_of']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
