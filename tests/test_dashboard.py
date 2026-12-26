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
            page = f.read()                       # the video page
        with open(os.path.join(out, "backend.html")) as f:
            self.backend = f.read()               # the back end
        with open(os.path.join(out, "dashboard.json")) as f:
            return page, json.load(f)

    def test_empty_live_ledger_shows_1000_and_backtest_is_separate(self):
        page, data = self.build()
        self.assertFalse(data["live"]["started"])
        self.assertEqual(data["live"]["total"], 1000.0)
        self.assertIn("$1,000.00", page)
        # The intro and the badge are on the back end only. The video page keeps
        # the paper-trading line in its footer.
        intro = ("A bot trading Pokémon cards with $1,000 of pretend money on real daily "
                 "prices, tracked against simply holding.")
        self.assertIn("Paper trading. Returns before fees.", self.backend)
        self.assertIn(intro, self.backend)
        visible = page.split('id="dashboard-data"')[0]
        for gone in ("Paper trading. Returns before fees.", intro, "Bot vs equal-weight benchmark",
                     "A line graph replaces this table", "Open positions", "Closed trades"):
            self.assertNotIn(gone, visible)
        for there in ("Paper trading, no real purchases", "<h2>Inventory</h2>",
                      "<h2>Cards Sold</h2>", "No cards in inventory.", "No cards sold yet."):
            self.assertIn(there, visible)
        for there in ("<h2>Inventory</h2>", "<h2>Cards Sold</h2>", "Bot vs equal-weight benchmark"):
            self.assertIn(there, self.backend)
        self.assertIn('href="https://github.com/Burgos0/pokemon-sniper"', page)
        # Both pages carry the project name, at the top and in the browser tab.
        for html in (page, self.backend):
            self.assertIn("<h1>Project S.N.I.P.E.R</h1>", html)
            self.assertNotIn("<h1>Pokémon Sniper</h1>", html)
        self.assertIn("<title>Project S.N.I.P.E.R</title>", page)
        self.assertIn("<title>Project S.N.I.P.E.R back end</title>", self.backend)
        self.assertNotIn("Backtest, not live results", page)   # not on the video page
        live_part, backtest_part = self.backend.split("Backtest, not live results", 1)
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
        # The Inventory shows each held card's picture, on both pages, and
        # nowhere else. Card 5 is held; card 6 was sold.
        picture = 'src="https://tcgplayer-cdn.tcgplayer.com/product/5_200w.jpg"'
        for html in (page, self.backend):
            visible = html.split('id="dashboard-data"')[0]
            self.assertEqual(visible.count(picture), 1)
            # One picture in the Inventory, plus the empty one that shows it enlarged.
            self.assertEqual(visible.count("<img "), 2)
            self.assertIn('data-large="https://tcgplayer-cdn.tcgplayer.com/product/5_in_1000x1000.jpg"',
                          visible)
            self.assertIn('<div class="lightbox" id="lightbox" hidden>', visible)
            self.assertIn("getElementById('lightbox')", html)
        self.assertIn("take profit", page)
        # The video page is the clean one: no signals, scoreboard, rule key,
        # data health, backtest or rule column, and no link to the back end.
        visible = page.split('id="dashboard-data"')[0]
        for gone in ("Today's signals", "Rule scoreboard", "2 already held from this set",
                     "Rule B = sealed lead", "Data health", "Room to buy", "Stop at",
                     "Sell levels", "<th>Rule</th>", "backend.html", "noindex"):
            self.assertNotIn(gone, visible)
        self.assertEqual(len(data["live"]["signals"]), 1)     # still in dashboard.json
        # The back end has all of it, escaped the same way.
        back = self.backend.split('id="dashboard-data"')[0]
        for there in ("Today's signals", "Rule scoreboard", "2 already held from this set",
                      "Rule B = sealed lead", "Data health", "Room to buy", "Sell levels",
                      f"1 of {config.MAX_OPEN_POSITIONS}", "holds up to 30 cards",
                      "$960.00 (96% of the account)", "<th>Rule</th>", "noindex",
                      'href="index.html"', "&lt;b&gt;Pikachu&lt;/b&gt;", "take profit"):
            self.assertIn(there, back)
        self.assertNotIn("<b>Pikachu</b>", back)
        # Sell levels for the $40 card whose peak is $44: stop at $32, trailing
        # stop not armed until $48, 50 of the 60 days left.
        for level in ("$32.00", "arms at $48.00", ">50<"):
            self.assertIn(level, back)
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
        # The video page shows the same table without the explanation.
        video = dash.equity_section(short, backend=False)
        self.assertIn("+$2.67", video)
        self.assertNotIn('class="hint"', video)

        long = [[f"2027-01-{d:02d}", 1000.0 + d, 1000.0] for d in range(1, config.EQUITY_GRAPH_MIN_DAYS + 1)]
        html = dash.equity_section(long)
        self.assertIn('<canvas id="equity"', html)
        self.assertIn("Equity curve", html)
        self.assertNotIn("<table", html)
        self.assertNotIn("<canvas", dash.equity_section(long[:-1]))

    def test_sell_levels_shown_on_the_back_end_match_the_sell_rules(self):
        levels = engine.exit_levels(100.0, 130.0, 10)
        self.assertAlmostEqual(levels["stop_price"], 80.0)
        self.assertAlmostEqual(levels["trail_price"], 117.0)      # 10% under the $130 peak
        self.assertEqual(levels["days_left"], config.TIME_STOP_DAYS - 10)
        self.assertEqual(engine._exit_reason(116.99, 100.0, 130.0, 10)[0], "trailing_stop")
        self.assertIsNone(engine._exit_reason(117.01, 100.0, 130.0, 10)[0])
        self.assertEqual(engine._exit_reason(80.0, 100.0, 100.0, 10)[0], "hard_stop")
        self.assertIsNone(engine._exit_reason(80.01, 100.0, 100.0, 10)[0])
        # Up 19%: the trailing stop is not armed yet; it arms at +20%.
        self.assertIsNone(engine.exit_levels(100.0, 119.0, 10)["trail_price"])
        self.assertAlmostEqual(engine.exit_levels(100.0, 119.0, 10)["trail_arms_at"], 120.0)
        self.assertIsNotNone(engine.exit_levels(100.0, 120.0, 10)["trail_price"])
        self.assertEqual(engine.exit_levels(100.0, 100.0, 999)["days_left"], 0)

    def test_room_to_buy_counts_slots_cash_and_sets_at_the_limit(self):
        held = [{"set_name": "A"}, {"set_name": "A"}, {"set_name": "B"}]
        room = dash.limits(400.0, 1000.0, held)
        self.assertEqual((room["slots_used"], room["slots_max"]), (3, config.MAX_OPEN_POSITIONS))
        self.assertEqual(room["sets_at_cap"], ["A"])
        self.assertAlmostEqual(room["cash_share"], 0.4)
        self.assertEqual(room["max_position"], 200.0)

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
        self.assertEqual(data["version"], config.VERSION)
        self.assertFalse(data["live"]["started"])                # v2 has not traded yet
        self.assertEqual(data["live"]["total"], 1000.0)
        (old,) = data["retired"]
        self.assertEqual((old["version"], old["start_date"], old["end_date"], old["total"]),
                         ("1.0", "2026-11-23", "2026-12-23", 455.03))
        self.assertAlmostEqual(old["return"], -0.54497)
        self.assertAlmostEqual(old["benchmark_return"], -0.05978)
        self.assertIn(f"Version {config.VERSION}. Not started yet", page)
        # Earlier versions are on the back end only.
        self.assertNotIn("Earlier versions", page.split('id="dashboard-data"')[0])
        self.assertIn("-54.5%", self.backend.replace("\u2212", "-").replace("−", "-"))
        self.assertIn("within 85% to 110% of its market price", self.backend)
        self.assertIn("Earlier versions", self.backend)

    def test_no_earlier_versions_section_without_an_earlier_account(self):
        page, data = self.build()
        self.assertEqual(data["retired"], [])
        self.assertNotIn("Earlier versions", self.backend)


if __name__ == "__main__":
    unittest.main()
