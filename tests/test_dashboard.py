import json
import os
import tempfile
import unittest
from unittest import mock

from scripts import build_dashboard as dash
from sniper import config, engine

BACKTEST = {
    "frozen_on": "2026-11-22",
    "windows": {"full": {
        "window": ["2024-04-07", "2026-11-20"], "bot_return": 1.989, "benchmark_return": 1.293,
        "excess_return": 0.696, "bot_max_drawdown": -0.142, "benchmark_max_drawdown": -0.10,
        "rules": {"B": {"closed_trades": 102, "win_rate": 0.72, "avg_return": 0.137,
                        "median_return": 0.125, "avg_hold_days": 79,
                        "avg_return_vs_benchmark": 0.043, "signals_fired": 23438, "bought": 107},
                  "C": {"closed_trades": 0, "win_rate": None, "avg_return": None,
                        "median_return": None, "avg_hold_days": None,
                        "avg_return_vs_benchmark": None, "signals_fired": 5, "bought": 0}}}},
}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = lambda name: os.path.join(self.tmp.name, name)
        with open(self.path("bt.json"), "w") as f:
            json.dump(BACKTEST, f)

    def build(self, ledger="missing.db"):
        out = self.path("site")
        dash.main(["--ledger-db", self.path(ledger), "--prices-db", self.path("none.db"),
                   "--backtest", self.path("bt.json"), "--out", out])
        with open(os.path.join(out, "index.html")) as f:
            page = f.read()
        with open(os.path.join(out, "dashboard.json")) as f:
            return page, json.load(f)

    def test_empty_live_ledger_shows_1000_and_backtest_is_separate(self):
        page, data = self.build()
        self.assertFalse(data["live"]["started"])
        self.assertEqual(data["live"]["total"], 1000.0)
        self.assertIn("$1,000.00", page)
        self.assertIn("Paper trading. Returns before fees.", page)
        self.assertIn("A bot trading Pokémon cards with $1,000 of pretend money on real daily "
                      "prices, tracked against simply holding.", page)
        self.assertIn('href="https://github.com/Burgos0/pokemon-sniper"', page)
        live_part, backtest_part = page.split("Backtest, not live results", 1)
        self.assertNotIn("+198.9%", live_part)
        self.assertIn("+198.9%", backtest_part)
        self.assertIn("Rule B", backtest_part)
        self.assertFalse(os.path.exists(self.path("missing.db")))  # never creates the ledger

    def test_live_positions_trades_and_signals_render_escaped(self):
        conn = engine.init_ledger(self.path("ledger.db"))
        engine.open_account(conn, config.LIVE_ACCOUNT, "2026-11-20")
        with conn:
            conn.execute("INSERT INTO positions VALUES ('live_v2', 5, 'Holofoil', '2026-11-10', 40, 44, "
                         "'B', 44, '2026-11-20')")
            conn.execute("INSERT INTO trades (account, date, product_id, printing, card, set_name, "
                         "side, price, rule, reason) VALUES ('live_v2', '2026-11-10', 5, 'Holofoil', "
                         "'<b>Pikachu</b>', 'Base', 'buy', 40, 'B', 'x')")
            conn.execute("INSERT INTO trades (account, date, product_id, printing, card, set_name, "
                         "side, price, rule, reason, buy_date, buy_price, return_pct, hold_days) "
                         "VALUES ('live_v2', '2026-11-20', 6, 'Normal', 'Eevee', 'Base', 'sell', 56, "
                         "'C', 'take_profit: +40%', '2026-11-01', 40, 0.4, 19)")
            conn.execute("INSERT INTO signals VALUES ('live_v2', '2026-11-20', 7, 'Holofoil', 'B', 30, 0, "
                         "'max_per_set', 'box up')")
            conn.execute("INSERT INTO equity_history VALUES ('live_v2', '2026-11-20', 1, 960, 44, 1004, "
                         "1010, 1, 0, 0)")
            conn.execute("UPDATE accounts SET cash = 960, last_date = '2026-11-20'")
        conn.close()
        page, data = self.build("ledger.db")
        self.assertEqual(data["live"]["days_live"], 1)
        self.assertIn("&lt;b&gt;Pikachu&lt;/b&gt;", page)
        self.assertNotIn("<b>Pikachu</b>", page.split('id="dashboard-data"')[0])
        self.assertIn("https://www.tcgplayer.com/product/5", page)
        self.assertIn("take profit", page)
        # The signals list and the rule scoreboard are not on the page; the
        # rule key sits under the open positions instead.
        for gone in ("Today's signals", "Rule scoreboard", "2 already held from this set"):
            self.assertNotIn(gone, page)
        self.assertIn("Rule B = sealed lead", page)
        self.assertEqual(len(data["live"]["signals"]), 1)     # still in dashboard.json
        self.assertIn("+10.0%", page)  # 40 -> 44

    def test_daily_values_are_a_table_until_there_is_enough_history_for_a_graph(self):
        short = [["2026-12-24", 1000.0, 995.15], ["2026-12-25", 999.0, 996.33]]
        html = dash.equity_section(short)
        self.assertIn("Daily value", html)
        self.assertNotIn("<canvas", html)
        # Newest day first; the bot is $2.67 ahead of the benchmark today.
        self.assertLess(html.index("2026-12-25"), html.index("2026-12-24"))
        self.assertIn("+$2.67", html)
        self.assertIn("-$3.00", dash.equity_section([["2026-12-26", 990.0, 993.0]]))
        self.assertIn("+$4.85", html)      # day one: 1000.00 against 995.15
        self.assertIn(f"after {config.EQUITY_GRAPH_MIN_DAYS} days", html)

        long = [[f"2027-01-{d:02d}", 1000.0 + d, 1000.0] for d in range(1, config.EQUITY_GRAPH_MIN_DAYS + 1)]
        html = dash.equity_section(long)
        self.assertIn('<canvas id="equity"', html)
        self.assertIn("Equity curve", html)
        self.assertNotIn("<table", html)
        self.assertNotIn("<canvas", dash.equity_section(long[:-1]))

    def test_no_daily_values_before_the_first_trading_day(self):
        html = dash.equity_section([])
        self.assertIn("start on the first live trading day", html)
        self.assertNotIn("<canvas", html)

    def test_deals_page_is_off_by_default(self):
        page, _ = self.build()
        self.assertFalse(config.DEALS_ENABLED)
        self.assertNotIn("deals.html", page)
        self.assertFalse(os.path.exists(os.path.join(self.path("site"), "deals.html")))

    def test_deals_page_is_built_and_linked_and_never_writes_listing_text_as_html(self):
        with mock.patch.object(config, "DEALS_ENABLED", True):
            page, _ = self.build()
        self.assertIn('href="deals.html"', page)
        with open(os.path.join(self.path("site"), "deals.html")) as f:
            deals = f.read()
        self.assertIn("Paper trading. Nothing is bought automatically.", deals)
        # Fresh data comes from the repository; the deployed copy is the fallback.
        self.assertIn('["https://raw.githubusercontent.com/Burgos0/pokemon-sniper/main/'
                      'site/deals.json", "deals.json"]', deals)
        self.assertNotIn("__SOURCES__", deals)
        # Listing titles are attacker-controlled text.
        self.assertNotIn("innerHTML", deals)
        self.assertNotIn("document.write", deals)
        self.assertIn('href="index.html"', deals)

    def test_earlier_version_is_shown_as_it_ended_and_current_version_starts_fresh(self):
        conn = engine.init_ledger(self.path("sniper.db"))
        engine.open_account(conn, "live", "2026-11-23")          # version 1.0's account
        with conn:
            conn.execute("UPDATE accounts SET cash = 13.76, last_date = '2026-12-23' "
                         "WHERE account = 'live'")
            conn.execute("INSERT INTO equity_history VALUES ('live', '2026-12-22', 1, 13.76, 440, "
                         "453.76, 941, 9, 0, 0)")
            conn.execute("INSERT INTO equity_history VALUES ('live', '2026-12-23', 1, 13.76, 441.27, "
                         "455.03, 940.22, 9, 0, 0)")
        conn.close()
        page, data = self.build("sniper.db")
        self.assertEqual(config.LIVE_ACCOUNT, "live_v2")
        self.assertEqual(data["version"], "2.0")
        self.assertFalse(data["live"]["started"])                # v2 has not traded yet
        self.assertEqual(data["live"]["total"], 1000.0)
        (old,) = data["retired"]
        self.assertEqual((old["version"], old["start_date"], old["end_date"], old["total"]),
                         ("1.0", "2026-11-23", "2026-12-23", 455.03))
        self.assertAlmostEqual(old["return"], -0.54497)
        self.assertAlmostEqual(old["benchmark_return"], -0.05978)
        self.assertIn("Version 2.0. Not started yet", page)
        self.assertIn("Earlier versions", page)
        self.assertIn("-54.5%", page.replace("\u2212", "-").replace("−", "-"))
        self.assertIn("within 85% to 110% of its market price", page)

    def test_no_earlier_versions_section_without_an_earlier_account(self):
        page, data = self.build()
        self.assertEqual(data["retired"], [])
        self.assertNotIn("Earlier versions", page)


if __name__ == "__main__":
    unittest.main()
