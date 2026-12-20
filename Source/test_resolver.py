import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pokemontcgsdk.restclient import PokemonTcgException

sys.path.insert(0, r"e:\_repos\Pokemon Proxying\Source")
import ProxiesFromDeck as pd


class FakeCard:
    def __init__(self, name, number, set_code):
        self.name = name
        self.number = number
        self.set = SimpleNamespace(id=set_code.lower(), ptcgoCode=set_code)
        self.images = {"large": "https://example.test/card.png"}


class ResolveTests(unittest.TestCase):
    def test_prefers_exact_name_over_same_number_mismatch(self):
        candidates = [
            FakeCard("Paras", "150", "BKT"),
            FakeCard("Town Map", "149", "BKT"),
        ]

        resolved = pd.resolve(candidates, "Town Map", "150", "BKT")

        self.assertEqual(resolved.name, "Town Map")

    def test_rejects_unrelated_same_number_match(self):
        candidates = [
            FakeCard("Paras", "150", "BKT"),
        ]

        resolved = pd.resolve(candidates, "Town Map", "150", "BKT")

        self.assertIsNone(resolved)

class LimitlessLookupTests(unittest.TestCase):
    def test_api_http_error_is_bounded_and_does_not_send_empty_api_key(self):
        response = SimpleNamespace(
            ok=False,
            status_code=502,
            headers={"Content-Type": "text/html"},
            text="<html>" + ("failure details" * 100)
        )

        with patch.object(pd.api_session, "get", return_value=response) as get, \
                patch.object(pd.RestClient, "api_key", ""):
            with self.assertRaisesRegex(RuntimeError, "HTTP 502: upstream service returned an HTML error page"):
                pd.fetch_limitless_cards("set.id:sv1 number:25", 1)

        self.assertNotIn("X-Api-Key", get.call_args.kwargs["headers"])

    def test_empty_or_unrecognized_decklist_fails_before_api_lookup(self):
        with patch.object(pd, "fetch_limitless_cards", side_effect=AssertionError("API lookup should not run")):
            with self.assertRaisesRegex(ValueError, "No valid Limitless card lines"):
                pd.build_limitless_image_list(["Pokémon: 0"], [])

    def test_exact_card_lookup_batches_numbers_and_repeats_requested_quantity(self):
        image_url = "https://example.test/card.png"
        card = {
            "name": "Pikachu",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": image_url}
        }
        second_card = {
            "name": "Raichu",
            "number": "26",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/raichu.png"}
        }
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]

        with patch.object(pd, "fetch_limitless_cards", return_value=[card, second_card]) as fetch_cards, \
                patch.object(pd, "fetch_candidates", side_effect=AssertionError("fallback used")):
            images, missing, _ = pd.build_limitless_image_list(
                ["2 Pikachu SVI 25", "1 Raichu SVI 26"],
                set_records
            )

        self.assertEqual(images, [image_url, image_url, "https://example.test/raichu.png"])
        self.assertEqual(missing, [])
        self.assertEqual(fetch_cards.call_count, 1)
        query = fetch_cards.call_args.args[0]
        self.assertIn("set.id:sv1", query)
        self.assertIn('number:"25"', query)
        self.assertIn('number:"26"', query)

    def test_exact_lookup_rejects_wrong_name_without_fallback(self):
        card = {
            "name": "Raichu",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/card.png"}
        }
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]

        with patch.object(pd, "fetch_limitless_cards", return_value=[card]), \
                patch.object(pd, "fetch_candidates", side_effect=AssertionError("fallback used")):
            images, missing, _ = pd.build_limitless_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(images, [])
        self.assertEqual(missing[0]["name"], "Pikachu")
        self.assertIn("name did not match exactly", missing[0]["error"])

    def test_duplicate_limitless_codes_query_each_api_set_id(self):
        card = {
            "name": "Pikachu",
            "number": "1",
            "set": {"id": "sma"},
            "images": {"large": "https://example.test/card.png"}
        }
        set_records = [
            {"id": "sm115", "limitlessId": "HIF"},
            {"id": "sma", "limitlessId": "HIF"}
        ]

        with patch.object(pd, "fetch_limitless_cards", return_value=[card]) as fetch_cards:
            images, missing, _ = pd.build_limitless_image_list(
                ["1 Pikachu HIF 1"],
                set_records
            )

        query = fetch_cards.call_args.args[0]
        self.assertIn("set.id:sma", query)
        self.assertIn("set.id:sm115", query)
        self.assertEqual(images, ["https://example.test/card.png"])
        self.assertEqual(missing, [])

    def test_api_error_bytes_are_decoded_for_missing_card_report(self):
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]
        api_error = PokemonTcgException(b'{"error":"API key invalid"}')

        with patch.object(pd, "fetch_limitless_cards", side_effect=api_error):
            images, missing, _ = pd.build_limitless_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(images, [])
        self.assertIn("API lookup failed", missing[0]["error"])
        self.assertIn("API key invalid", missing[0]["error"])


if __name__ == "__main__":
    unittest.main()
