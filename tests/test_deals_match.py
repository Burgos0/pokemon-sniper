import unittest

from sniper.deals.match import CardIndex, card_number_key, number_keys, split_name


def card(pid, name, number, printing="Holofoil", set_name="ME01: Mega Evolution", market=100.0):
    return {"product_id": pid, "name": name, "number": number, "printing": printing,
            "set": set_name, "market": market, "siblings": []}


ABSOL = card(1, "Mega Absol ex - 180/132", "180/132")
CHARIZARD = card(2, "Mega Charizard Y ex - 022/217", "022/217", set_name="ME02: Phantasmal Flames")
UMBREON = card(3, "Umbreon EX (Full Art)", "119/124", set_name="XY - Fates Collide")
BUZZWOLE = card(4, "Buzzwole - SM218 (Prerelease) [Staff]", "SM218", set_name="SM Promos")
METAGROSS = card(5, "Metagross - 4/95 (Cracked Ice Holo)", "4/95", set_name="Deck Exclusives")
JIRACHI = card(6, "Jirachi - 2018 (Magnus Pedersen)", "99/108",
               printing="Normal", set_name="World Championship Decks")
REDS = card(7, "Red's Challenge (Full Art)", "213/214", set_name="SM - Unbroken Bonds")
EEVEE_MB = card(8, "Eevee (Master Ball Pattern)", "74/131", printing="Reverse Holofoil",
                set_name="SV: Prismatic Evolutions")
INDEX = CardIndex([ABSOL, CHARIZARD, UMBREON, BUZZWOLE, METAGROSS, JIRACHI, REDS, EEVEE_MB])


class NumberTests(unittest.TestCase):
    def test_numbers_are_read_and_leading_zeros_dropped(self):
        self.assertEqual(number_keys("Mega Charizard Y ex 022/217 NM"), ["22/217"])
        self.assertEqual(number_keys("Umbreon 119 / 124"), ["119/124"])
        self.assertEqual(number_keys("Pikachu TG05/TG30 trainer gallery"), ["tg5/tg30"])
        self.assertEqual(number_keys("Buzzwole SM 218 promo"), ["sm218"])
        self.assertEqual(number_keys("Charizard SWSH-066"), ["swsh66"])
        self.assertEqual(number_keys("Pikachu holo no number"), [])

    def test_generic_card_numbers_are_not_indexed(self):
        self.assertEqual(card_number_key("180/132"), "180/132")
        self.assertEqual(card_number_key("SM218"), "sm218")
        self.assertIsNone(card_number_key("25"))
        self.assertIsNone(card_number_key(None))

    def test_name_is_split_into_core_and_required_descriptors(self):
        self.assertEqual(split_name("Mega Absol ex - 180/132"), (["mega", "absol", "ex"], []))
        self.assertEqual(split_name("Umbreon EX (Full Art)"), (["umbreon", "ex"], []))
        self.assertEqual(split_name("Buzzwole - SM218 (Prerelease) [Staff]"),
                         (["buzzwole"], ["prerelease", "staff"]))
        self.assertEqual(split_name("Magneton (11)"), (["magneton"], []))
        self.assertEqual(split_name("Ditto (Geodude)"), (["ditto"], ["geodude"]))
        self.assertEqual(split_name("Red's Challenge (Full Art)"), (["reds", "challenge"], []))


class MatchTests(unittest.TestCase):
    def hit(self, title, expected, index=INDEX):
        got, reason = index.match(title)
        self.assertIsNotNone(got, reason)
        self.assertEqual(got["product_id"], expected["product_id"])

    def miss(self, title, why, index=INDEX):
        got, reason = index.match(title)
        self.assertIsNone(got, f"unexpected match for {title!r}")
        self.assertIn(why, reason)

    def test_plain_titles_match(self):
        self.hit("Pokemon TCG Mega Absol ex 180/132 Mega Evolution Special Illustration NM", ABSOL)
        self.hit("Mega Charizard Y ex - 022/217 Phantasmal Flames - Pack Fresh", CHARIZARD)
        self.hit("Mega Charizard Y EX 22/217 near mint", CHARIZARD)
        self.hit("Umbreon EX Full Art 119/124 Fates Collide Holo Pokémon", UMBREON)
        self.hit("Reds Challenge 213/214 Unbroken Bonds Full Art Trainer", REDS)
        self.hit("Red's Challenge 213/214 Full Art", REDS)

    def test_number_alone_is_not_enough(self):
        self.miss("Umbreon 119/124 Fates Collide", "card name")          # no "EX"
        self.miss("Lugia 180/132 holo", "card name")
        self.miss("Mega Absol ex Mega Evolution holo NM", "no watchlist card number")

    def test_graded_foreign_played_lots_and_fakes_are_rejected(self):
        for title, word in [
            ("PSA 10 Mega Absol ex 180/132", "psa"),
            ("Mega Absol ex 180/132 CGC 9.5", "cgc"),
            ("Mega Absol ex 180/132 Japanese", "japanese"),
            ("Mega Absol ex 180/132 JP", "jp"),
            ("Mega Absol ex 180/132 LP", "lp"),
            ("Mega Absol ex 180/132 Lightly Played", "played"),
            ("Mega Absol ex 180/132 damaged", "damaged"),
            ("Mega Absol ex 180/132 proxy", "proxy"),
            ("Mega Absol ex 180/132 custom art", "custom"),
            ("Mega Absol ex 180/132 lot of 3", "lot"),
            ("Choose your card Mega Absol ex 180/132", "choose"),
            ("Mega Absol ex 180/132 JUMBO", "jumbo"),
            ("Mega Absol ex 180/132 x2", "x2"),
            # Titles from the first live Shopify scan.
            ("180/132 Mega Absol ex Extended Artwork Pokemon Card Display", "display"),
            ("Mega Absol ex 180/132 Extended Art", "extended"),
            ("Mega Absol ex Alternate Artwork Protective Case 180/132", "case"),
            ("Mega Absol ex 180/132 framed", "framed"),
            ("Mega Absol ex 180/132 NM READ FIRST PIC", "read"),
            ("Pokemon Karte Mega Absol ex 180/132 Deutsch", "deutsch"),
            ("Mega Absol ex 180/132 Español", "espanol"),
            ("Mega Absol ex 180/132 Holofoil DM", "dm"),
        ]:
            self.miss(title, f"excluded word: {word}")

    def test_excluded_words_only_count_as_whole_words(self):
        # "pin" must not reject Pineco, "lot" must not reject Lotad, "jp" not "jpeg".
        index = CardIndex([card(20, "Pineco", "5/100"), card(21, "Lotad", "6/100")])
        self.hit("Pineco 5/100 holo", {"product_id": 20}, index)
        self.hit("Lotad 6/100 holo unplayed", {"product_id": 21}, index)

    def test_two_card_numbers_means_more_than_one_card(self):
        self.miss("Mega Absol ex 180/132 + Mega Charizard Y ex 022/217", "more than one card number")

    def test_stamped_variants_never_match_the_plain_card_and_vice_versa(self):
        self.miss("Mega Absol ex 180/132 Staff Prerelease stamped", "variant")
        self.miss("Mega Absol ex 180/132 Pokemon Center stamp", "variant")
        self.hit("Buzzwole SM218 Prerelease Staff promo", BUZZWOLE)
        self.miss("Buzzwole SM218 Prerelease promo", "variant")       # not the Staff copy
        self.miss("Buzzwole SM218 promo holo", "variant")
        self.hit("Metagross 4/95 Cracked Ice Holo", METAGROSS)
        self.miss("Metagross 4/95 Holo Rare", "variant")
        self.hit("Eevee 074/131 Master Ball Pattern Reverse Holo Prismatic Evolutions", EEVEE_MB)
        self.miss("Eevee 074/131 Poke Ball Pattern Reverse Holo", "variant")
        self.miss("Eevee 074/131 Reverse Holo Prismatic Evolutions", "variant")

    def test_world_championship_cards_need_the_player_name(self):
        self.miss("Jirachi 99/108 holo", "variant")
        self.hit("Jirachi 99/108 Magnus Pedersen 2018", JIRACHI)

    def test_reverse_and_first_edition_must_agree(self):
        self.miss("Mega Absol ex 180/132 Reverse Holo", "printing")
        holo = card(30, "Dark Ariados", "2/105", "Holofoil", "Neo Destiny", 90.0)
        first = card(30, "Dark Ariados", "2/105", "1st Edition Holofoil", "Neo Destiny", 300.0)
        rev = card(31, "Pikachu", "58/102", "Reverse Holofoil", "Legendary Collection", 80.0)
        index = CardIndex([holo, first, rev])
        got, _ = index.match("Dark Ariados 2/105 Neo Destiny Holo")
        self.assertEqual(got["printing"], "Holofoil")
        got, _ = index.match("Dark Ariados 2/105 Neo Destiny 1st Edition Holo")
        self.assertEqual(got["printing"], "1st Edition Holofoil")
        self.hit("Pikachu 58/102 Legendary Collection Reverse Holo", rev, index)
        self.miss("Pikachu 58/102 Legendary Collection", "printing", index)

    def test_unclear_printing_is_priced_against_the_cheaper_one(self):
        normal = card(40, "Gengar", "5/92", "Normal", "Legend Maker", 30.0)
        holo = card(40, "Gengar", "5/92", "Holofoil", "Legend Maker", 120.0)
        index = CardIndex([normal, holo])
        self.assertEqual(index.match("Gengar 5/92 Legend Maker")[0]["printing"], "Normal")
        self.assertEqual(index.match("Gengar 5/92 Legend Maker Holo")[0]["printing"], "Holofoil")
        self.assertEqual(index.match("Gengar 5/92 non holo")[0]["printing"], "Normal")
        only_holo = CardIndex([holo])
        self.miss("Gengar 5/92 non holo", "printing", only_holo)

    def test_same_number_and_name_in_two_sets_needs_the_set_named(self):
        base = card(50, "Pikachu", "58/102", "Unlimited", "Base Set", 40.0)
        shadowless = card(51, "Pikachu", "58/102", "Unlimited", "Base Set (Shadowless)", 150.0)
        jungle = card(52, "Pikachu", "60/64", "Unlimited", "Jungle", 30.0)
        index = CardIndex([base, shadowless, jungle])
        self.hit("Pikachu 58/102 Base Set Shadowless", shadowless, index)
        self.hit("Pikachu 58/102 Base Set yellow cheeks", base, index)
        two = CardIndex([card(60, "Pikachu", "1/10", set_name="Alpha Deck"),
                         card(61, "Pikachu", "1/10", set_name="Beta Deck")])
        self.miss("Pikachu 1/10", "more than one set", two)


if __name__ == "__main__":
    unittest.main()
