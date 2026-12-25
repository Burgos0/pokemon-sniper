"""Match a marketplace listing title to one watchlist card, or to nothing.

A wrong match is worse than a missed one: it shows up as a fake bargain. So a
title must carry the card's collector number AND every word of its name, and
anything that hints at a different copy (graded, foreign, played, a stamped
variant, a lot) is rejected outright.
"""
import re
import unicodedata

# Words that mean "this is not one clean, raw, English copy".
EXCLUDE_PHRASES = (
    # graded
    "psa", "bgs", "cgc", "sgc", "beckett", "graded", "slab", "ace grading",
    # not English
    "japanese", "japan", "jpn", "jp", "jap", "korean", "chinese", "thai", "indonesian",
    "german", "french", "italian", "spanish", "portuguese", "dutch", "russian",
    "deutsch", "karte", "espanol", "francais", "italiano",
    # condition
    "lp", "mp", "hp", "dmg", "vg", "damaged", "played", "poor", "creased", "crease",
    "creases", "bent", "bend", "scratched", "water damage", "heavy wear", "lightly",
    "moderately", "heavily", "read", "see description", "as is", "dm",
    # not the card
    "proxy", "custom", "fan art", "fanart", "orica", "replica", "reprint", "fake", "not real",
    "digital", "code card", "online code", "ptcgl", "ptcgo", "jumbo", "oversized", "oversize",
    "metal card", "sticker", "empty", "box only", "sleeve", "sleeves", "playmat", "coin", "pin",
    "binder",
    # a display piece built around a card image, not the card (seen all over
    # Shopify on the first live scan, 2026-12-24)
    "display", "case", "frame", "framed", "acrylic", "protective", "extended", "magnet",
    "poster", "keychain", "handmade", "unofficial", "novelty",
    # more than one card, or a pick-your-own listing
    "lot", "bundle", "playset", "choose", "pick", "select", "bulk", "mystery", "repack",
    "complete set", "master set", "set of", "x2", "x3", "x4", "2x", "3x", "4x",
)

# Variant words. One of these in a title that the card's own name and set do
# not contain means a different product shares the collector number.
VARIANT_PHRASES = (
    "staff", "prerelease", "pre release", "stamped", "stamp", "master ball", "poke ball",
    "pokeball", "cracked ice", "cosmos", "league", "championship", "championships", "worlds",
    "winner", "finalist", "judge", "error", "misprint", "miscut", "prize pack", "play pokemon",
    "trick or trade", "pokemon center", "gamestop", "best buy", "toys r us", "build a bear",
    "holiday calendar", "snowflake",
)

# Parenthesised words in a product name that sellers routinely leave out and
# that the collector number already pins down.
DESCRIPTOR_STOPWORDS = frozenset(
    "full art secret alternate alt rare ultra hyper rainbow gold special illustration holo "
    "holofoil foil the of and a".split())

SET_STOPWORDS = frozenset(
    "base set the of and pokemon sv swsh sm xy bw dp ex me promos promo cards series".split())

PROMO_PREFIXES = "swsh|svp|smp|sm|xy|bw|dp|hgss|pop"
_FRACTION = re.compile(
    r"(?<![a-z0-9])([a-z]{0,3}\d{1,3}[a-z]?)\s*/\s*([a-z]{0,3}\d{1,3})(?![a-z0-9])")
_PROMO = re.compile(rf"(?<![a-z0-9])({PROMO_PREFIXES})\s*-?\s*(\d{{1,3}})(?![a-z0-9/])")
_PART = re.compile(r"([a-z]*)(\d+)([a-z]?)")
_GROUPS = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")


def normalize(text):
    """Lowercase ASCII with apostrophes removed ("Red's" and "Reds" agree)."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return text.lower().replace("'", "").replace("`", "")


def tokens(text):
    return re.findall(r"[a-z0-9]+", normalize(text))


def _padded(text):
    return " " + " ".join(tokens(text)) + " "


def _has(padded, phrase):
    return f" {phrase} " in padded


def _strip_zeros(part):
    m = _PART.fullmatch(part)
    if not m:
        return part
    return f"{m.group(1)}{int(m.group(2))}{m.group(3)}"


def number_keys(text):
    """Every collector number in a text: '022/217' -> '22/217', 'SM 218' -> 'sm218'."""
    text = normalize(text)
    keys = []
    for a, b in _FRACTION.findall(text):
        keys.append(f"{_strip_zeros(a)}/{_strip_zeros(b)}")
    for prefix, digits in _PROMO.findall(text):
        keys.append(f"{prefix}{int(digits)}")
    return list(dict.fromkeys(keys))


def card_number_key(card_number):
    """The index key for a card's own number; None if it is too generic to trust."""
    keys = number_keys(card_number or "")
    return keys[0] if keys else None


def split_name(name):
    """
    'Buzzwole - SM218 (Prerelease) [Staff]' -> (['buzzwole'], ['prerelease', 'staff']).
    Returns (core name tokens, descriptor tokens a title must also contain).
    """
    name = name or ""
    descriptors = []
    for group in _GROUPS.findall(name):
        descriptors += [t for t in tokens(group)
                        if not t.isdigit() and t not in DESCRIPTOR_STOPWORDS]
    core = _GROUPS.sub(" ", name)
    parts = core.split(" - ")
    # Drop a trailing " - 180/132" style number; keep hyphenated names intact.
    while len(parts) > 1 and any(ch.isdigit() for ch in parts[-1]):
        parts.pop()
    return tokens(" - ".join(parts)), descriptors


def title_flags(title):
    pad = _padded(title)
    return {
        "reverse": _has(pad, "reverse") or _has(pad, "rev holo") or _has(pad, "rh"),
        "first_edition": any(_has(pad, p) for p in ("1st edition", "1st ed", "first edition")),
        "holo": _has(pad, "holo") or _has(pad, "holofoil") or _has(pad, "foil"),
        "non_holo": _has(pad, "non holo") or _has(pad, "nonholo"),
    }


def printing_fits(printing, flags):
    p = (printing or "").lower()
    if ("reverse" in p) != flags["reverse"]:
        return False
    if ("1st edition" in p) != flags["first_edition"]:
        return False
    if flags["non_holo"] and "holo" in p:
        return False
    return True


class CardIndex:
    """Watchlist cards keyed by collector number."""

    def __init__(self, cards):
        self.by_key = {}
        for card in cards:
            key = card_number_key(card.get("number"))
            if not key:
                continue
            core, descriptors = split_name(card.get("name"))
            if not core:
                continue
            self.by_key.setdefault(key, []).append({
                "card": card, "core": core, "descriptors": descriptors,
                "own_text": _padded(f"{card.get('name') or ''} {card.get('set') or ''}"),
                "set_tokens": [t for t in tokens(card.get("set"))
                               if t not in SET_STOPWORDS and not t.isdigit()],
            })

    def __len__(self):
        return sum(len(v) for v in self.by_key.values())

    def match(self, title):
        """Return (card, None) for a confident match, else (None, reason)."""
        pad = _padded(title)
        for phrase in EXCLUDE_PHRASES:
            if _has(pad, phrase):
                return None, f"excluded word: {phrase}"
        keys = [k for k in number_keys(title) if k in self.by_key]
        if not keys:
            return None, "no watchlist card number in title"
        if len(keys) > 1:
            return None, "more than one card number in title"
        title_tokens = set(tokens(title))
        flags = title_flags(title)

        named = []
        for entry in self.by_key[keys[0]]:
            if not all(t in title_tokens for t in entry["core"]):
                continue
            if not all(t in title_tokens for t in entry["descriptors"]):
                continue
            stray = next((p for p in VARIANT_PHRASES
                          if _has(pad, p) and not _has(entry["own_text"], p)), None)
            if stray:
                continue
            named.append(entry)
        if not named:
            return None, "card name or variant does not match"

        # Several sets can share a number and a name (Base Set vs Shadowless):
        # keep the set whose distinctive words the title names most fully.
        products = {}
        for entry in named:
            products.setdefault(entry["card"]["product_id"], []).append(entry)
        if len(products) > 1:
            scored = []
            for pid, entries in products.items():
                set_tokens = entries[0]["set_tokens"]
                if all(t in title_tokens for t in set_tokens):
                    scored.append((len(set_tokens), pid))
            scored.sort(reverse=True)
            if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
                return None, "same number and name in more than one set"
            named = products[scored[0][1]]

        fitting = [e for e in named if printing_fits(e["card"].get("printing"), flags)]
        if not fitting:
            return None, "printing does not match (reverse / 1st edition)"
        if len(fitting) > 1:
            holo = [e for e in fitting if "holo" in (e["card"].get("printing") or "").lower()]
            if flags["holo"] and holo:
                fitting = holo
        # Still more than one: price against the cheapest, so a doubt can only
        # shrink a bargain, never invent one.
        best = min(fitting, key=lambda e: e["card"]["market"])
        return best["card"], None
