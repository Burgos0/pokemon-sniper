"""Where listings come from: eBay's Browse API and Shopify's Shop MCP search.

Both are the official, documented search interfaces. Neither client can add to
a cart, bid, or check out; they only read public listings.

Every listing is normalised to:
    id, source, title, url, image, price, shipping (None = not stated),
    created (ISO or None), feedback_pct, feedback_score, best_offer, store
"""
import base64
import time

from sniper import config


class SourceError(Exception):
    """A source could not be read; the scan carries on with the others."""


def _https(url, host_suffix=None):
    """Only plain https links are ever stored or shown."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    host = url[len("https://"):].split("/", 1)[0].split("?", 1)[0].lower()
    if any(c in host for c in "@\\ ") or not host:
        return None
    if host_suffix and not (host == host_suffix or host.endswith("." + host_suffix)):
        return None
    return url


def _host(url):
    return url[len("https://"):].split("/", 1)[0].split("?", 1)[0].split(":", 1)[0].lower()


def _money(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


# --- eBay --------------------------------------------------------------------

class EbayClient:
    def __init__(self, client_id, client_secret, session, zip_code=None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.session = session
        self.zip_code = zip_code
        self._token = None
        self.calls = 0

    def token(self):
        if self._token:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        resp = self.session.post(
            config.EBAY_TOKEN_URL,
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": config.EBAY_SCOPE},
            timeout=config.REQUEST_TIMEOUT)
        if resp.status_code != 200:
            raise SourceError(f"eBay token request failed (HTTP {resp.status_code}): "
                              "check EBAY_CLIENT_ID / EBAY_CLIENT_SECRET are production keys")
        self._token = resp.json()["access_token"]
        return self._token

    def _headers(self):
        headers = {"Authorization": f"Bearer {self.token()}",
                   "X-EBAY-C-MARKETPLACE-ID": config.EBAY_MARKETPLACE}
        if self.zip_code:
            # Lets eBay quote shipping to the buyer's area.
            headers["X-EBAY-C-ENDUSERCTX"] = (
                f"contextualLocation=country%3DUS%2Czip%3D{self.zip_code}")
        return headers

    def _page(self, offset):
        low = round(config.WATCH_MIN_PRICE * config.DEAL_TOO_CHEAP_RATIO)
        params = {
            "q": config.EBAY_QUERY,
            "category_ids": config.EBAY_CATEGORY_ID,
            "sort": "newlyListed",
            "limit": config.EBAY_PAGE_SIZE,
            "offset": offset,
            "filter": ",".join([
                "buyingOptions:{FIXED_PRICE}",
                f"price:[{low}..{round(config.WATCH_MAX_PRICE)}]",
                "priceCurrency:USD",
                "conditionIds:{" + "|".join(config.EBAY_CONDITION_IDS) + "}",
                "itemLocationCountry:US",
            ]),
        }
        resp = self.session.get(config.EBAY_SEARCH_URL, headers=self._headers(), params=params,
                                timeout=config.REQUEST_TIMEOUT)
        self.calls += 1
        if resp.status_code == 429:
            raise SourceError("eBay rate limit reached (HTTP 429)")
        if resp.status_code in (401, 403):
            raise SourceError(f"eBay refused the search (HTTP {resp.status_code}): this keyset "
                              "may not have Browse API access in production yet")
        if resp.status_code != 200:
            raise SourceError(f"eBay search failed (HTTP {resp.status_code})")
        return resp.json().get("itemSummaries") or []

    def newest(self, cursor=None):
        """
        Newest fixed-price listings, newest first, back to `cursor` (the newest
        creation time already seen) or the page cap. Returns (listings, new_cursor).
        """
        pages = config.EBAY_MAX_PAGES if cursor else config.EBAY_FIRST_RUN_PAGES
        out, newest_seen = [], cursor
        for page in range(pages):
            items = self._page(page * config.EBAY_PAGE_SIZE)
            if not items:
                break
            reached_cursor = False
            for item in items:
                created = item.get("itemCreationDate")
                if created and (newest_seen is None or created > newest_seen):
                    newest_seen = created
                if cursor and created and created < cursor:
                    reached_cursor = True
                    continue
                listing = parse_ebay_item(item)
                if listing:
                    out.append(listing)
            if reached_cursor or len(items) < config.EBAY_PAGE_SIZE:
                break
        return out, newest_seen


def parse_ebay_item(item):
    """One Browse API itemSummary -> a listing, or None if it is not a single clean offer."""
    if item.get("itemGroupType") or item.get("itemGroupHref"):
        return None  # multi-variation ("choose your card") listing
    if "FIXED_PRICE" not in (item.get("buyingOptions") or []):
        return None
    price = item.get("price") or {}
    if price.get("currency") != "USD" or _money(price.get("value")) is None:
        return None
    url = _https(item.get("itemWebUrl"), "ebay.com")
    if not url or not item.get("itemId") or not item.get("title"):
        return None
    shipping = None
    for option in item.get("shippingOptions") or []:
        cost = option.get("shippingCost") or {}
        if cost.get("currency", "USD") == "USD" and _money(cost.get("value")) is not None:
            shipping = _money(cost["value"])
            break
    seller = item.get("seller") or {}
    return {
        "id": f"ebay:{item['itemId']}", "source": "ebay", "title": item["title"], "url": url,
        "image": _https((item.get("image") or {}).get("imageUrl")),
        "price": _money(price["value"]), "shipping": shipping,
        "created": item.get("itemCreationDate"),
        "feedback_pct": _money(seller.get("feedbackPercentage")),
        "feedback_score": seller.get("feedbackScore"),
        "best_offer": "BEST_OFFER" in item["buyingOptions"], "store": None,
    }


# --- Shopify (Shop MCP) --------------------------------------------------------

class ShopClient:
    def __init__(self, session, sleep=time.sleep):
        self.session = session
        self.sleep = sleep
        self.calls = 0

    def search(self, query, max_price):
        """Search Shopify merchants for `query` at or under `max_price` dollars (US, USD)."""
        proto = config.SHOP_MCP_PROTOCOL
        body = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "search_catalog",
                "arguments": {"catalog": {
                    "query": query,
                    "context": {"address_country": "US", "currency": "USD"},
                    "filters": {"price": {"max": int(round(max_price * 100))}},  # minor units
                    "pagination": {"limit": config.SHOP_RESULTS_PER_QUERY},
                }},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": proto,
                    "io.modelcontextprotocol/clientInfo": {
                        "name": config.SHOP_CLIENT_NAME, "version": config.SHOP_CLIENT_VERSION},
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        resp = self.session.post(
            config.SHOP_MCP_URL, json=body, timeout=config.REQUEST_TIMEOUT,
            headers={"Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream",
                     "MCP-Protocol-Version": proto, "Mcp-Method": "tools/call",
                     "Mcp-Name": "search_catalog"})
        self.calls += 1
        if resp.status_code == 429:
            raise SourceError("Shopify rate limit reached (HTTP 429)")
        if resp.status_code != 200:
            raise SourceError(f"Shopify search failed (HTTP {resp.status_code})")
        try:
            data = resp.json()
        except ValueError:
            raise SourceError("Shopify search returned something that is not JSON")
        if data.get("error"):
            raise SourceError(f"Shopify search error: {str(data['error'].get('message'))[:120]}")
        doc = (data.get("result") or {}).get("structuredContent") or {}
        if (doc.get("ucp") or {}).get("status") == "error":
            raise SourceError("Shopify catalog reported an error for this search")
        listings = []
        for product in doc.get("products") or []:
            listings += parse_shop_product(product)
        return listings


def parse_shop_product(product):
    """One catalog product -> listings (one per returned variant that can be bought now)."""
    out = []
    title = product.get("title")
    for variant in product.get("variants") or []:
        price = variant.get("price") or {}
        amount = price.get("amount")
        if price.get("currency") != "USD" or not isinstance(amount, (int, float)):
            continue
        if not (variant.get("availability") or {}).get("available"):
            continue
        url = _https(variant.get("url"))  # kept exactly as returned, query string and all
        if not url or not variant.get("id") or not title:
            continue
        if _host(url).rsplit(".", 1)[-1] in config.SHOP_SKIP_TLDS:
            continue  # a store abroad
        # The condition ("Damaged", "Heavily Played") may sit in the variant's own
        # title or in its options; first live scan showed it is not always in both.
        parts = [variant.get("title")]
        for o in variant.get("options") or []:
            parts += [o.get("label"), o.get("value")]
        labels = " ".join(dict.fromkeys(str(x) for x in parts if x and x != "Default Title"))
        seller = variant.get("seller") or {}
        out.append({
            "id": f"shopify:{variant['id']}", "source": "shopify",
            "title": f"{title} {labels}".strip(), "url": url, "image": None,
            "price": round(amount / 100, 2), "shipping": None, "created": None,
            "feedback_pct": None, "feedback_score": None, "best_offer": False,
            "store": seller.get("name") or seller.get("domain"),
        })
    return out
