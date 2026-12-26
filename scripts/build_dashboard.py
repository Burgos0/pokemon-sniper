"""Build the dashboard: site/index.html, site/backend.html, site/dashboard.json
and site/deals.html.

Two pages from the same data:
  index.html    the video page: totals, daily value, inventory, cards sold.
                Nothing else, so it is clean on screen.
  backend.html  the back end: everything on the video page plus the intro
                and explanations, earlier versions, limits, sell
                levels per position, today's signals, the rule scoreboard,
                data health and the backtest. Not linked from the video page.
Both are public files on the site; "back end" means off camera, not secret.

Reads the live ledger (data/sniper.db, account config.LIVE_ACCOUNT), the fetch log in
data/prices.db, and the frozen backtest results. The page is static: its data
is embedded in index.html, so it opens straight from disk or GitHub Pages.
A live ledger that does not exist yet is shown as $1,000 in cash, day 0.
"""
import argparse
import html
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sniper import config, engine

ACCOUNT = config.LIVE_ACCOUNT
WINDOW_LABELS = {"full": "Full period", "first_half": "First half", "second_half": "Second half",
                 "2024": "2024", "2025": "2025", "2026": "2026"}
SKIP_LABELS = {"already_held": "Already held", "max_positions": f"{config.MAX_OPEN_POSITIONS} cards already held",
               "max_per_set": "2 already held from this set", "insufficient_cash": "Not enough cash",
               "over_position_limit": "Over $200 position limit", "sold_today": "Sold today"}


# --- data -------------------------------------------------------------------

def _rows(conn, sql, params=()):
    cur = conn.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def load_live(ledger_db):
    start = config.STARTING_BANKROLL
    empty = {"started": False, "start_date": None, "last_date": None, "days_live": 0,
             "cash": start, "positions_value": 0.0, "total": start, "benchmark_total": start,
             "equity": [], "open_positions": [], "closed_trades": [], "signals": [],
             "scoreboard": [], "limits": limits(start, start, [])}
    if not os.path.exists(ledger_db):
        return empty
    with sqlite3.connect(ledger_db) as conn:
        try:
            acct = conn.execute("SELECT start_date, last_date FROM accounts WHERE account = ?",
                                (ACCOUNT,)).fetchone()
        except sqlite3.OperationalError:
            return empty
        if not acct or not acct[1]:
            return empty
        equity = _rows(conn, "SELECT date, cash, positions_value, total, benchmark_total, "
                       "stale_positions FROM equity_history WHERE account = ? ORDER BY date",
                       (ACCOUNT,))
        last = equity[-1]
        positions = _rows(conn, "SELECT product_id, printing, buy_date, buy_price, peak_price, "
                          "last_price, last_price_date, rule FROM positions WHERE account = ? "
                          "ORDER BY buy_date, product_id", (ACCOUNT,))
        names = {(r["product_id"]): r for r in _rows(
            conn, "SELECT product_id, card, set_name FROM trades WHERE account = ? AND side = 'buy'",
            (ACCOUNT,))}
        for p in positions:
            n = names.get(p["product_id"], {})
            p["card"], p["set_name"] = n.get("card"), n.get("set_name")
            p["change"] = p["last_price"] / p["buy_price"] - 1
            p["days_held"] = (date.fromisoformat(acct[1]) - date.fromisoformat(p["buy_date"])).days
            p["stale"] = (date.fromisoformat(acct[1]) - date.fromisoformat(p["last_price_date"])).days \
                > config.VALUATION_CARRY_DAYS
            p.update(engine.exit_levels(p["buy_price"], p["peak_price"], p["days_held"]))
        closed = _rows(conn, "SELECT product_id, printing, card, set_name, buy_date, buy_price, "
                       "date AS sell_date, price AS sell_price, return_pct, hold_days, rule, reason "
                       "FROM trades WHERE account = ? AND side = 'sell' ORDER BY date DESC, id DESC",
                       (ACCOUNT,))
        signals = _rows(conn, "SELECT s.product_id, s.printing, s.rule, s.price, s.bought, "
                        "s.skip_reason, s.detail FROM signals s WHERE s.account = ? AND s.date = ? "
                        "ORDER BY s.bought DESC, s.rule, s.price DESC", (ACCOUNT, acct[1]))
    scoreboard = []
    for rule in config.RULE_PRIORITY:
        rets = [t["return_pct"] for t in closed if t["rule"] == rule]
        scoreboard.append({"rule": rule, "trades": len(rets),
                           "open": sum(p["rule"] == rule for p in positions),
                           "win_rate": sum(r > 0 for r in rets) / len(rets) if rets else None,
                           "avg_return": sum(rets) / len(rets) if rets else None})
    return {"started": True, "start_date": acct[0], "last_date": acct[1], "days_live": len(equity),
            "cash": last["cash"], "positions_value": last["positions_value"], "total": last["total"],
            "benchmark_total": last["benchmark_total"],
            "equity": [[e["date"], round(e["total"], 2), round(e["benchmark_total"], 2)]
                       for e in equity],
            "open_positions": positions, "closed_trades": closed, "signals": signals,
            "scoreboard": scoreboard, "limits": limits(last["cash"], last["total"], positions)}


def limits(cash, total, positions):
    """How much room the bot has left under each of its buying limits."""
    per_set = Counter(p["set_name"] for p in positions)
    return {"slots_used": len(positions), "slots_max": config.MAX_OPEN_POSITIONS,
            "max_position": config.STARTING_BANKROLL * config.MAX_POSITION_FRACTION,
            "per_set_max": config.MAX_POSITIONS_PER_SET,
            "sets_at_cap": sorted(name or "?" for name, n in per_set.items()
                                  if n >= config.MAX_POSITIONS_PER_SET),
            "cash": cash, "cash_share": cash / total if total else 0.0}


def load_retired(ledger_db):
    """Final record of each earlier version's account, exactly as it ended."""
    out = []
    if not os.path.exists(ledger_db):
        return out
    with sqlite3.connect(ledger_db) as conn:
        for account, version, why in config.RETIRED_ACCOUNTS:
            try:
                row = conn.execute(
                    "SELECT a.start_date, e.date, a.starting_cash, e.total, e.benchmark_total "
                    "FROM accounts a JOIN equity_history e ON e.account = a.account "
                    "WHERE a.account = ? ORDER BY e.date DESC LIMIT 1", (account,)).fetchone()
            except sqlite3.OperationalError:
                return out
            if row:
                start, end, cash, total, bench = row
                out.append({"version": version, "start_date": start, "end_date": end,
                            "total": total, "return": total / cash - 1,
                            "benchmark_return": bench / cash - 1, "why": why})
    return out


def load_names(prices_db, product_ids):
    """Card and set names for signal rows (signals store IDs only)."""
    if not product_ids or not os.path.exists(prices_db):
        return {}
    with sqlite3.connect(prices_db) as conn:
        marks = ",".join("?" * len(product_ids))
        return {pid: (name, set_name) for pid, name, set_name in conn.execute(
            f"SELECT p.product_id, p.name, g.name FROM products p LEFT JOIN groups g "
            f"ON g.group_id = p.group_id WHERE p.product_id IN ({marks})", list(product_ids))}


def load_health(prices_db):
    if not os.path.exists(prices_db):
        return None
    with sqlite3.connect(prices_db) as conn:
        row = conn.execute(
            "SELECT date, source, rows_total, rows_stored, groups, failed_groups, fetched_at "
            "FROM fetch_log WHERE status = 'ok' ORDER BY date DESC LIMIT 1").fetchone()
        problems = _rows(conn, "SELECT date, status, note FROM fetch_log WHERE status != 'ok' "
                         "ORDER BY date DESC LIMIT 5")
    if not row:
        return None
    failed = json.loads(row[5]) if row[5] else []
    return {"last_fetch_date": row[0], "source": row[1], "rows_fetched": row[2],
            "rows_stored": row[3], "sets": row[4], "failed_sets": failed, "fetched_at": row[6],
            "recent_problems": problems}


def load_backtest(path):
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def build_payload(ledger_db, prices_db, backtest_path, built_at):
    live = load_live(ledger_db)
    names = load_names(prices_db, {s["product_id"] for s in live["signals"]})
    for s in live["signals"]:
        s["card"], s["set_name"] = names.get(s["product_id"], (None, None))
    return {"built_at": built_at, "starting_bankroll": config.STARTING_BANKROLL,
            "version": config.VERSION, "live": live, "retired": load_retired(ledger_db),
            "health": load_health(prices_db), "backtest": load_backtest(backtest_path)}


# --- rendering --------------------------------------------------------------

def esc(value):
    return html.escape("" if value is None else str(value))


def money(x):
    return "–" if x is None else f"${x:,.2f}"


def pct(x, signed=True):
    if x is None:
        return "–"
    return f"{x:+.1%}" if signed else f"{x:.0%}"


def tone(x):
    if x is None or abs(x) < 1e-12:
        return ""
    return ' class="up"' if x > 0 else ' class="down"'


def card_link(pid, name):
    url = config.TCGPLAYER_PRODUCT_URL.format(product_id=int(pid))
    return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(name or f"Product {pid}")}</a>'


def card_cell(pid, name):
    """
    A card's picture next to its linked name. Clicking the picture enlarges it
    (LIGHTBOX_JS). The picture is removed if it fails to load.
    """
    src = config.CARD_IMAGE_URL.format(product_id=int(pid))
    large = config.CARD_IMAGE_LARGE_URL.format(product_id=int(pid))
    label = esc(name or f"Product {pid}")
    return (f'<span class="card"><img class="thumb" src="{esc(src)}" data-large="{esc(large)}" '
            f'data-name="{label}" alt="" title="Click to enlarge" role="button" tabindex="0" '
            f'width="46" height="64" loading="lazy" referrerpolicy="no-referrer" '
            f'onerror="this.remove()">{card_link(pid, name)}</span>')


def signed_money(x):
    return f"{'-' if x < 0 else '+'}${abs(x):,.2f}"


def equity_section(equity, backend=True):
    """
    The bot's and the benchmark's value by day: a table while the record is
    short (config.EQUITY_GRAPH_MIN_DAYS), the line graph once it is long enough.
    `equity` is [[date, bot_total, benchmark_total], ...], oldest first.
    The explanation under the title is shown on the back end only.
    """
    graph = len(equity) >= config.EQUITY_GRAPH_MIN_DAYS
    hint = ""
    if backend:
        hint = ("Bot vs equal-weight benchmark of the 20 most expensive tradeable cards, "
                "both from $1,000.")
        if not graph:
            hint += f" A line graph replaces this table after {config.EQUITY_GRAPH_MIN_DAYS} days of history."
        hint = f'<p class="hint">{hint}</p>'
    if graph:
        return (f'<section><h2>Equity curve</h2>{hint}<div class="chart">'
                '<canvas id="equity" aria-label="Bot vs benchmark value"></canvas></div></section>')
    rows = []
    for day, bot, bench in equity:
        ahead = bot - bench
        rows.append([esc(day), money(bot), money(bench),
                     f'<span{tone(ahead)}>{signed_money(ahead)}</span>'])
    rows.reverse()   # newest day first
    body = table(["Date", "Bot", "Benchmark", "Bot lead"], rows,
                 "The daily values start on the first live trading day.", numeric=(1, 2, 3))
    return f'<section class="daily tight"><h2>Daily value</h2>{hint}{body}</section>'


def table(headers, rows, empty, numeric=()):
    if not rows:
        return f'<p class="empty">{esc(empty)}</p>'
    head = "".join(f'<th{" class=num" if i in numeric else ""}>{esc(h)}</th>'
                   for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(
        f'<td{" class=num" if i in numeric else ""}>{c}</td>' for i, c in enumerate(r)) + "</tr>"
        for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def header_section(p, backend):
    live = p["live"]
    start = p["starting_bankroll"]
    ret = live["total"] / start - 1
    bench = live["benchmark_total"] / start - 1
    deals_link = ('\n  <p class="status"><a href="deals.html">Real listings under market right '
                  'now: Deals page</a></p>' if config.DEALS_ENABLED else "")
    backend_note = ('\n  <p class="status"><strong>Back end.</strong> Everything the bot knows, '
                    'kept off the <a href="index.html">video page</a>.</p>' if backend else "")
    version = esc(p.get("version", config.VERSION))
    status = (f"Version {version}. Live since {esc(live['start_date'])}" if live["started"]
              else f"Version {version}. Not started yet: the live ledger begins at $1,000 on "
                   "the first trading day.")
    stats = [("Total value", money(live["total"]), ""), ("Cash", money(live["cash"]), ""),
             ("Total return", pct(ret), tone(ret)), ("Benchmark return", pct(bench), tone(bench)),
             ("Days live", str(live["days_live"]), ""),
             ("Last update", esc(live["last_date"] or "–"), "")]
    boxes = "".join(f'<div class="stat"><div class="label">{esc(k)}</div>'
                    f'<div class="value"{t}>{v}</div></div>' for k, v, t in stats)
    intro = ('\n  <p class="tagline">A bot trading Pokémon cards with $1,000 of pretend money on '
             'real daily prices, tracked against simply holding.</p>'
             '\n  <p class="badge">Paper trading. Returns before fees.</p>' if backend else "")
    return f"""
<header class="top">
  <h1>{esc(config.SITE_TITLE)}</h1>{intro}
  <p class="status">{status}</p>{backend_note}{deals_link}
  <div class="stats">{boxes}</div>
</header>"""


RULE_KEY = (f"Rule B = sealed lead (set's box up 10%+ in 30 days); C = bottoming (flat after a "
            f"20%+ drop, then turning up). Since version 2.0 a card is only tradeable while its "
            f"cheapest listing is within {config.UNIVERSE_LOW_MIN_RATIO:.0%} to "
            f"{config.UNIVERSE_LOW_MAX_RATIO:.0%} of its market price. Since version 2.1 "
            f"(2026-12-26) the bot holds up to {config.MAX_OPEN_POSITIONS} cards; before that, 10.")


def positions_section(live, backend):
    """Open positions. The back end adds the rule that bought each card."""
    rows = []
    for x in live["open_positions"]:
        row = [card_cell(x["product_id"], x["card"]), esc(x["set_name"]), esc(x["printing"]),
               esc(x["buy_date"]), money(x["buy_price"]),
               money(x["last_price"]) + (' <span class="tag">stale</span>' if x["stale"] else ""),
               f'<span{tone(x["change"])}>{pct(x["change"])}</span>', str(x["days_held"])]
        rows.append(row + [esc(x["rule"])] if backend else row)
    headers = ["Card", "Set", "Printing", "Bought", "Buy price", "Current", "Change", "Days"]
    hint = f'<p class="hint">{RULE_KEY}</p>' if backend else ""
    return (f'<section class="tight"><h2>Inventory</h2>'
            f'{table(headers + ["Rule"] if backend else headers, rows, "No cards in inventory.", numeric=(4, 5, 6, 7))}'
            f'{hint}</section>')


def sell_levels_section(live):
    """Back end only: the price or date at which each sell rule would sell each card."""
    rows = [[card_link(x["product_id"], x["card"]), money(x["buy_price"]), money(x["last_price"]),
             money(x["peak_price"]), money(x["stop_price"]),
             money(x["trail_price"]) if x["trail_price"] is not None
             else f'arms at {money(x["trail_arms_at"])}', str(x["days_left"])]
            for x in live["open_positions"]]
    return (f'<section class="tight"><h2>Sell levels</h2>'
            f'{table(["Card", "Buy price", "Current", "Peak", "Stop at", "Trail stop", "Days left"], rows, "No cards in inventory.", numeric=(1, 2, 3, 4, 5, 6))}'
            f'<p class="hint">Stop at = sold if the price falls to {-config.HARD_STOP:.0%} under the '
            f'buy price. Trail stop = sold if the price falls {config.TRAIL_DROP:.0%} under its peak, '
            f'once the card has been up {config.TRAIL_ACTIVATE:.0%}. Days left = until the '
            f'{config.TIME_STOP_DAYS}-day timer sells it.</p></section>')


def closed_section(live, backend):
    rows = []
    for x in live["closed_trades"]:
        row = [card_link(x["product_id"], x["card"]), esc(x["set_name"]), esc(x["printing"]),
               esc(x["buy_date"]), money(x["buy_price"]), esc(x["sell_date"]),
               money(x["sell_price"]), f'<span{tone(x["return_pct"])}>{pct(x["return_pct"])}</span>',
               str(x["hold_days"])]
        if backend:
            row.append(esc(x["rule"]))
        row.append(esc((x["reason"] or "").split(":")[0].replace("_", " ")))
        rows.append(row)
    headers = ["Card", "Set", "Printing", "Bought", "Buy price", "Sold", "Sell price", "Return",
               "Days"] + (["Rule"] if backend else []) + ["Exit"]
    return (f'<section class="tight"><h2>Cards Sold</h2>'
            f'{table(headers, rows, "No cards sold yet.", numeric=(4, 6, 7, 8))}</section>')


def retired_section(p):
    rows = [[esc(r["version"]), f"{esc(r['start_date'])} – {esc(r['end_date'])}",
             money(r["total"]), f'<span{tone(r["return"])}>{pct(r["return"])}</span>',
             f'<span{tone(r["benchmark_return"])}>{pct(r["benchmark_return"])}</span>',
             esc(r["why"])] for r in p.get("retired") or []]
    if not rows:
        return ""
    return f"""<section><h2>Earlier versions</h2>{table(
        ["Version", "Dates", "Final value", "Return", "Benchmark", "Why it was retired"],
        rows, "", numeric=(2, 3, 4))}
<p class="hint">Each version trades its own $1,000. An earlier version's record is kept as it ended and never rewritten.</p></section>"""


def limits_section(live):
    lim = live["limits"]
    at_cap = ", ".join(esc(name) for name in lim["sets_at_cap"]) or "none"
    return (f'<section><h2>Room to buy</h2><dl class="health">'
            f'<dt>Cards held</dt><dd>{lim["slots_used"]} of {lim["slots_max"]}</dd>'
            f'<dt>Cash not invested</dt><dd>{money(lim["cash"])} '
            f'({lim["cash_share"]:.0%} of the account)</dd>'
            f'<dt>Most per card</dt><dd>{money(lim["max_position"])}</dd>'
            f'<dt>Most per set</dt><dd>{lim["per_set_max"]} cards</dd>'
            f'<dt>Sets at that limit</dt><dd>{at_cap}</dd></dl></section>')


def signals_section(live):
    rows = [[card_link(x["product_id"], x["card"]), esc(x["set_name"]), esc(x["printing"]),
             esc(x["rule"]), money(x["price"]),
             '<span class="tag buy">Bought</span>' if x["bought"] else
             esc(SKIP_LABELS.get(x["skip_reason"], x["skip_reason"])), esc(x["detail"])]
            for x in live["signals"]]
    return f"""<section><h2>Today's signals</h2>{table(
        ["Card", "Set", "Printing", "Rule", "Price", "Result", "Why it fired"], rows,
        "No signals today.", numeric=(4,))}</section>"""


def scoreboard_section(live):
    rows = [[esc(s["rule"]), str(s["trades"]), str(s["open"]), pct(s["win_rate"], False),
             f'<span{tone(s["avg_return"])}>{pct(s["avg_return"])}</span>']
            for s in live["scoreboard"]] or \
           [[esc(r), "0", "0", "–", "–"] for r in config.RULE_PRIORITY]
    return f"""<section class="tight"><h2>Rule scoreboard</h2>{table(
        ["Rule", "Closed trades", "Open", "Win rate", "Avg return"], rows, "",
        numeric=(1, 2, 3, 4))}</section>"""


def health_section(h):
    if not h:
        return '<section><h2>Data health</h2><p class="empty">No price data found.</p></section>'
    failed = ", ".join(map(str, h["failed_sets"])) or "none"
    problems = "; ".join(f"{esc(x['date'])} {esc(x['status'])}" for x in h["recent_problems"])
    return (f'<section><h2>Data health</h2><dl class="health"><dt>Last fetch</dt>'
            f'<dd>{esc(h["last_fetch_date"])} ({esc(h["source"])})</dd><dt>Rows fetched</dt>'
            f'<dd>{h["rows_fetched"]:,} ({h["rows_stored"]:,} stored at $5+)</dd>'
            f'<dt>Sets</dt><dd>{h["sets"]}</dd><dt>Failed sets</dt><dd>{esc(failed)}</dd>'
            + (f'<dt>Recent fetch problems</dt><dd>{problems}</dd>' if problems else "")
            + "</dl></section>")


def render_live(p, backend=False):
    """The live record. backend=False is the video page; True adds the back-end sections."""
    live = p["live"]
    parts = [header_section(p, backend)]
    if backend:
        parts.append(limits_section(live))
    parts += [equity_section(live["equity"], backend), positions_section(live, backend)]
    if backend:
        parts.append(sell_levels_section(live))
    parts.append(closed_section(live, backend))
    if backend:
        parts += [signals_section(live), scoreboard_section(live)]
    if backend:
        parts += [retired_section(p), health_section(p["health"])]
    return "\n".join(part for part in parts if part) + "\n"


def render_backtest(bt):
    if not bt:
        return ""
    windows = bt["windows"]
    by_window = [[esc(WINDOW_LABELS.get(k, k)), f"{esc(w['window'][0])} – {esc(w['window'][1])}",
                  f'<span{tone(w["bot_return"])}>{pct(w["bot_return"])}</span>',
                  f'<span{tone(w["benchmark_return"])}>{pct(w["benchmark_return"])}</span>',
                  f'<span{tone(w["excess_return"])}>{w["excess_return"] * 100:+.1f} pts</span>',
                  pct(w["bot_max_drawdown"]), pct(w["benchmark_max_drawdown"])]
                 for k, w in windows.items()]
    rule_tables = []
    for rule in config.RULE_PRIORITY:
        rows = []
        for k, w in windows.items():
            r = w["rules"].get(rule)
            if not r:
                continue
            hold = "–" if r["avg_hold_days"] is None else f"{r['avg_hold_days']:.0f}d"
            rows.append([esc(WINDOW_LABELS.get(k, k)), str(r["closed_trades"]),
                         pct(r["win_rate"], False), pct(r["avg_return"]), pct(r["median_return"]),
                         hold, f'<span{tone(r["avg_return_vs_benchmark"])}>'
                               f'{pct(r["avg_return_vs_benchmark"])}</span>',
                         f'{r["signals_fired"]:,}', str(r["bought"])])
        rule_tables.append(f"<h3>Rule {esc(rule)}</h3>" + table(
            ["Window", "Closed", "Win rate", "Avg return", "Median", "Avg hold", "Avg vs benchmark",
             "Signals", "Bought"], rows, "No data.", numeric=(1, 2, 3, 4, 5, 6, 7, 8)))
    return f"""
<section class="backtest" aria-labelledby="bt-title">
  <h2 id="bt-title">Backtest, not live results</h2>
  <p class="hint">A replay of the frozen rules over archived prices ({esc(windows['full']['window'][0])}
  to {esc(windows['full']['window'][1])}), frozen on {esc(bt.get('frozen_on'))}. Every window starts fresh
  with $1,000 for both the bot and the benchmark. None of these trades are in the live record above.
  About 59 delisted cards in the $20–$200 range are missing from the archive's metadata and are excluded,
  which slightly flatters these results.</p>
  <h3>Bot vs benchmark by window</h3>
  {table(["Window", "Dates", "Bot", "Benchmark", "Bot vs benchmark", "Bot max drawdown",
          "Benchmark max drawdown"], by_window, "No data.", numeric=(2, 3, 4, 5, 6))}
  {"".join(rule_tables)}
  <p class="hint">Avg vs benchmark: each trade's return minus the benchmark's return over the same days.</p>
</section>
"""


CSS = """
:root{--bg:#f6f7f9;--panel:#fff;--text:#16181d;--muted:#5d6470;--line:#e3e6eb;--accent:#d63c2f;
--up:#13804a;--down:#c0352a;--tag:#eef0f3;--bt:#fff8e6;--bt-line:#e8c66a;--bot:#d63c2f;--bench:#5b6b82}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#111317;--panel:#1a1d23;
--text:#e9ebef;--muted:#9aa3b1;--line:#2b3039;--up:#4cc483;--down:#ff7b6e;--tag:#262a32;--bt:#231f12;
--bt-line:#7a6326;--bot:#ff6b5e;--bench:#9fb0c8}}
:root[data-theme="dark"]{--bg:#111317;--panel:#1a1d23;--text:#e9ebef;--muted:#9aa3b1;--line:#2b3039;
--up:#4cc483;--down:#ff7b6e;--tag:#262a32;--bt:#231f12;--bt-line:#7a6326;--bot:#ff6b5e;--bench:#9fb0c8}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 -apple-system,BlinkMacSystemFont,
"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:1100px;margin:0 auto;padding:16px}
h1{margin:0;font-size:1.6rem;letter-spacing:-.01em}
h2{margin:0 0 6px;font-size:1.15rem}
h3{margin:18px 0 6px;font-size:1rem}
section,.top{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin:0 0 14px}
.tagline{margin:4px 0 0;font-size:1rem}
.badge{display:inline-block;margin:8px 0 0;padding:2px 10px;border-radius:999px;background:var(--accent);
color:#fff;font-size:.85rem;font-weight:600}
.status,.hint{color:var(--muted);margin:6px 0 10px;font-size:.9rem}
.tagline,.status,.hint,.health dd,footer{overflow-wrap:anywhere}
main,section,.top,.scroll{min-width:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:12px}
.stat{border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.label{color:var(--muted);font-size:.8rem}
.value{font-size:1.3rem;font-weight:650;font-variant-numeric:tabular-nums}
.up{color:var(--up)}.down{color:var(--down)}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{width:100%;border-collapse:collapse;font-size:.88rem}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-weight:600;font-size:.8rem}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
td:last-child{white-space:normal;min-width:160px}
.tight td:last-child{white-space:nowrap;min-width:0}
.daily th,.daily td{padding:7px 6px}
.daily th{white-space:normal;vertical-align:bottom}
a{color:inherit;text-decoration-color:var(--muted)}
.empty{color:var(--muted);font-style:italic;margin:6px 0}
.tag{display:inline-block;padding:0 6px;border-radius:6px;background:var(--tag);font-size:.75rem}
.card{display:flex;align-items:center;gap:10px}
.thumb{flex:none;width:46px;height:64px;border-radius:3px;background:var(--tag);cursor:zoom-in}
.lightbox{position:fixed;inset:0;z-index:50;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(12,14,18,.8);cursor:zoom-out}
.lightbox[hidden]{display:none}
.lightbox img{width:min(92vw,calc(min(86vh,620px)*200/278));height:auto;aspect-ratio:200/278;border-radius:14px;box-shadow:0 14px 44px rgba(0,0,0,.55);cursor:default}
.tag.buy{background:var(--up);color:#fff}
.chart{position:relative;height:280px}
.health{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:0}
.health dt{color:var(--muted)}.health dd{margin:0}
.backtest{background:var(--bt);border:2px dashed var(--bt-line)}
.backtest h2{text-transform:uppercase;letter-spacing:.04em}
footer{color:var(--muted);font-size:.8rem;text-align:center;padding:8px 0 24px}
"""

# Click a card picture to enlarge it; click anywhere outside the enlarged card
# (or press Escape) to put it back. The small picture is shown at once and the
# sharper one swaps in when it has loaded.
LIGHTBOX_JS = """
(function () {
  var box = document.getElementById('lightbox');
  if (!box) return;
  var big = box.querySelector('img');
  var current = null;
  function isThumb(el) { return el && el.classList && el.classList.contains('thumb'); }
  function open(thumb) {
    current = thumb;
    big.alt = thumb.getAttribute('data-name') || '';
    big.src = thumb.currentSrc || thumb.src;
    var large = thumb.getAttribute('data-large');
    if (large) {
      var sharp = new Image();
      sharp.referrerPolicy = 'no-referrer';
      sharp.onload = function () { if (current === thumb) big.src = large; };
      sharp.src = large;
    }
    box.hidden = false;
  }
  function close() { current = null; box.hidden = true; big.removeAttribute('src'); }
  document.addEventListener('click', function (e) {
    if (isThumb(e.target)) { open(e.target); return; }
    if (!box.hidden && e.target !== big) close();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !box.hidden) { close(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && isThumb(e.target)) { e.preventDefault(); open(e.target); }
  });
})();
"""

CHART_JS = """
(function(){
  var data = JSON.parse(document.getElementById('dashboard-data').textContent);
  var eq = data.live.equity, el = document.getElementById('equity');
  if (!eq.length || !el || !window.Chart) return;
  var css = getComputedStyle(document.documentElement);
  var bot = css.getPropertyValue('--bot').trim(), bench = css.getPropertyValue('--bench').trim();
  new Chart(el, {type: 'line', data: {labels: eq.map(function(r){return r[0];}), datasets: [
    {label: 'Bot', data: eq.map(function(r){return r[1];}), borderColor: bot, pointRadius: 0, borderWidth: 2},
    {label: 'Benchmark', data: eq.map(function(r){return r[2];}), borderColor: bench, pointRadius: 0, borderWidth: 2}]},
    options: {maintainAspectRatio: false, interaction: {mode: 'index', intersect: false},
      scales: {y: {ticks: {callback: function(v){return '$' + v;}}}}}});
})();
"""


def render_html(payload, backend=False):
    """One page. backend=False: the video page. True: the back end, with the backtest."""
    data = json.dumps(payload, default=str).replace("</", "<\\/")
    title = f"{config.SITE_TITLE} back end" if backend else config.SITE_TITLE
    robots = '\n<meta name="robots" content="noindex">' if backend else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>{robots}
<meta name="description" content="A Pokémon card paper-trading bot on daily TCGplayer prices. Paper trading; returns before fees.">
<style>{CSS}</style>
</head>
<body>
<main>
{render_live(payload, backend)}
{render_backtest(payload["backtest"]) if backend else ""}
<footer>Built {esc(payload["built_at"])} · Prices from TCGCSV (TCGplayer market prices) · Paper trading, no real purchases · <a href="{esc(config.REPO_URL)}">Source on GitHub</a></footer>
</main>
<div class="lightbox" id="lightbox" hidden><img alt="" referrerpolicy="no-referrer"></div>
<script id="dashboard-data" type="application/json">{data}</script>
<script>{LIGHTBOX_JS}</script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<script>{CHART_JS}</script>
</body>
</html>
"""


# --- deals page ---------------------------------------------------------------
# A second static page. Its data (site/deals.json) changes many times a day,
# far more often than this site is deployed, so the page loads the file from
# the repository first and falls back to the copy deployed beside it. Every
# value from a listing is written with textContent, never as HTML.

DEALS_CSS = """
.deal{border:1px solid var(--line);border-radius:12px;padding:12px;margin:0 0 12px;display:grid;
grid-template-columns:84px 1fr;gap:12px}
.deal.noimg{grid-template-columns:1fr}
.deal img{width:84px;height:116px;object-fit:cover;border-radius:8px;background:var(--tag)}
.deal h3{margin:0;font-size:1.05rem}
.sub{color:var(--muted);font-size:.85rem;margin:2px 0 8px;overflow-wrap:anywhere}
.nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(88px,1fr));gap:8px;margin:0 0 8px}
.nums>div{border:1px solid var(--line);border-radius:8px;padding:6px 8px}
.nums .label{font-size:.72rem}.nums .value{font-size:1.05rem}
.why{margin:0 0 8px;font-size:.92rem}
.flag{margin:0 0 6px;font-size:.85rem;color:var(--down)}
.go{display:block;text-align:center;padding:12px;border-radius:10px;background:var(--accent);
color:#fff;font-weight:650;text-decoration:none;font-size:1rem}
.meta{color:var(--muted);font-size:.75rem;margin:8px 0 0;overflow-wrap:anywhere}
.verdict{margin:12px 0 0;padding:10px 12px;border-radius:10px;background:var(--tag);font-weight:600}
details summary{cursor:pointer;color:var(--muted);margin:0 0 10px}
"""

DEALS_JS = r"""
(function(){
  var SOURCES = __SOURCES__;
  function $(id){ return document.getElementById(id); }
  function el(tag, cls, text){
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function money(x){
    if (x === null || x === undefined) return '\u2013';
    return '$' + Number(x).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  }
  function signed(x){ return (x >= 0 ? '+' : '\u2212') + money(Math.abs(x)); }
  function pct(x, digits){
    if (x === null || x === undefined) return '\u2013';
    return (x >= 0 ? '+' : '\u2212') + Math.abs(x * 100).toFixed(digits === undefined ? 1 : digits) + '%';
  }
  function https(url){ return (typeof url === 'string' && url.indexOf('https://') === 0) ? url : null; }
  function when(iso){
    if (!iso) return 'never';
    var d = new Date(iso);
    if (isNaN(d)) return iso;
    var mins = Math.round((Date.now() - d.getTime()) / 60000);
    var rel = mins < 1 ? 'just now' : mins < 60 ? mins + ' min ago'
      : mins < 1440 ? Math.round(mins / 60) + ' h ago' : Math.round(mins / 1440) + ' d ago';
    return d.toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}) + ' (' + rel + ')';
  }
  function stat(label, value, tone){
    var box = el('div', 'stat');
    box.appendChild(el('div', 'label', label));
    box.appendChild(el('div', 'value' + (tone ? ' ' + tone : ''), value));
    return box;
  }
  function tone(x){ return x > 0 ? 'up' : x < 0 ? 'down' : ''; }
  function num(label, value, cls){
    var box = el('div');
    box.appendChild(el('div', 'label', label));
    box.appendChild(el('div', 'value' + (cls ? ' ' + cls : ''), value));
    return box;
  }
  function table(headers, rows, empty, numeric){
    if (!rows.length) return el('p', 'empty', empty);
    var wrap = el('div', 'scroll'), t = el('table'), head = el('tr');
    headers.forEach(function(h, i){
      head.appendChild(el('th', numeric.indexOf(i) >= 0 ? 'num' : '', h));
    });
    var thead = el('thead'); thead.appendChild(head); t.appendChild(thead);
    var body = el('tbody');
    rows.forEach(function(r){
      var tr = el('tr');
      r.forEach(function(c, i){
        var td = el('td', numeric.indexOf(i) >= 0 ? 'num' : '');
        if (c && c.nodeType) td.appendChild(c); else td.textContent = c;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    t.appendChild(body); wrap.appendChild(t);
    return wrap;
  }
  function link(url, text){
    var u = https(url);
    if (!u) return el('span', '', text);
    var a = el('a', '', text);
    a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer';
    return a;
  }

  function dealCard(d, freshMinutes){
    var img = d.source === 'ebay' ? https(d.image) : null;
    var card = el('article', 'deal' + (img ? '' : ' noimg'));
    if (img){
      var pic = el('img'); pic.src = img; pic.alt = ''; pic.loading = 'lazy';
      pic.referrerPolicy = 'no-referrer';
      card.appendChild(pic);
    }
    var body = el('div');
    body.appendChild(el('h3', '', d.card.name));
    body.appendChild(el('p', 'sub', [d.card.set, d.card.printing, '#' + d.card.number].join(' \u00b7 ')));
    var ageMin = (Date.now() - new Date(d.found_at).getTime()) / 60000;
    var stale = d.source === 'shopify' && !(ageMin <= freshMinutes);
    if (stale){
      body.appendChild(el('p', 'why', 'Found under market at a Shopify store ' + when(d.found_at) +
        '. Shopify prices are only shown while under ' + freshMinutes +
        ' minutes old: open the listing for the current price.'));
    } else {
      var nums = el('div', 'nums');
      nums.appendChild(num('All-in', money(d.cost)));
      nums.appendChild(num('Market', money(d.market)));
      nums.appendChild(num('Profit', signed(d.profit), tone(d.profit)));
      nums.appendChild(num('Return', pct(d.roi, 0), tone(d.roi)));
      body.appendChild(nums);
      body.appendChild(el('p', 'why', d.reasoning));
    }
    if (!stale) (d.flags || []).forEach(function(f){ body.appendChild(el('p', 'flag', f)); });
    body.appendChild(el('p', 'sub', 'Listing title: ' + d.title));
    var url = https(d.url);
    if (url){
      var where = d.source === 'ebay' ? 'eBay' : (d.store || 'the store');
      var go = el('a', 'go', 'Open on ' + where);
      go.href = url; go.target = '_blank'; go.rel = 'noopener noreferrer';
      body.appendChild(go);
    }
    body.appendChild(el('p', 'meta', 'Found ' + when(d.found_at) + ' \u00b7 paper: ' +
      (d.paper || 'n/a') + ' \u00b7 ID ' + d.id));
    card.appendChild(body);
    return card;
  }

  function render(data){
    var s = data.summary || {}, scan = data.scan || {}, a = data.assumptions || {};
    var ledger = data.ledger || {positions: [], closed: []};
    var stats = $('stats'); stats.textContent = '';
    stats.appendChild(stat('Paper value', money(s.total), tone(s.return)));
    stats.appendChild(stat('Paper return', pct(s.return), tone(s.return)));
    stats.appendChild(stat('Buy-and-hold', pct(s.benchmark_return), tone(s.benchmark_return)));
    stats.appendChild(stat('Closed trades', (s.closed || 0) + ' (' + (s.wins || 0) + ' won)'));
    stats.appendChild(stat('Open copies', String(s.open || 0)));
    stats.appendChild(stat('Voided', String(s.voided || 0)));
    $('verdict').textContent = s.verdict || 'No scan has run yet.';

    var health = $('health'); health.textContent = '';
    [['eBay', (scan.ebay || {}).status], ['Shopify stores', (scan.shopify || {}).status],
     ['Watchlist', (scan.watchlist_cards || 0) + ' cards, prices as of ' + (scan.watchlist_as_of || '\u2013')],
     ['Last saved', when(data.updated_at)]].forEach(function(row){
      health.appendChild(el('dt', '', row[0]));
      health.appendChild(el('dd', '', row[1] || '\u2013'));
    });

    var fresh = a.shop_price_fresh_minutes || 10;
    var good = (data.deals || []).filter(function(d){ return d.status === 'deal'; });
    var odd = (data.deals || []).filter(function(d){ return d.status !== 'deal'; });
    var list = $('deals'); list.textContent = '';
    if (!good.length) list.appendChild(el('p', 'empty', 'No deals in the last 24 hours.'));
    good.forEach(function(d){ list.appendChild(dealCard(d, fresh)); });
    var oddBox = $('odd'); oddBox.textContent = '';
    if (odd.length){
      var det = el('details');
      det.appendChild(el('summary', '', odd.length + ' too good to be true (not paper-bought)'));
      odd.forEach(function(d){ det.appendChild(dealCard(d, fresh)); });
      oddBox.appendChild(det);
    }

    var open = (ledger.positions || []).map(function(p){
      var now = p.last_market * (1 - (a.sell_fee_rate || 0)) - (a.sell_fixed_cost || 0);
      var span = el('span', tone(now - p.cost), signed(now - p.cost));
      return [link(p.url, p.name), p.set, p.printing, (p.bought_at || '').slice(0, 10),
              money(p.cost), money(p.last_market), span];
    });
    var openBox = $('open'); openBox.textContent = '';
    openBox.appendChild(table(['Card', 'Set', 'Printing', 'Bought', 'All-in cost', 'Market now',
      'If sold now'], open, 'No open paper positions.', [4, 5, 6]));

    var closed = (ledger.closed || []).slice().reverse().map(function(t){
      return [link(t.url, t.name), t.set, (t.bought_at || '').slice(0, 10),
              (t.sold_at || '').slice(0, 10), money(t.cost), money(t.proceeds),
              el('span', tone(t.profit), signed(t.profit)),
              el('span', tone(t.return_pct), pct(t.return_pct))];
    });
    var closedBox = $('closed'); closedBox.textContent = '';
    closedBox.appendChild(table(['Card', 'Set', 'Bought', 'Sold', 'All-in cost', 'Kept after fees',
      'Profit', 'Return'], closed, 'No closed paper trades yet.', [4, 5, 6, 7]));

    $('rules').textContent = 'A deal must clear ' + money(a.min_profit) + ' and ' +
      Math.round((a.min_roi || 0) * 100) + '% after ' + Math.round((a.sell_fee_rate || 0) * 100) +
      '% selling fees, ' + money(a.sell_fixed_cost) + ' per sale, and ' +
      Math.round((a.buy_tax_rate || 0) * 100) + '% sales tax on the buy. Paper copies are sold ' +
      (a.hold_days || 0) + ' days later at that day\u2019s market price.';
  }

  function load(i){
    if (i >= SOURCES.length){
      $('verdict').textContent = 'No scan results yet. They appear after the first scan saves.';
      return;
    }
    fetch(SOURCES[i], {cache: 'no-store'})
      .then(function(r){ if (!r.ok) throw new Error('missing'); return r.json(); })
      .then(render)
      .catch(function(){ load(i + 1); });
  }
  load(0);
})();
"""


def deals_sources():
    raw = config.REPO_URL.replace("https://github.com/", "https://raw.githubusercontent.com/")
    return [f"{raw}/{config.DEFAULT_BRANCH}/{config.DEALS_STATE_PATH}",
            os.path.basename(config.DEALS_STATE_PATH)]


def render_deals_html(built_at):
    script = DEALS_JS.replace("__SOURCES__", json.dumps(deals_sources()))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pokémon Sniper: deals</title>
<meta name="description" content="Pokémon cards listed under market right now, with the maths. Paper trading; nothing is bought automatically.">
<style>{CSS}{DEALS_CSS}</style>
</head>
<body>
<main>
<header class="top">
  <h1>Deals under market</h1>
  <p class="tagline">Real eBay and Shopify listings priced below TCGplayer market after fees. You open the listing and decide; the bot only keeps score with pretend money.</p>
  <p class="badge">Paper trading. Nothing is bought automatically.</p>
  <p class="status"><a href="index.html">Back to the trading bot</a></p>
  <div class="stats" id="stats"></div>
  <p class="verdict" id="verdict">Loading…</p>
</header>
<section><h2>Deals from the last 24 hours</h2>
<p class="hint">Newest scan first. Listings go fast: a link may already be sold.</p>
<div id="deals"></div><div id="odd"></div></section>
<section><h2>Paper positions</h2><div id="open"></div></section>
<section><h2>Closed paper trades</h2><div id="closed"></div>
<p class="hint" id="rules"></p>
<p class="hint">Paper results assume every alert was the right card in near-mint shape and that you got there first. To strike one that was not real, add its ID to data/deal_voids.txt.</p></section>
<section><h2>Scanner health</h2><dl class="health" id="health"></dl></section>
<footer>Page built {esc(built_at)} · Market prices from TCGCSV (TCGplayer) · Listings from eBay's Browse API and Shopify's catalog search · <a href="{esc(config.REPO_URL)}">Source on GitHub</a></footer>
</main>
<script>{script}</script>
</body>
</html>
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger-db", default=config.SNIPER_DB_PATH)
    parser.add_argument("--prices-db", default=config.PRICES_DB_PATH)
    parser.add_argument("--backtest", default=config.BACKTEST_FROZEN_PATH)
    parser.add_argument("--out", default=config.SITE_DIR)
    args = parser.parse_args(argv)
    from datetime import datetime, timezone
    payload = build_payload(args.ledger_db, args.prices_db, args.backtest,
                            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "dashboard.json"), "w") as f:
        json.dump(payload, f, indent=2, default=str)
    with open(os.path.join(args.out, "index.html"), "w") as f:
        f.write(render_html(payload))
    with open(os.path.join(args.out, "backend.html"), "w") as f:
        f.write(render_html(payload, backend=True))
    if config.DEALS_ENABLED:
        with open(os.path.join(args.out, "deals.html"), "w") as f:
            f.write(render_deals_html(payload["built_at"]))
    print(f"Wrote {args.out}/index.html, {args.out}/backend.html and {args.out}/dashboard.json "
          f"(live started: {payload['live']['started']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
