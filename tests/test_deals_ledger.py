import unittest

from sniper import config
from sniper.deals import ledger as L


def wl(prices, as_of="2026-12-23"):
    return {"as_of": as_of, "cards": [
        {"product_id": pid, "printing": "Holofoil", "name": f"Card {pid}", "set": "Set",
         "number": f"{pid}/200", "market": price, "siblings": []}
        for pid, price in prices.items()]}


def deal(pid, cost, market, found="2026-12-24T20:07:00Z", status="deal", deal_id=None):
    return {"id": deal_id or f"ebay:{pid}", "source": "ebay", "status": status,
            "url": f"https://www.ebay.com/itm/{pid}", "found_at": found, "cost": cost,
            "market": market, "market_as_of": "2026-12-23",
            "card": {"product_id": pid, "printing": "Holofoil", "name": f"Card {pid}",
                     "set": "Set", "number": f"{pid}/200"}}


class LedgerTests(unittest.TestCase):
    def test_buys_take_cash_and_refuse_duplicates_suspicious_and_overdrafts(self):
        ledger = L.new_ledger()
        deals = [deal(1, 68.20, 100.0), deal(1, 60.0, 100.0, deal_id="ebay:1b"),
                 deal(2, 30.0, 100.0, status="suspicious"), deal(3, 950.0, 1400.0)]
        L.buy(ledger, deals)
        self.assertEqual([d["paper"] for d in deals], [
            "bought", "not bought: already holding this card",
            "not bought: flagged suspicious", "not bought: not enough paper cash"])
        self.assertEqual(ledger["cash"], 931.80)
        self.assertEqual(len(ledger["positions"]), 1)

    def test_open_slots_are_capped(self):
        ledger = L.new_ledger()
        deals = [deal(i, 10.0, 30.0) for i in range(config.DEAL_MAX_OPEN + 2)]
        L.buy(ledger, deals)
        self.assertEqual(sum(d["paper"] == "bought" for d in deals), config.DEAL_MAX_OPEN)
        self.assertIn("copies already open", deals[-1]["paper"])

    def test_open_copies_are_valued_at_what_they_would_fetch_after_fees(self):
        ledger = L.new_ledger()
        L.buy(ledger, [deal(1, 68.20, 100.0)])
        s = L.mark(ledger, wl({1: 100.0, 2: 50.0}), "2026-12-24T20:07:00Z")
        # 931.80 cash + (100 * 0.87 - 1.50) = 1017.30: the deal's 17.30 profit, on day one.
        self.assertEqual(s["open_value"], 85.50)
        self.assertEqual(s["total"], 1017.30)
        self.assertEqual(ledger["start_date"], "2026-12-24")
        self.assertEqual(ledger["equity"], [["2026-12-24", 1017.30, 1000.00]])

    def test_copies_sell_after_the_hold_at_that_days_market_minus_fees(self):
        ledger = L.new_ledger()
        L.buy(ledger, [deal(1, 68.20, 100.0)])
        L.mark(ledger, wl({1: 100.0}), "2026-12-24T20:07:00Z")
        L.mark(ledger, wl({1: 100.0}), "2027-01-06T20:07:00Z")       # day 13: still held
        self.assertEqual(len(ledger["positions"]), 1)
        s = L.mark(ledger, wl({1: 90.0}, "2027-01-06"), "2027-01-07T20:07:00Z")  # day 14
        self.assertEqual(ledger["positions"], [])
        (t,) = ledger["closed"]
        self.assertEqual(t["market_at_sale"], 90.0)
        self.assertEqual(t["proceeds"], 76.80)             # 90 * 0.87 - 1.50
        self.assertEqual(t["profit"], 8.60)
        self.assertEqual(t["hold_days"], 14)
        self.assertEqual(s["cash"], 1008.60)
        self.assertEqual((s["closed"], s["wins"], s["realized_profit"]), (1, 1, 8.60))

    def test_a_card_that_left_the_watchlist_keeps_its_last_price(self):
        ledger = L.new_ledger()
        L.buy(ledger, [deal(1, 68.20, 100.0)])
        L.mark(ledger, wl({1: 110.0}), "2026-12-25T00:00:00Z")
        s = L.mark(ledger, wl({2: 50.0}), "2026-12-26T00:00:00Z")
        self.assertEqual(ledger["positions"][0]["last_market"], 110.0)
        self.assertEqual(s["open_value"], 94.20)

    def test_benchmark_buys_the_priciest_cards_once_and_holds(self):
        ledger = L.new_ledger()
        prices = {i: float(i) for i in range(30, 60)}              # 30 cards, $30..$59
        L.mark(ledger, wl(prices), "2026-12-24T00:00:00Z")
        holdings = ledger["benchmark"]["holdings"]
        self.assertEqual(len(holdings), config.DEAL_BENCHMARK_SIZE)
        self.assertEqual(min(h["entry"] for h in holdings), 40.0)
        self.assertAlmostEqual(sum(h["shares"] * h["entry"] for h in holdings), 1000.0)
        s = L.mark(ledger, wl({i: p * 1.1 for i, p in prices.items()}), "2026-12-25T00:00:00Z")
        self.assertEqual(s["benchmark_total"], 1100.00)             # no fees taken off
        self.assertEqual(s["benchmark_return"], 0.1)
        self.assertEqual(len(ledger["equity"]), 2)
        L.mark(ledger, wl(prices), "2026-12-25T12:00:00Z")          # same day: replaced
        self.assertEqual(len(ledger["equity"]), 2)
        self.assertEqual(ledger["equity"][-1], ["2026-12-25", 1000.00, 1000.00])

    def test_voiding_undoes_open_and_closed_trades_and_blocks_rebuys(self):
        ledger = L.new_ledger()
        L.buy(ledger, [deal(1, 68.20, 100.0), deal(2, 50.0, 80.0)])
        L.mark(ledger, wl({1: 100.0, 2: 80.0}), "2026-12-24T00:00:00Z")
        L.mark(ledger, wl({1: 100.0, 2: 80.0}), "2027-01-07T00:00:00Z")   # both sold
        self.assertEqual(len(ledger["closed"]), 2)
        L.buy(ledger, [deal(3, 40.0, 70.0, found="2027-01-07T00:00:00Z")])
        self.assertEqual(L.void(ledger, ["ebay:1", "ebay:3", "", "ebay:unknown"]), 2)
        self.assertEqual([t["deal_id"] for t in ledger["closed"]], ["ebay:2"])
        self.assertEqual(ledger["positions"], [])
        # Only deal 2 remains: 1000 - 50 + (80 * 0.87 - 1.50) = 1018.10
        self.assertEqual(ledger["cash"], 1018.10)
        self.assertEqual(L.void(ledger, ["ebay:1"]), 0)             # already voided
        again = [deal(1, 68.20, 100.0)]
        L.buy(ledger, again)
        self.assertEqual(again[0]["paper"], "not bought: voided")

    def test_verdict_stays_cautious_until_enough_trades_close(self):
        ledger = L.new_ledger()
        self.assertIn("Not proven yet: 0 of 30", L.summary(ledger)["verdict"])
        trade = {"profit": 5.0, "cost": 50.0, "proceeds": 55.0, "deal_id": "x"}
        ledger["closed"] = [dict(trade) for _ in range(30)]
        ledger["cash"] = 1150.0
        self.assertIn("Ahead of buy-and-hold after fees (+15.0% vs +0.0%)",
                      L.summary(ledger)["verdict"])
        ledger["cash"] = 990.0
        self.assertIn("Behind buy-and-hold", L.summary(ledger)["verdict"])
        self.assertIn("Not worth real money", L.summary(ledger)["verdict"])


if __name__ == "__main__":
    unittest.main()
