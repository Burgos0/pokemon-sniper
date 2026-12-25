import unittest

from sniper import config
from sniper.deals import notify
from sniper.deals.score import economics, evaluate, net_sale_value

CARD = {"product_id": 1, "printing": "Holofoil", "name": "Mega Absol ex - 180/132",
        "set": "ME01: Mega Evolution", "number": "180/132", "market": 100.0, "siblings": []}


def listing(price, shipping=0.0, **kw):
    base = {"id": "ebay:v1|1|0", "source": "ebay", "title": "Mega Absol ex 180/132",
            "url": "https://www.ebay.com/itm/1", "image": "https://i.ebayimg.com/x.jpg",
            "price": price, "shipping": shipping, "created": "2026-12-24T20:00:00.000Z",
            "feedback_pct": 99.8, "feedback_score": 2341, "best_offer": False, "store": None}
    base.update(kw)
    return base


class EconomicsTests(unittest.TestCase):
    def test_every_cost_is_counted(self):
        # Defaults: 10% tax on the buy, 13% fees and $1.50 on the sale.
        e = economics(60.00, 2.00, 100.00)
        self.assertEqual(e["tax"], 6.20)
        self.assertEqual(e["cost"], 68.20)
        self.assertEqual(e["net_sale"], 85.50)
        self.assertEqual(e["profit"], 17.30)
        self.assertAlmostEqual(e["roi"], 17.30 / 68.20, places=4)
        self.assertAlmostEqual(e["discount"], 1 - 68.20 / 100.0, places=4)

    def test_unstated_shipping_is_assumed_not_ignored(self):
        e = economics(60.00, None, 100.00)
        self.assertFalse(e["shipping_known"])
        self.assertEqual(e["shipping"], config.DEAL_UNKNOWN_SHIPPING)
        self.assertEqual(e["cost"], 71.50)

    def test_net_sale_value_never_goes_negative(self):
        self.assertEqual(net_sale_value(100.0), 85.50)
        self.assertEqual(net_sale_value(1.0), 0.0)

    def test_buying_at_market_is_a_loss(self):
        # The lesson of the paper bot: market price is not a bargain after fees.
        deal, why = evaluate(listing(100.00), CARD)
        self.assertIsNone(deal)
        self.assertIn("not enough profit", why)
        self.assertLess(economics(100.00, 0.0, 100.00)["profit"], -20)


class EvaluateTests(unittest.TestCase):
    def test_a_real_discount_is_a_deal_with_its_reasoning(self):
        deal, why = evaluate(listing(60.00, 2.00), CARD, as_of="2026-12-23",
                             found_at="2026-12-24T20:07:00Z")
        self.assertIsNone(why)
        self.assertEqual(deal["status"], "deal")
        self.assertEqual(deal["flags"], [])
        text = deal["reasoning"]
        for piece in ("$60.00", "$2.00 shipping", "$6.20 tax", "$68.20 all-in", "$100.00",
                      "2026-12-23", "32% under", "$85.50", "+$17.30", "25% return",
                      "99.8% on 2,341 ratings", "Before you buy"):
            self.assertIn(piece, text)

    def test_thin_margins_are_dropped(self):
        self.assertIsNone(evaluate(listing(72.00, 0.0), CARD)[0])   # profit 6.30 but ROI 8%
        self.assertIsNotNone(evaluate(listing(66.00, 0.0), CARD)[0])

    def test_too_cheap_is_suspicious_not_a_deal(self):
        deal, _ = evaluate(listing(30.00, 0.0), CARD)
        self.assertEqual(deal["status"], "suspicious")
        self.assertIn("more likely the wrong card", deal["flags"][0])

    def test_price_that_fits_a_cheaper_printing_is_suspicious(self):
        card = dict(CARD, siblings=[{"printing": "Reverse Holofoil", "market": 55.0},
                                    {"printing": "1st Edition Holofoil", "market": 400.0}])
        deal, _ = evaluate(listing(58.00, 0.0), card)
        self.assertEqual(deal["status"], "suspicious")
        self.assertIn("Priced like the Reverse Holofoil printing ($55.00)", deal["flags"][0])
        # A sibling that is not cheaper proves nothing.
        card = dict(CARD, siblings=[{"printing": "1st Edition Holofoil", "market": 400.0}])
        self.assertEqual(evaluate(listing(58.00, 0.0), card)[0]["status"], "deal")

    def test_weak_or_unknown_ebay_sellers_are_skipped(self):
        for kw in ({"feedback_pct": 96.0}, {"feedback_score": 3}, {"feedback_pct": None}):
            deal, why = evaluate(listing(60.00, 0.0, **kw), CARD)
            self.assertIsNone(deal)
            self.assertIn("seller feedback", why)

    def test_shopify_listing_needs_no_feedback_and_flags_shipping(self):
        deal, _ = evaluate(listing(55.00, None, source="shopify", id="shopify:gid://1",
                                   feedback_pct=None, feedback_score=None, image=None,
                                   store="Card Cavern"), CARD)
        self.assertEqual(deal["status"], "deal")
        self.assertIn("Shipping not stated; $5.00 assumed.", deal["flags"])
        self.assertIn("Sold by Card Cavern.", deal["reasoning"])
        self.assertIn("(assumed)", deal["reasoning"])

    def test_half_price_at_a_card_shop_is_suspicious_but_not_on_ebay(self):
        shop = dict(source="shopify", id="shopify:gid://1", feedback_pct=None,
                    feedback_score=None, image=None, store="Some Store")
        # $45 + $5 assumed shipping + tax = $55.00 all-in, 55% of a $100 market.
        deal, _ = evaluate(listing(45.00, None, **shop), CARD)
        self.assertEqual(deal["status"], "suspicious")
        self.assertIn("under 65% of market", deal["flags"][0])
        self.assertEqual(evaluate(listing(50.00, 0.0), CARD)[0]["status"], "deal")   # eBay, 55%
        # 66% of market at a shop is still a deal.
        self.assertEqual(evaluate(listing(55.00, None, **shop), CARD)[0]["status"], "deal")

    def test_best_offer_is_noted(self):
        deal, _ = evaluate(listing(60.00, 0.0, best_offer=True), CARD)
        self.assertIn("Accepts offers: you may get it for less.", deal["flags"])


class NotifyTests(unittest.TestCase):
    def deals(self, n, status="deal"):
        out = []
        for i in range(n):
            d, _ = evaluate(listing(60.00, 0.0, id=f"ebay:{i}"), CARD,
                            found_at="2026-12-24T20:07:00Z")
            d["status"] = status
            d["paper"] = "bought"
            out.append(d)
        return out

    def test_each_deal_is_an_embed_that_links_to_the_listing(self):
        (msg,) = notify.deal_messages(self.deals(2))
        self.assertEqual(len(msg["embeds"]), 2)
        embed = msg["embeds"][0]
        self.assertEqual(embed["url"], "https://www.ebay.com/itm/1")
        self.assertIn("Mega Absol ex - 180/132", embed["title"])
        self.assertEqual(embed["title"], "Mega Absol ex - 180/132 · 34% under · +$19.50")
        self.assertIn("all-in", embed["description"])
        self.assertEqual(embed["thumbnail"]["url"], "https://i.ebayimg.com/x.jpg")
        self.assertIn("ebay:0", embed["footer"]["text"])
        # A listing title must never be able to ping @everyone.
        self.assertEqual(msg["allowed_mentions"], {"parse": []})

    def test_suspicious_deals_are_never_sent_and_batches_hold_ten(self):
        self.assertEqual(notify.deal_messages(self.deals(3, "suspicious")), [])
        msgs = notify.deal_messages(self.deals(23))
        self.assertEqual([len(m["embeds"]) for m in msgs], [10, 10, 3])

    def test_send_survives_a_failing_webhook(self):
        class Boom:
            def post(self, *a, **k):
                raise OSError("network down")

        class Ok:
            def __init__(self):
                self.sent = []

            def post(self, url, json, timeout):
                self.sent.append((url, json))
                return type("R", (), {"status_code": 204})()

        self.assertEqual(notify.send("https://discord.test/hook", [{"content": "x"}], Boom()), 0)
        ok = Ok()
        self.assertEqual(notify.send("https://discord.test/hook",
                                     [notify.text_message("hi")], ok), 1)
        self.assertEqual(ok.sent[0][1]["content"], "hi")


if __name__ == "__main__":
    unittest.main()
