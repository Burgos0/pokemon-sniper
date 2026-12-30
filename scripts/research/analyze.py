"""Score the sell-rule grid (research only). Run after `sell_search.py search`:
  python scripts/research/analyze.py > scripts/research/analysis.md
"""
import json
import os
import pickle
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sell_search as ss  # noqa: E402  (also puts the repo root on the path)

med = statistics.median
D = ss.load()
grid = pickle.load(open(os.path.join(ss.OUT_DIR, "grid.pkl"), "rb"))
ROLL = [w for w in D["windows"] if w.startswith("roll_")]
YEARS = ["2024", "2025", "2026"]
OUT = []


def say(*a):
    OUT.append(" ".join(str(x) for x in a))


def pts(x):
    return f"{x * 100:+.1f}"


def stats(res, cur):
    s = {y: res[y]["lead"] for y in YEARS}
    s["roll_wins"] = sum(res[w]["lead"] > 0 for w in ROLL)
    s["roll_med"] = med(res[w]["lead"] for w in ROLL)
    s["roll_worst"] = min(res[w]["lead"] for w in ROLL)
    s["min_year"] = min(s[y] for y in YEARS)
    s["full"] = res["full"]["lead"]
    s["sells_yr"] = res["full"]["sells_per_year"]
    s["dd"] = min(res[w]["max_dd"] for w in YEARS)
    s["dd_full"] = res["full"]["max_dd"]
    s["idle"] = med(res[w]["idle"] for w in ROLL)
    s["avg_sell"] = res["full"]["avg_sell"]
    if cur is not None:
        s["beats_cur_years"] = sum(res[y]["bot_end"] > cur[y]["bot_end"] + 1e-9 for y in YEARS)
        s["beats_cur_roll"] = sum(res[w]["bot_end"] > cur[w]["bot_end"] + 1e-9 for w in ROLL)
        s["better"] = s["beats_cur_years"] == 3 or s["beats_cur_roll"] >= 15
    return s


def rank_avg(table, keys):
    """Average rank (1 = best) over the given score keys."""
    ranks = {p: 0.0 for p in table}
    for k in keys:
        order = sorted(table, key=lambda p: -table[p][k])
        for i, p in enumerate(order):
            ranks[p] += (i + 1) / len(keys)
    return ranks


# --- neighbours: one setting moved one step ---------------------------------
TP_ORDER = [0.40, 0.60, 1.00, None]
HS_ORDER = [-0.20, -0.30, None]
TIMER_ORDER = ss.TIMERS
ACTS, DROPS = (0.20, 0.30, 0.50), (0.10, 0.15, 0.20, 0.25)


def trail_neighbours(t):
    if t is None:
        return [(0.50, 0.25)]
    a, d = ACTS.index(t[0]), DROPS.index(t[1])
    out = [(ACTS[a + da], DROPS[d]) for da in (-1, 1) if 0 <= a + da < 3]
    out += [(ACTS[a], DROPS[d + dd]) for dd in (-1, 1) if 0 <= d + dd < 4]
    if t == (0.50, 0.25):
        out.append(None)
    return out


def step(order, v):
    i = order.index(v)
    return [order[i + k] for k in (-1, 1) if 0 <= i + k < len(order)]


def neighbours(p):
    tp, tr, hs, ti = p
    return ([(x, tr, hs, ti) for x in step(TP_ORDER, tp)]
            + [(tp, x, hs, ti) for x in trail_neighbours(tr)]
            + [(tp, tr, x, ti) for x in step(HS_ORDER, hs)]
            + [(tp, tr, hs, x) for x in step(TIMER_ORDER, ti)])


def analyse(fee):
    res = grid[fee]
    cur = res[ss.CURRENT]
    T = {p: stats(r, cur) for p, r in res.items()}
    ra = rank_avg(T, YEARS + ["roll_med"])
    for p in T:
        T[p]["rank_avg"] = ra[p]
    for p in T:
        nb = neighbours(p)
        T[p]["nb_min_year"] = med(T[q]["min_year"] for q in nb)
        T[p]["nb_roll_wins"] = med(T[q]["roll_wins"] for q in nb)
        T[p]["nb_rank_avg"] = med(T[q]["rank_avg"] for q in nb)
    return T


def row(p, s):
    return (f"| {ss.label(p)} | {pts(s['2024'])} | {pts(s['2025'])} | {pts(s['2026'])} | "
            f"{s['roll_wins']}/20 | {pts(s['roll_med'])} | {s['sells_yr']:.0f} | "
            f"{s['dd'] * 100:.0f}% | {s['idle'] * 100:.0f}% | "
            f"{s.get('beats_cur_years', '-')}/3, {s.get('beats_cur_roll', '-')}/20 | "
            f"{'yes' if s.get('better') else 'no'} | {s['nb_rank_avg']:.0f} |")


HDR = ("| Sell rule | 2024 | 2025 | 2026 | Rolling wins | Rolling median | Sells/yr | "
       "Worst DD (yr) | Idle | Beats current (yrs, rolling) | Better? | Neighbor rank |\n"
       "|---|---|---|---|---|---|---|---|---|---|---|---|")

for fee in (0.10, 0.0):
    T = analyse(fee)
    order = sorted(T, key=lambda p: T[p]["rank_avg"])
    say(f"\n## Grid at {fee:.0%}: top 10 by average rank (2024, 2025, 2026 leads, rolling median)")
    say(HDR)
    for p in order[:10]:
        say(row(p, T[p]))
    say("current:", "rank", order.index(ss.CURRENT) + 1)
    say(row(ss.CURRENT, T[ss.CURRENT]))
    never = (None, None, None, None)
    say("never sell: rank", order.index(never) + 1)
    say(row(never, T[never]))
    beats_hold_all = [p for p in T if T[p]["min_year"] > 0]
    say(f"combos ahead of holding in all 3 years: {len(beats_hold_all)}; "
        f"in >=15/20 rolling: {sum(T[p]['roll_wins'] >= 15 for p in T)}")
    better = [p for p in T if T[p].get("better") and p != ss.CURRENT]
    say(f"'better' than current (3/3 years or >=15/20 rolling vs current): {len(better)}")
    if fee == 0.10:
        T10, order10 = T, order
        say("better list (by rank):")
        for p in sorted(better, key=lambda p: T[p]["rank_avg"])[:25]:
            say(row(p, T[p]))
        # best per year
        say("\n### Best per year")
        for y in YEARS + ["roll_med"]:
            b = max(T, key=lambda p: T[p][y])
            say(f"{y}: {ss.label(b)} lead {pts(T[b][y])}")
        # by timer
        say("\n### By timer")
        say("| Timer | Best rule in family | Best rank | Median 2024 | Median 2025 | Median 2026 "
            "| Median rolling wins | Median sells/yr | Ahead all 3 yrs |")
        say("|---|---|---|---|---|---|---|---|---|")
        for ti in ss.TIMERS:
            fam = [p for p in T if p[3] == ti]
            b = min(fam, key=lambda p: T[p]["rank_avg"])
            say(f"| {ti or 'none'} | {ss.label(b)} | {order.index(b) + 1} | "
                f"{pts(med(T[p]['2024'] for p in fam))} | {pts(med(T[p]['2025'] for p in fam))} | "
                f"{pts(med(T[p]['2026'] for p in fam))} | {med(T[p]['roll_wins'] for p in fam):.0f} | "
                f"{med(T[p]['sells_yr'] for p in fam):.0f} | "
                f"{sum(T[p]['min_year'] > 0 for p in fam)}/{len(fam)} |")
        # walk-forward
        say("\n### Walk-forward (choose on 2024+2025 only)")
        ra2 = rank_avg(T, ["2024", "2025"])
        pick = min(T, key=lambda p: ra2[p])
        by26 = sorted(T, key=lambda p: -T[p]["2026"])
        say(f"best combo on 2024+2025: {ss.label(pick)} -> 2026 lead {pts(T[pick]['2026'])}, "
            f"rank {by26.index(pick) + 1}/{len(T)} in 2026; current 2026 rank "
            f"{by26.index(ss.CURRENT) + 1} lead {pts(T[ss.CURRENT]['2026'])}")
        top10_train = sorted(T, key=lambda p: ra2[p])[:10]
        say("top 10 on 2024+2025, their 2026 ranks:",
            [by26.index(p) + 1 for p in top10_train])
        fams = {}
        for ti in ss.TIMERS:
            fam = [p for p in T if p[3] == ti]
            fams[ti] = (med((T[p]["2024"] + T[p]["2025"]) / 2 for p in fam),
                        med(T[p]["2026"] for p in fam))
        train = sorted(fams, key=lambda k: -fams[k][0])
        test = sorted(fams, key=lambda k: -fams[k][1])
        say("timer families ranked on 2024+2025:", [(k or "none", pts(fams[k][0])) for k in train])
        say("timer families ranked on 2026:", [(k or "none", pts(fams[k][1])) for k in test])
        say(f"family picked on 2024+2025: timer {train[0] or 'none'} -> ranks "
            f"{test.index(train[0]) + 1}/{len(test)} in 2026")
        # structure family: which parts the rule has
        def struct(p):
            return (p[0] is not None, p[1] is not None, p[2] is not None, p[3])
        sf = {}
        for p in T:
            sf.setdefault(struct(p), []).append(p)
        sfs = {k: (med((T[p]["2024"] + T[p]["2025"]) / 2 for p in v), med(T[p]["2026"] for p in v))
               for k, v in sf.items()}
        tr_ = sorted(sfs, key=lambda k: -sfs[k][0])
        te_ = sorted(sfs, key=lambda k: -sfs[k][1])
        say(f"structure families (TP?, trail?, stop?, timer): {len(sfs)}; best on 2024+2025: "
            f"{tr_[0]} -> rank {te_.index(tr_[0]) + 1}/{len(te_)} in 2026; top 5 train ranks in 2026:",
            [te_.index(k) + 1 for k in tr_[:5]])
        # robust picks: good neighbours
        say("\n### Robust: top 10 by neighbour median rank (own rank in brackets)")
        rob = sorted(T, key=lambda p: (T[p]["nb_rank_avg"] + T[p]["rank_avg"]) / 2)
        for p in rob[:10]:
            say(row(p, T[p]), f"own rank {order.index(p) + 1}")
        json.dump({ss.label(p): {k: v for k, v in T[p].items()} for p in T},
                  open(os.path.join(ss.OUT_DIR, "scores_fee10.json"), "w"), indent=1, default=float)

# 13% rerun of top 3 (+ current)
say("\n## 13% fee: top 3 at 10% plus current")
top3 = order10[:3]
r13 = {p: {w: ss.simulate(D, w, p, 0.13) for w in D["windows"]} for p in top3 + [ss.CURRENT]}
cur13 = r13[ss.CURRENT]
S13 = {p: stats(r, cur13) for p, r in r13.items()}
ra13 = rank_avg(S13, YEARS + ["roll_med"])
for p in sorted(S13, key=lambda p: ra13[p]):
    s = S13[p]
    say(f"| {ss.label(p)} | 10% rank {order10.index(p) + 1} | {pts(s['2024'])} | {pts(s['2025'])} | "
        f"{pts(s['2026'])} | {s['roll_wins']}/20 | {pts(s['roll_med'])} | "
        f"beats current {s['beats_cur_years']}/3 yrs, {s['beats_cur_roll']}/20 rolling |")
pickle.dump({"top3": top3, "r13": r13}, open(os.path.join(ss.OUT_DIR, "r13.pkl"), "wb"))

# A 365-day timer never fires inside a one-year window, so 365d and "none" score
# the same there. Rerun the top 3 *distinct* rules, ranked in the whole grid at 13%.
say("\n## 13% fee: the whole grid, top 3 distinct rules at 10% plus current")
distinct = []
for p in order10:
    if (p[0], p[1], p[2]) not in {(q[0], q[1], q[2]) for q in distinct}:
        distinct.append(p)
    if len(distinct) == 3:
        break
g13 = ss.run_grid(D, ss.GRID, 0.13)
T13 = {p: stats(r, g13[ss.CURRENT]) for p, r in g13.items()}
ra = rank_avg(T13, YEARS + ["roll_med"])
order13 = sorted(T13, key=lambda p: ra[p])
for p in distinct + [ss.CURRENT]:
    s = T13[p]
    say(f"| {ss.label(p)} | 10% rank {order10.index(p) + 1} | 13% rank {order13.index(p) + 1} | "
        f"{pts(s['2024'])} | {pts(s['2025'])} | {pts(s['2026'])} | {s['roll_wins']}/20 | "
        f"{pts(s['roll_med'])} |")
say("top 5 at 13%:", "; ".join(ss.label(p) for p in order13[:5]))
say(f"at 13%: ahead of holding all 3 years: {sum(T13[p]['min_year'] > 0 for p in T13)}; "
    f">=15/20 rolling: {sum(T13[p]['roll_wins'] >= 15 for p in T13)}; "
    f"most rolling wins: {max(T13[p]['roll_wins'] for p in T13)}")
print("\n".join(OUT))
