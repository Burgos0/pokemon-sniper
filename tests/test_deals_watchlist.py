import json
import os
import tempfile
import unittest
from datetime import date, timedelta

from scripts import export_watchlist
from sniper import db
from sniper.deals.watchlist import build_watchlist

AS_OF = "2026-12-23"
DAYS = [(date.fromisoformat(AS_OF) - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]


class WatchlistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "prices.db")
        self.conn = db.init_db(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO groups (group_id, name) VALUES (1, 'ME01: Mega Evolution')")
        self.conn.execute("INSERT INTO fetch_log (date, status) VALUES (?, 'ok')", (AS_OF,))
        self.next_id = 100

    def add(self, name, market, low_ratio=0.95, printing="Holofoil", number="1/100",
            sealed=0, days=DAYS, pid=None):
        """market: one price, or a function day_index -> price."""
        if pid is None:
            pid = self.next_id
            self.next_id += 1
            self.conn.execute(
                "INSERT INTO products (product_id, group_id, name, card_number, rarity, is_sealed) "
                "VALUES (?, 1, ?, ?, 'Rare', ?)", (pid, name, number if not sealed else None, sealed))
        for i, d in enumerate(days):
            m = market(i) if callable(market) else market
            self.conn.execute(
                "INSERT INTO printing_prices (date, product_id, printing, low_price, market_price) "
                "VALUES (?, ?, ?, ?, ?)", (d, pid, printing, round(m * low_ratio, 2), m))
        return pid

    def build(self):
        self.conn.commit()
        return build_watchlist(self.db)

    def test_only_liquid_steady_cards_make_the_list(self):
        active = lambda i: 100 + (i % 5)                 # moves almost every day
        liquid = self.add("Liquid", active)
        self.add("Dead price", 100.0)                    # never moves: nobody is buying
        self.add("Spiked", lambda i: 60 if i < 28 else 200 + i)
        self.add("Fantasy ask", active, low_ratio=2.5)   # cheapest listing far above market
        self.add("Damaged floor", active, low_ratio=0.4)
        self.add("Too cheap", lambda i: 10 + (i % 5))
        self.add("Too dear", lambda i: 900 + (i % 5))
        self.add("Booster Box", active, sealed=1)
        self.add("Gappy", active, days=DAYS[::2])        # priced only every other day
        got = self.build()
        self.assertEqual(got["as_of"], AS_OF)
        self.assertEqual([c["name"] for c in got["cards"]], ["Liquid"])
        card = got["cards"][0]
        self.assertEqual((card["product_id"], card["printing"], card["set"], card["number"]),
                         (liquid, "Holofoil", "ME01: Mega Evolution", "1/100"))
        self.assertEqual(card["market"], 104.0)
        self.assertEqual(card["low"], 98.8)
        self.assertGreaterEqual(card["change_days"], 8)

    def test_sibling_printings_are_listed_even_when_not_watchable(self):
        active = lambda i: 100 + (i % 5)
        pid = self.add("Two finishes", active)
        self.add("Two finishes", 8.0, printing="Reverse Holofoil", pid=pid)   # too cheap to watch
        (card,) = self.build()["cards"]
        self.assertEqual(card["printing"], "Holofoil")
        self.assertEqual(card["siblings"], [{"printing": "Reverse Holofoil", "market": 8.0}])

    def test_most_traded_cards_come_first(self):
        self.add("Busy", lambda i: 50 + (i % 7))
        self.add("Quieter", lambda i: 300 + (i // 3 % 2))
        self.assertEqual([c["name"] for c in self.build()["cards"]], ["Busy", "Quieter"])

    def test_export_writes_the_file_and_refuses_an_empty_list(self):
        out = os.path.join(self.tmp.name, "site", "watchlist.json")
        self.conn.commit()
        self.assertEqual(export_watchlist.main(["--prices-db", self.db, "--out", out]), 1)
        self.assertFalse(os.path.exists(out))
        self.add("Liquid", lambda i: 100 + (i % 5))
        self.conn.commit()
        self.assertEqual(export_watchlist.main(["--prices-db", self.db, "--out", out]), 0)
        with open(out) as f:
            data = json.load(f)
        self.assertEqual((data["as_of"], len(data["cards"])), (AS_OF, 1))
        self.assertIn("built_at", data)
        self.assertEqual(export_watchlist.main(
            ["--prices-db", os.path.join(self.tmp.name, "nope.db"), "--out", out]), 1)


if __name__ == "__main__":
    unittest.main()
