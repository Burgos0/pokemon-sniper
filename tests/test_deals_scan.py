import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from scripts import scan_deals
from sniper import config
from sniper.deals import scan
from sniper.deals.sources import SourceError

ABSOL = {"product_id": 1, "printing": "Holofoil", "name": "Mega Absol ex - 180/132",
         "set": "ME01: Mega Evolution", "number": "180/132", "market": 100.0, "siblings": []}
UMBREON = {"product_id": 2, "printing": "Holofoil", "name": "Umbreon EX (Full Art)",
           "set": "XY - Fates Collide", "number": "119/124", "market": 160.0, "siblings": []}
CHEAP = {"product_id": 3, "printing": "Holofoil", "name": "Oshawott - 105/086",
         "set": "SV: White Flare", "number": "105/086", "market": 26.0, "siblings": []}
WATCHLIST = {"as_of": "2026-12-23", "cards": [ABSOL, UMBREON, CHEAP]}


def listing(n, title, price, shipping=0.0, source="ebay"):
    return {"id": f"{source}:{n}", "source": source, "title": title,
            "url": f"https://www.ebay.com/itm/{n}", "image": None, "price": price,
            "shipping": shipping, "created": "2026-12-24T20:00:00.000Z",
            "feedback_pct": 99.9, "feedback_score": 500, "best_offer": False, "store": None}


class FakeEbay:
    def __init__(self, listings=(), error=None):
        self.listings = list(listings)
        self.error = error
        self.cursors = []

    def newest(self, cursor):
        self.cursors.append(cursor)
        if self.error:
            raise SourceError(self.error)
        return self.listings, "2026-12-24T20:00:00.000Z"


class FakeShop:
    def __init__(self, results=None, fail_on=None):
        self.results = results or {}
        self.fail_on = fail_on
        self.queries = []
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def search(self, query, max_price):
        self.queries.append((query, round(max_price, 2)))
        if self.fail_on and len(self.queries) == self.fail_on:
            raise SourceError("Shopify rate limit reached (HTTP 429)")
        return self.results.get(query, [])


NOW = "2026-12-24T20:07:00Z"


class RunScanTests(unittest.TestCase):
    def test_only_matched_profitable_listings_become_deals(self):
        ebay = FakeEbay([
            listing(1, "Mega Absol ex 180/132 Mega Evolution NM", 60.00, 2.00),   # deal
            listing(2, "Mega Absol ex 180/132 PSA 10", 60.00),                    # graded
            listing(3, "Umbreon EX 119/124 Full Art", 158.00),                    # no margin
            listing(4, "Umbreon EX Full Art 119/124 holo", 40.00),                # too cheap
            listing(5, "Random Pikachu 1/1", 5.00),                               # not watched
        ])
        state = scan.new_state()
        deals, events = scan.run_scan(state, WATCHLIST, NOW, ebay=ebay)
        self.assertEqual(events, [])
        self.assertEqual([(d["id"], d["status"], d["paper"]) for d in deals], [
            ("ebay:4", "suspicious", "not bought: flagged suspicious"),
            ("ebay:1", "deal", "bought")])
        self.assertEqual(state["scan"]["ebay"]["status"], "ok")
        self.assertEqual(state["scan"]["ebay"]["cursor"], "2026-12-24T20:00:00.000Z")
        self.assertEqual(state["scan"]["matched"], 3)        # 1, 3 and 4 matched a card
        self.assertEqual(state["scan"]["watchlist_cards"], 3)
        self.assertEqual(set(state["seen"]), {"ebay:1", "ebay:3", "ebay:4"})
        self.assertEqual(state["summary"]["open"], 1)
        self.assertEqual(state["summary"]["total"], 1017.30)
        self.assertEqual(state["assumptions"]["sell_fee_rate"], 0.13)
        self.assertEqual(state["scan"]["shopify"]["status"], "off")

    def test_a_listing_alerts_once_and_the_cursor_is_passed_back(self):
        ebay = FakeEbay([listing(1, "Mega Absol ex 180/132", 60.00)])
        state = scan.new_state()
        first, _ = scan.run_scan(state, WATCHLIST, NOW, ebay=ebay)
        second, _ = scan.run_scan(state, WATCHLIST, "2026-12-24T20:37:00Z", ebay=ebay)
        self.assertEqual((len(first), len(second)), (1, 0))
        self.assertEqual(ebay.cursors, [None, "2026-12-24T20:00:00.000Z"])
        self.assertEqual(len(state["deals"]), 1)
        self.assertEqual(state["summary"]["open"], 1)

    def test_old_deals_and_old_seen_ids_fall_away(self):
        state = scan.new_state()
        scan.run_scan(state, WATCHLIST, NOW, ebay=FakeEbay([listing(1, "Mega Absol ex 180/132", 60.0)]))
        scan.run_scan(state, WATCHLIST, "2026-12-25T20:06:00Z", ebay=FakeEbay())
        self.assertEqual(len(state["deals"]), 1)                 # 23 h 59 m old: still shown
        scan.run_scan(state, WATCHLIST, "2026-12-25T20:08:00Z", ebay=FakeEbay())
        self.assertEqual(state["deals"], [])
        self.assertIn("ebay:1", state["seen"])
        scan.run_scan(state, WATCHLIST, "2026-12-28T20:08:00Z", ebay=FakeEbay())
        self.assertEqual(state["seen"], {})
        self.assertEqual(state["summary"]["open"], 1)            # the paper position lives on

    def test_no_credentials_and_errors_are_recorded_and_announced_once(self):
        state = scan.new_state()
        _, events = scan.run_scan(state, WATCHLIST, NOW)
        self.assertIn("EBAY_CLIENT_ID", state["scan"]["ebay"]["status"])
        self.assertEqual(events, [])
        bad = FakeEbay(error="eBay refused the search (HTTP 403)")
        _, events = scan.run_scan(state, WATCHLIST, NOW, ebay=bad)
        self.assertEqual(len(events), 1)
        self.assertIn("ebay stopped working", events[0])
        self.assertTrue(state["scan"]["ebay"]["status"].startswith("error: eBay refused"))
        _, events = scan.run_scan(state, WATCHLIST, NOW, ebay=bad)
        self.assertEqual(events, [])                             # not repeated every scan
        _, events = scan.run_scan(state, WATCHLIST, NOW, ebay=FakeEbay())
        self.assertEqual(events, ["Deal scanner: ebay is working again."])

    def test_shopify_searches_a_rotating_slice_with_a_price_ceiling(self):
        shop_hit = listing("v9", "Mega Absol ex - 180/132 - ME01 Near Mint", 55.00, None, "shopify")
        shop = FakeShop({"mega absol ex 180/132 pokemon card": [shop_hit]})
        state = scan.new_state()
        with mock.patch.object(config, "SHOP_QUERIES_PER_SCAN", 2):
            deals, _ = scan.run_scan(state, WATCHLIST, NOW, shop=shop)
            # Priciest first. Ceiling = (market*0.87 - 1.50 - 5) / 1.10 - 5 shipping.
            self.assertEqual(shop.queries, [("umbreon ex 119/124 pokemon card", 115.64),
                                            ("mega absol ex 180/132 pokemon card", 68.18)])
            self.assertEqual(shop.sleeps, [config.SHOP_REQUEST_INTERVAL])
            self.assertEqual(state["scan"]["shopify"]["offset"], 2)
            self.assertEqual([d["id"] for d in deals], ["shopify:v9"])
            self.assertIn("Shipping not stated; $5.00 assumed.", deals[0]["flags"])
            scan.run_scan(state, WATCHLIST, NOW, shop=shop)
            self.assertEqual(shop.queries[2][0], "oshawott 105/086 pokemon card")
            self.assertEqual(shop.queries[3][0], "umbreon ex 119/124 pokemon card")   # wrapped

    def test_a_card_too_cheap_to_ever_clear_the_bar_is_not_searched(self):
        tiny = dict(CHEAP, market=12.0)
        shop = FakeShop()
        scan.run_scan(scan.new_state(), {"as_of": "x", "cards": [tiny]}, NOW, shop=shop)
        self.assertEqual(shop.queries, [])

    def test_shopify_stops_for_the_scan_on_an_error_but_keeps_what_it_found(self):
        shop = FakeShop(fail_on=2)
        state = scan.new_state()
        _, events = scan.run_scan(state, WATCHLIST, NOW, shop=shop)
        self.assertEqual(len(shop.queries), 2)
        self.assertIn("rate limit", state["scan"]["shopify"]["status"])
        self.assertEqual(state["scan"]["shopify"]["offset"], 1)   # the failed card is retried
        self.assertEqual(len(events), 1)

    def test_voids_strike_a_paper_trade_and_hide_the_deal(self):
        state = scan.new_state()
        scan.run_scan(state, WATCHLIST, NOW, ebay=FakeEbay([listing(1, "Mega Absol ex 180/132", 60.0)]))
        self.assertEqual(state["summary"]["open"], 1)
        scan.run_scan(state, WATCHLIST, NOW, ebay=FakeEbay(), void_ids=["ebay:1"])
        self.assertEqual((state["summary"]["open"], state["summary"]["voided"]), (0, 1))
        self.assertEqual(state["summary"]["cash"], 1000.0)
        self.assertEqual(state["deals"], [])

    def test_file_is_saved_on_news_or_heartbeat_only(self):
        state = scan.new_state()
        fp = scan.fingerprint(state)
        self.assertTrue(scan.should_save(fp, state, None, NOW))               # never saved
        scan.run_scan(state, WATCHLIST, NOW, ebay=FakeEbay())
        fp = scan.fingerprint(state)
        scan.run_scan(state, WATCHLIST, "2026-12-24T20:37:00Z", ebay=FakeEbay())
        self.assertFalse(scan.should_save(fp, state, NOW, "2026-12-24T20:37:00Z"))
        self.assertTrue(scan.should_save(fp, state, NOW, "2026-12-25T02:07:00Z"))   # 6 h on
        scan.run_scan(state, WATCHLIST, "2026-12-24T21:07:00Z",
                      ebay=FakeEbay([listing(1, "Mega Absol ex 180/132", 60.0)]))
        self.assertTrue(scan.should_save(fp, state, NOW, "2026-12-24T21:07:00Z"))


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = lambda name: os.path.join(self.tmp.name, name)

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {}, clear=True):
            code = scan_deals.main(list(args))
        return code, out.getvalue()

    def test_missing_watchlist_is_quiet_and_saves_nothing(self):
        code, out = self.run_main("--watchlist", self.path("none.json"),
                                  "--state", self.path("deals.json"), "--no-shopify")
        self.assertEqual(code, 0)
        self.assertIn("No watchlist", out)
        self.assertFalse(os.path.exists(self.path("deals.json")))

    def test_first_run_without_keys_saves_a_state_that_says_why(self):
        with open(self.path("watchlist.json"), "w") as f:
            json.dump(WATCHLIST, f)
        code, out = self.run_main("--watchlist", self.path("watchlist.json"),
                                  "--state", self.path("deals.json"), "--no-shopify")
        self.assertEqual(code, 0)
        self.assertIn("ebay: off: add EBAY_CLIENT_ID", out)
        with open(self.path("deals.json")) as f:
            state = json.load(f)
        self.assertEqual(state["summary"]["total"], 1000.0)
        self.assertIsNotNone(state["updated_at"])
        self.assertEqual(len(state["ledger"]["benchmark"]["holdings"]), 3)
        # A second run with nothing new leaves the file alone.
        before = os.path.getmtime(self.path("deals.json"))
        _, out = self.run_main("--watchlist", self.path("watchlist.json"),
                               "--state", self.path("deals.json"), "--no-shopify")
        self.assertIn("Nothing new", out)
        self.assertEqual(os.path.getmtime(self.path("deals.json")), before)

    def test_dry_run_writes_nothing(self):
        with open(self.path("watchlist.json"), "w") as f:
            json.dump(WATCHLIST, f)
        code, _ = self.run_main("--watchlist", self.path("watchlist.json"),
                                "--state", self.path("deals.json"), "--no-shopify", "--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.path("deals.json")))

    def test_void_file_ignores_comments_and_blanks(self):
        with open(self.path("voids.txt"), "w") as f:
            f.write("# struck trades\nebay:v1|1|0   # wrong printing\n\nshopify:gid://x\n")
        self.assertEqual(scan_deals.load_voids(self.path("voids.txt")),
                         ["ebay:v1|1|0", "shopify:gid://x"])
        self.assertEqual(scan_deals.load_voids(self.path("missing.txt")), [])


if __name__ == "__main__":
    unittest.main()
