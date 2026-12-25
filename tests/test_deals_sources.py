import unittest

from sniper import config
from sniper.deals.sources import (EbayClient, ShopClient, SourceError, parse_ebay_item,
                                  parse_shop_product)


class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self._text = text

    def json(self):
        if self._text is not None:
            raise ValueError("not json")
        return self._body


def ebay_item(n, created, **kw):
    item = {
        "itemId": f"v1|{n}|0", "title": f"Mega Absol ex 180/132 #{n}",
        "price": {"value": "61.00", "currency": "USD"},
        "shippingOptions": [{"shippingCostType": "FIXED",
                             "shippingCost": {"value": "1.50", "currency": "USD"}}],
        "seller": {"username": "someone", "feedbackPercentage": "99.8", "feedbackScore": 2341},
        "itemWebUrl": f"https://www.ebay.com/itm/{n}", "itemCreationDate": created,
        "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
        "image": {"imageUrl": "https://i.ebayimg.com/images/g/abc/s-l225.jpg"},
    }
    item.update(kw)
    return item


class EbayParseTests(unittest.TestCase):
    def test_a_normal_item_becomes_a_listing(self):
        got = parse_ebay_item(ebay_item(7, "2026-12-24T20:11:03.000Z"))
        self.assertEqual(got, {
            "id": "ebay:v1|7|0", "source": "ebay", "title": "Mega Absol ex 180/132 #7",
            "url": "https://www.ebay.com/itm/7",
            "image": "https://i.ebayimg.com/images/g/abc/s-l225.jpg", "price": 61.0,
            "shipping": 1.5, "created": "2026-12-24T20:11:03.000Z", "feedback_pct": 99.8,
            "feedback_score": 2341, "best_offer": True, "store": None})
        self.assertNotIn("someone", str(got))  # the seller's username is not kept

    def test_things_that_are_not_one_clean_offer_are_dropped(self):
        t = "2026-12-24T20:11:03.000Z"
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, itemGroupType="SELLER_DEFINED_VARIATIONS")))
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, buyingOptions=["AUCTION"])))
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, price={"value": "61", "currency": "GBP"})))
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, itemWebUrl="javascript:alert(1)")))
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, itemWebUrl="https://evil.example/ebay.com")))
        self.assertIsNone(parse_ebay_item(ebay_item(1, t, itemWebUrl="https://ebay.com.evil.example/x")))

    def test_missing_shipping_stays_unknown(self):
        got = parse_ebay_item(ebay_item(1, "2026-12-24T20:11:03.000Z", shippingOptions=[
            {"shippingCostType": "CALCULATED"}]))
        self.assertIsNone(got["shipping"])


class FakeEbaySession:
    def __init__(self, pages, token_status=200, search_status=200):
        self.pages = pages
        self.token_status = token_status
        self.search_status = search_status
        self.posts = []
        self.gets = []

    def post(self, url, headers, data, timeout):
        self.posts.append((url, headers, data))
        return Resp(self.token_status, {"access_token": "TOKEN", "expires_in": 7200})

    def get(self, url, headers, params, timeout):
        self.gets.append((url, headers, params))
        if self.search_status != 200:
            return Resp(self.search_status, {})
        index = params["offset"] // config.EBAY_PAGE_SIZE
        items = self.pages[index] if index < len(self.pages) else []
        return Resp(200, {"itemSummaries": items})


def full_page(start, minute):
    """A full page of 200 items, newest first, created within `minute`."""
    return [ebay_item(start + i, f"2026-12-24T20:{minute:02d}:{59 - i // 4:02d}.000Z")
            for i in range(config.EBAY_PAGE_SIZE)]


class EbayClientTests(unittest.TestCase):
    def test_token_and_search_request_are_built_to_the_documented_shape(self):
        session = FakeEbaySession([[ebay_item(1, "2026-12-24T20:11:03.000Z")]])
        client = EbayClient("my-id", "my-secret", session, zip_code="90001")
        listings, cursor = client.newest(None)
        self.assertEqual(len(listings), 1)
        self.assertEqual(cursor, "2026-12-24T20:11:03.000Z")

        url, headers, data = session.posts[0]
        self.assertEqual(url, "https://api.ebay.com/identity/v1/oauth2/token")
        self.assertEqual(headers["Authorization"], "Basic bXktaWQ6bXktc2VjcmV0")  # my-id:my-secret
        self.assertEqual(data, {"grant_type": "client_credentials",
                                "scope": "https://api.ebay.com/oauth/api_scope"})

        url, headers, params = session.gets[0]
        self.assertEqual(url, "https://api.ebay.com/buy/browse/v1/item_summary/search")
        self.assertEqual(headers["Authorization"], "Bearer TOKEN")
        self.assertEqual(headers["X-EBAY-C-MARKETPLACE-ID"], "EBAY_US")
        self.assertEqual(headers["X-EBAY-C-ENDUSERCTX"],
                         "contextualLocation=country%3DUS%2Czip%3D90001")
        self.assertEqual(params["sort"], "newlyListed")
        self.assertEqual(params["category_ids"], "183454")
        self.assertEqual(params["limit"], 200)
        self.assertEqual(params["filter"],
                         "buyingOptions:{FIXED_PRICE},price:[11..400],priceCurrency:USD,"
                         "conditionIds:{4000},itemLocationCountry:US")

    def test_first_run_reads_one_page_and_one_token_serves_every_page(self):
        session = FakeEbaySession([full_page(0, 30), full_page(200, 29), full_page(400, 28)])
        client = EbayClient("i", "s", session)
        listings, _ = client.newest(None)
        self.assertEqual((len(listings), len(session.gets)), (200, 1))

        session = FakeEbaySession([full_page(0, 30), full_page(200, 29), full_page(400, 28)])
        client = EbayClient("i", "s", session)
        listings, cursor = client.newest("2026-12-24T20:29:30.000Z")
        # Page 2 crosses the cursor, so page 3 is never requested.
        self.assertEqual(len(session.gets), 2)
        self.assertEqual(len(session.posts), 1)
        self.assertEqual(client.calls, 2)
        self.assertTrue(all(x["created"] >= "2026-12-24T20:29:30.000Z" for x in listings))
        self.assertGreater(len(listings), 200)
        self.assertEqual(cursor, "2026-12-24T20:30:59.000Z")

    def test_page_cap_bounds_the_calls(self):
        pages = [full_page(i * 200, 40 - i) for i in range(10)]
        session = FakeEbaySession(pages)
        EbayClient("i", "s", session).newest("2026-12-24T00:00:00.000Z")
        self.assertEqual(len(session.gets), config.EBAY_MAX_PAGES)

    def test_failures_are_reported_in_plain_words(self):
        with self.assertRaisesRegex(SourceError, "token request failed"):
            EbayClient("i", "s", FakeEbaySession([], token_status=401)).newest(None)
        with self.assertRaisesRegex(SourceError, "Browse API access"):
            EbayClient("i", "s", FakeEbaySession([], search_status=403)).newest(None)
        with self.assertRaisesRegex(SourceError, "rate limit"):
            EbayClient("i", "s", FakeEbaySession([], search_status=429)).newest(None)


def shop_product(title="Mega Absol ex - 180/132 - ME01: Mega Evolution", amount=5500, **variant):
    v = {"id": "gid://shopify/ProductVariant/42",
         "options": [{"name": "Condition", "label": "Near Mint"}],
         "price": {"amount": amount, "currency": "USD"},
         "availability": {"available": True},
         "url": "https://cardcavern.example/products/absol?variant=42&_gsid=abc",
         "seller": {"id": "s1", "name": "Card Cavern", "url": "https://cardcavern.example",
                    "domain": "cardcavern.example"}}
    v.update(variant)
    return {"id": "gid://shopify/p/abc", "title": title, "variants": [v]}


class FakeShopSession:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def post(self, url, json, timeout, headers):
        self.calls.append((url, json, headers))
        return self.resp


class ShopTests(unittest.TestCase):
    def test_request_follows_the_shop_mcp_quickstart(self):
        session = FakeShopSession(Resp(200, {"jsonrpc": "2.0", "id": 1, "result": {
            "structuredContent": {"ucp": {"status": "success"}, "products": [shop_product()]}}}))
        listings = ShopClient(session).search("mega absol ex 180/132 pokemon card", 64.119)
        url, body, headers = session.calls[0]
        self.assertEqual(url, "https://mcp.shop.com/")
        self.assertEqual(headers["Accept"], "application/json, text/event-stream")
        self.assertEqual(headers["MCP-Protocol-Version"], "2026-07-28")
        self.assertEqual((headers["Mcp-Method"], headers["Mcp-Name"]),
                         ("tools/call", "search_catalog"))
        self.assertEqual((body["jsonrpc"], body["method"]), ("2.0", "tools/call"))
        self.assertEqual(body["params"]["name"], "search_catalog")
        catalog = body["params"]["arguments"]["catalog"]
        self.assertEqual(catalog["query"], "mega absol ex 180/132 pokemon card")
        self.assertEqual(catalog["context"], {"address_country": "US", "currency": "USD"})
        self.assertEqual(catalog["filters"], {"price": {"max": 6412}})  # cents
        self.assertEqual(catalog["pagination"], {"limit": 10})
        meta = body["params"]["_meta"]
        self.assertEqual(meta["io.modelcontextprotocol/protocolVersion"], "2026-07-28")
        self.assertEqual(meta["io.modelcontextprotocol/clientInfo"]["name"], "pokemon-sniper")
        self.assertEqual(meta["io.modelcontextprotocol/clientCapabilities"], {})

        self.assertEqual(listings, [{
            "id": "shopify:gid://shopify/ProductVariant/42", "source": "shopify",
            "title": "Mega Absol ex - 180/132 - ME01: Mega Evolution Near Mint",
            "url": "https://cardcavern.example/products/absol?variant=42&_gsid=abc",
            "image": None, "price": 55.0, "shipping": None, "created": None,
            "feedback_pct": None, "feedback_score": None, "best_offer": False,
            "store": "Card Cavern"}])

    def test_sold_out_foreign_currency_and_bad_links_are_dropped(self):
        self.assertEqual(parse_shop_product(shop_product(availability={"available": False})), [])
        self.assertEqual(parse_shop_product(shop_product(price={"amount": 5500, "currency": "CAD"})), [])
        self.assertEqual(parse_shop_product(shop_product(url="http://insecure.example/x")), [])
        self.assertEqual(parse_shop_product(shop_product(price={"amount": "55", "currency": "USD"})), [])

    def test_stores_on_foreign_country_domains_are_dropped(self):
        for host in ("shpnpokestore.de", "www.poketalk.se", "cards.example.co.uk"):
            self.assertEqual(parse_shop_product(shop_product(
                url=f"https://{host}/products/x?variant=1")), [], host)
        for host in ("burbankcards.com", "cardaura.co", "tradingcardworld.store"):
            self.assertEqual(len(parse_shop_product(shop_product(
                url=f"https://{host}/products/x?variant=1"))), 1, host)

    def test_condition_label_travels_with_the_title(self):
        (got,) = parse_shop_product(shop_product(
            options=[{"name": "Condition", "label": "Lightly Played"}]))
        self.assertTrue(got["title"].endswith("Lightly Played"))
        # The condition can also arrive as the variant's own title or an option value.
        product = shop_product(title="Gengar & Mimikyu GX (53/181)", options=[])
        product["variants"][0]["title"] = "Damaged Holofoil"
        (got,) = parse_shop_product(product)
        self.assertEqual(got["title"], "Gengar & Mimikyu GX (53/181) Damaged Holofoil")
        product = shop_product(options=[{"name": "Condition", "value": "Heavily Played"}])
        product["variants"][0]["title"] = "Default Title"
        (got,) = parse_shop_product(product)
        self.assertTrue(got["title"].endswith("Heavily Played"))
        self.assertNotIn("Default Title", got["title"])

    def test_errors_are_raised_whatever_shape_they_take(self):
        for resp, text in [
            (Resp(429, {}), "rate limit"),
            (Resp(500, {}), "HTTP 500"),
            (Resp(200, text="<html>"), "not JSON"),
            (Resp(200, {"error": {"code": -32001, "message": "UCP discovery failed"}}),
             "UCP discovery failed"),
            (Resp(200, {"result": {"structuredContent": {"ucp": {"status": "error"}}}}),
             "reported an error"),
        ]:
            with self.assertRaisesRegex(SourceError, text):
                ShopClient(FakeShopSession(resp)).search("x", 10)


if __name__ == "__main__":
    unittest.main()
