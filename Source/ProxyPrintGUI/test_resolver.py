"""
test_resolver.py
Created on 2026-12-20 by Kale Stahl
Last Updated on 2026-12-20 by Kale Stahl
"""

import json
import os
import sys
import tempfile
import threading
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from pokemontcgsdk.restclient import PokemonTcgException

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ProxyResolver as pd


class FakeCard:
    def __init__(self, name, number, set_code):
        self.name = name
        self.number = number
        self.set = SimpleNamespace(id=set_code.lower(), ptcgoCode=set_code)
        self.images = {"large": "https://example.test/card.png"}


class ResolveTests(unittest.TestCase):
    def test_highest_resolution_image_url_prefers_large_and_falls_back_to_small(self):
        self.assertEqual(
            pd.get_highest_resolution_image_url({
                "large": "https://example.test/large.png",
                "small": "https://example.test/small.png"
            }),
            "https://example.test/large.png"
        )
        self.assertEqual(
            pd.get_highest_resolution_image_url({
                "small": "https://example.test/small.png"
            }),
            "https://example.test/small.png"
        )

    def test_parse_line_accepts_hyphenated_ptcgo_codes(self):
        self.assertEqual(
            pd.parse_line("1 Promo card PR-NP 1"),
            (1, "Promo card", "PR-NP", "1")
        )

    def test_parse_line_accepts_api_card_id_fallback(self):
        self.assertEqual(
            pd.parse_line("2 Mew API:pop5-3"),
            (2, "Mew", "API", "pop5-3")
        )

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


class ImageUpscalingTests(unittest.TestCase):
    @staticmethod
    def _encode_image(size):
        image_buffer = BytesIO()
        Image.new("RGB", size, "white").save(image_buffer, format="PNG")
        return image_buffer.getvalue()

    @staticmethod
    def _response(content):
        return SimpleNamespace(
            content=content,
            status_code=200,
            raise_for_status=lambda: None
        )

    def test_get_image_upscales_to_target_without_downscaling_higher_resolution_source(self):
        target_size = (300, 600)
        low_url = "https://example.test/low-resolution.png"
        high_url = "https://example.test/high-resolution.png"
        cache_keys = (
            (low_url, *target_size),
            (high_url, *target_size)
        )
        self.addCleanup(
            lambda: self._clear_cached_images(cache_keys)
        )

        with patch.object(
            pd.image_session,
            "get",
            side_effect=[
                self._response(self._encode_image((100, 200))),
                self._response(self._encode_image((600, 1200)))
            ]
        ):
            upscaled_image = pd.get_image(low_url, target_size=target_size)
            high_resolution_image = pd.get_image(high_url, target_size=target_size)

        self.assertEqual(upscaled_image.size, target_size)
        self.assertEqual(high_resolution_image.size, (600, 1200))

    def test_get_image_preserves_source_transparency_when_upscaling(self):
        source = Image.new("RGBA", (100, 200), (255, 255, 255, 255))
        source.putpixel((0, 0), (0, 0, 0, 0))
        image_buffer = BytesIO()
        source.save(image_buffer, format="PNG")
        image_url = "https://example.test/transparent-card.png"
        cache_key = (image_url, 300, 600)
        self.addCleanup(
            lambda: self._clear_cached_images((cache_key,))
        )

        with patch.object(
            pd.image_session,
            "get",
            return_value=self._response(image_buffer.getvalue())
        ):
            upscaled_image = pd.get_image(image_url, target_size=(300, 600))

        self.assertEqual(upscaled_image.mode, "RGBA")
        self.assertEqual(upscaled_image.getpixel((0, 0))[3], 0)
        self.assertEqual(upscaled_image.getpixel((150, 300))[3], 255)

    def test_get_image_retries_transient_tls_connection_failure(self):
        image_url = "https://example.test/transient.png"
        target_size = (300, 600)
        cache_key = (image_url, *target_size)
        self.addCleanup(lambda: self._clear_cached_images((cache_key,)))

        with patch.object(
            pd.image_session,
            "get",
            side_effect=[
                pd.requests.exceptions.SSLError(
                    "EOF occurred in violation of protocol"
                ),
                self._response(self._encode_image((100, 200)))
            ]
        ) as get, patch.object(pd.time, "sleep") as sleep:
            image = pd.get_image(image_url, target_size=target_size)

        self.assertEqual(image.size, target_size)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(0.5)

    def test_corner_extension_insets_image_and_extends_patterned_edges(self):
        width, height = 200, 280
        image = Image.new("RGB", (width, height))
        pixels = image.load()
        for y in range(height):
            for x in range(width):
                pixels[x, y] = (x, y, (x + y) // 2)

        target_border_width = 30
        extended_image = pd.extend_card_corners(image, target_border_width)
        extension = target_border_width
        inner_image = image.resize(
            (width - 2 * extension, height - 2 * extension),
            Image.LANCZOS
        )

        self.assertTrue(pd.has_square_cropped_corners(image))
        self.assertFalse(pd.has_square_cropped_corners(extended_image))
        self.assertEqual(extended_image.mode, "RGBA")
        self.assertEqual(extended_image.size, image.size)
        self.assertEqual(extended_image.getpixel((0, 0))[3], 0)
        self.assertEqual(
            extended_image.getpixel((extension + 10, 0))[:3],
            inner_image.getpixel((10, 0))
        )
        self.assertEqual(
            extended_image.getpixel((0, extension + 10))[:3],
            inner_image.getpixel((0, 10))
        )
        self.assertEqual(
            extended_image.getpixel((extension, extension + 10))[:3],
            inner_image.getpixel((0, 10))
        )
        self.assertEqual(
            extended_image.getpixel((width - 1, extension + 10))[:3],
            inner_image.getpixel((inner_image.width - 1, 10))
        )
        self.assertEqual(
            extended_image.getpixel((extension + 10, height - 1))[:3],
            inner_image.getpixel((10, inner_image.height - 1))
        )

    def test_corner_extension_preserves_existing_border_patterns(self):
        width, height = 400, 560
        existing_border_width = 12
        target_border_width = 30
        image = Image.new("RGB", (width, height), (30, 70, 200))
        pixels = image.load()
        for y in range(height):
            for x in range(width):
                if (
                    x < existing_border_width
                    or x >= width - existing_border_width
                    or y < existing_border_width
                    or y >= height - existing_border_width
                ):
                    pixels[x, y] = (x % 200, 180, 60)

        extended_image = pd.extend_card_corners(image, target_border_width)
        border_colors = {
            extended_image.getpixel((x, target_border_width // 2))[:3]
            for x in range(target_border_width + 20, width - target_border_width - 20)
        }

        self.assertGreater(len(border_colors), 10)

    def test_corner_detection_ignores_antialiased_transparent_corners(self):
        image = Image.new("RGBA", (100, 140), (30, 70, 200, 0))
        alpha = Image.new("L", image.size, 0)
        ImageDraw.Draw(alpha).rounded_rectangle(
            (0, 0, image.width - 1, image.height - 1),
            radius=20,
            fill=255
        )
        alpha.putpixel((0, 0), 1)
        image.putalpha(alpha)

        self.assertFalse(pd.has_square_cropped_corners(image))

    def test_corner_extension_antialiases_rounded_edges(self):
        image = Image.new("RGB", (200, 280), (30, 70, 200))
        extended_image = pd.extend_card_corners(image, 30)
        radius = int(round(image.height * pd.CARD_CORNER_RADIUS_RATIO))
        corner_alpha = extended_image.getchannel("A").crop(
            (0, 0, radius + 3, radius + 3)
        )

        self.assertTrue(
            any(0 < alpha < 255 for alpha in corner_alpha.getdata())
        )

    def test_corner_mask_is_reused_for_same_sized_images(self):
        pd._get_rounded_card_mask.cache_clear()
        image = Image.new("RGB", (137, 191), (30, 70, 200))

        with patch(
            "ProxyResolver.ImageDraw.Draw",
            wraps=ImageDraw.Draw
        ) as draw:
            first = pd.extend_card_corners(image, 5)
            second = pd.extend_card_corners(image.copy(), 5)

        self.assertEqual(draw.call_count, 1)
        self.assertEqual(
            first.getchannel("A").tobytes(),
            second.getchannel("A").tobytes()
        )
        pd._get_rounded_card_mask.cache_clear()

    def test_corner_extension_targets_total_border_width_including_existing_border(self):
        width, height = 400, 560
        existing_border_width = 12
        target_border_width = 30
        image = Image.new("RGB", (width, height), (220, 180, 60))
        ImageDraw.Draw(image).rectangle(
            (
                existing_border_width,
                existing_border_width,
                width - existing_border_width - 1,
                height - existing_border_width - 1
            ),
            fill=(30, 70, 200)
        )

        extended_image = pd.extend_card_corners(image, target_border_width)
        side_samples = (
            [(x, height // 2) for x in range(width)],
            [(width - 1 - x, height // 2) for x in range(width)],
            [(width // 2, y) for y in range(height)],
            [(width // 2, height - 1 - y) for y in range(height)]
        )
        for samples in side_samples:
            border_width = next(
                distance
                for distance, position in enumerate(samples)
                if (
                    extended_image.getpixel(position)[2]
                    > extended_image.getpixel(position)[0]
                )
            )
            self.assertAlmostEqual(
                border_width,
                target_border_width,
                delta=2
            )

    def test_corner_extension_scales_down_an_existing_border_wider_than_target(self):
        width, height = 400, 560
        existing_border_width = 40
        target_border_width = 30
        image = Image.new("RGB", (width, height), (220, 180, 60))
        ImageDraw.Draw(image).rectangle(
            (
                existing_border_width,
                existing_border_width,
                width - existing_border_width - 1,
                height - existing_border_width - 1
            ),
            fill=(30, 70, 200)
        )

        extended_image = pd.extend_card_corners(image, target_border_width)
        left_border_width = next(
            x
            for x in range(width)
            if extended_image.getpixel((x, height // 2))[2]
            > extended_image.getpixel((x, height // 2))[0]
        )
        self.assertAlmostEqual(
            left_border_width,
            target_border_width,
            delta=2
        )

    def test_corner_extension_ignores_art_intruding_into_center_edge(self):
        width, height = 400, 560
        existing_border_width = 12
        target_border_width = 30
        image = Image.new("RGB", (width, height), (220, 180, 60))
        draw = ImageDraw.Draw(image)
        draw.rectangle(
            (
                existing_border_width,
                existing_border_width,
                width - existing_border_width - 1,
                height - existing_border_width - 1
            ),
            fill=(30, 70, 200)
        )
        draw.rectangle(
            (0, height // 4, 28, height * 3 // 4),
            fill=(230, 20, 40)
        )
        draw.rectangle(
            (width - 29, height // 4, width - 1, height * 3 // 4),
            fill=(230, 20, 40)
        )

        extended_image = pd.extend_card_corners(image, target_border_width)
        corner_side_y = int(height * 0.15)
        left_border_width = next(
            x
            for x in range(width)
            if extended_image.getpixel((x, corner_side_y))[2]
            > extended_image.getpixel((x, corner_side_y))[0]
        )
        self.assertAlmostEqual(
            left_border_width,
            target_border_width,
            delta=2
        )

    def test_corner_extension_ignores_artwork_boundaries_inside_thin_border(self):
        width, height = 400, 560
        image = Image.new("RGB", (width, height), (220, 190, 60))
        draw = ImageDraw.Draw(image)
        draw.rectangle((8, 8, width - 9, height - 9), fill=(20, 70, 200))
        draw.rectangle((30, 30, width - 31, height - 31), fill=(220, 20, 30))

        estimated_width = pd._estimate_existing_border_width(image, 60)
        extended_image = pd.extend_card_corners(image, 30)
        left_border_width = next(
            x
            for x in range(width)
            if extended_image.getpixel((x, int(height * 0.15)))[2]
            > extended_image.getpixel((x, int(height * 0.15)))[0]
        )

        self.assertAlmostEqual(estimated_width, 8, delta=2)
        self.assertAlmostEqual(left_border_width, 30, delta=2)

    def test_border_detection_ignores_print_resolution_pixel_artifacts(self):
        image = Image.new("RGB", (1528, 2100), (30, 70, 200))
        ImageDraw.Draw(image).point((80, 315), fill=(240, 240, 20))

        self.assertEqual(
            pd._estimate_existing_border_width(image, 116),
            0
        )

    @staticmethod
    def _clear_cached_images(cache_keys):
        with pd.image_cache_lock:
            for cache_key in cache_keys:
                pd.image_cache.pop(cache_key, None)


class LimitlessLookupTests(unittest.TestCase):
    def setUp(self):
        with pd.api_set_cards_cache_lock:
            pd.api_set_cards_cache.clear()
        self.card_cache_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.card_cache_directory.cleanup)
        card_cache_patcher = patch.object(
            pd,
            "CARD_LOOKUP_CACHE_PATH",
            os.path.join(self.card_cache_directory.name, "cards.sqlite3")
        )
        card_cache_patcher.start()
        self.addCleanup(card_cache_patcher.stop)

    def test_successful_exact_card_lookup_is_reused_from_persistent_cache(self):
        card = {
            "id": "sv1-25",
            "name": "Pikachu",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {
                "large": "https://example.test/pikachu.png",
                "small": "https://example.test/pikachu-small.png"
            }
        }
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]

        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[card]
        ) as fetch:
            first = pd.build_decklist_image_list(
                ["2 Pikachu SVI 25"],
                set_records
            )

        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=AssertionError("Cached card should not query the API")
        ), patch.object(
            pd,
            "fetch_cards_by_set_ids",
            side_effect=AssertionError("Cached card should not use fallback")
        ):
            second = pd.build_decklist_image_list(
                ["2 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(first[0], ["https://example.test/pikachu.png"] * 2)

    def test_failed_card_lookup_is_not_cached(self):
        card = {
            "id": "sv1-25",
            "name": "Pikachu",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/pikachu.png"}
        }
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]
        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=RuntimeError(
                "Pokémon TCG API returned HTTP 502 after 3 attempts"
            )
        ), patch.object(
            pd,
            "fetch_cards_by_set_ids",
            return_value=([], {"25": "HTTP 502"})
        ), patch.object(pd.time, "sleep"):
            _, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(len(missing), 1)
        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[card]
        ) as fetch:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        fetch.assert_called_once()
        self.assertEqual(images, ["https://example.test/pikachu.png"])
        self.assertEqual(missing, [])

    def test_api_http_error_is_bounded_and_does_not_send_empty_api_key(self):
        response = SimpleNamespace(
            ok=False,
            status_code=502,
            headers={"Content-Type": "text/html"},
            text="<html>" + ("failure details" * 100)
        )

        with patch.object(pd.api_session, "get", return_value=response) as get, \
                patch.object(pd.RestClient, "api_key", ""), \
                patch.dict(os.environ, {"API_KEY": "", "POKEMONTCG_IO_API_KEY": ""}), \
                patch.object(pd.time, "sleep"):
            with self.assertRaisesRegex(
                RuntimeError,
                "HTTP 502 after 3 attempts: upstream service returned an HTML error page"
            ):
                pd.fetch_limitless_cards("set.id:sv1 number:25", 1)

        self.assertNotIn("X-Api-Key", get.call_args.kwargs["headers"])
        self.assertEqual(get.call_count, 3)

    def test_api_retries_transient_gateway_failure(self):
        error_response = SimpleNamespace(
            ok=False,
            status_code=502,
            headers={"Content-Type": "text/html"},
            text="<html>temporary gateway error</html>"
        )
        success_response = SimpleNamespace(
            ok=True,
            json=lambda: {"data": []}
        )

        with patch.object(
            pd.api_session,
            "get",
            side_effect=[error_response, success_response]
        ) as get, patch.object(pd.time, "sleep"), patch.dict(
            os.environ,
            {"API_KEY": "", "POKEMONTCG_IO_API_KEY": ""}
        ):
            cards = pd.fetch_limitless_cards("set.id:sv1 number:25", 1)

        self.assertEqual(cards, [])
        self.assertEqual(get.call_count, 2)

    def test_exact_card_lookup_uses_authenticated_api_card_endpoint(self):
        card = {"id": "ex7-85", "number": "85", "set": {"id": "ex7"}}
        response = SimpleNamespace(ok=True, json=lambda: {"data": card})

        with patch.object(pd.api_session, "get", return_value=response) as get, \
                patch.object(pd.RestClient, "api_key", "test-key"):
            result = pd.fetch_card_by_id("ex7-85")

        self.assertEqual(result, card)
        get.assert_called_once_with(
            "{}/ex7-85".format(pd.API_CARDS_URL),
            params=None,
            headers={"User-Agent": "Mozilla/5.0", "X-Api-Key": "test-key"},
            timeout=20
        )

    def test_set_lookup_queries_api_set_ids_and_caches_requested_cards(self):
        card = {
            "name": "API card name",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/card.png"}
        }

        with patch.object(pd, "fetch_limitless_cards", return_value=[card]) as fetch:
            first_result = pd.fetch_cards_by_set_ids(["sv1"], ["25"])
            second_result = pd.fetch_cards_by_set_ids(["sv1"], ["25"])

        self.assertEqual(first_result, [card])
        self.assertEqual(second_result, [card])
        fetch.assert_called_once_with(
            "set.id:sv1 number:25",
            1,
            pd.CARD_QUERY_PAGE_SIZE
        )

    def test_set_lookup_queries_mapped_api_sets_and_numbers_together(self):
        first_card = {
            "name": "First",
            "number": "1",
            "set": {"id": "base1"},
            "images": {"large": "https://example.test/first.png"}
        }
        second_card = {
            "name": "Second",
            "number": "2",
            "set": {"id": "base2"},
            "images": {"large": "https://example.test/second.png"}
        }
        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[first_card, second_card]
        ) as fetch:
            cards = pd.fetch_cards_by_set_ids(
                ["base2", "base1"],
                ["1", "2"]
            )

        self.assertEqual([card["set"]["id"] for card in cards], ["base1", "base2"])
        fetch.assert_called_once_with(
            "(set.id:base1 OR set.id:base2) (number:1 OR number:2)",
            1,
            pd.CARD_QUERY_PAGE_SIZE
        )

    def test_decklist_set_lookups_run_concurrently_and_report_progress(self):
        barrier = threading.Barrier(2)
        progress = []

        def fetch_set(api_set_ids, collector_numbers, **kwargs):
            barrier.wait(timeout=5)
            api_set_id = api_set_ids[0]
            number = collector_numbers[0]
            card = {
                "name": api_set_id,
                "number": number,
                "set": {"id": api_set_id},
                "images": {"large": "https://example.test/{}.png".format(api_set_id)}
            }
            return [card], {}

        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[]
        ), patch.object(
            pd,
            "fetch_cards_by_set_ids",
            side_effect=fetch_set
        ):
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu SVI 25", "1 Mew PAL 1"],
                [
                    {"id": "sv1", "limitlessId": "SVI"},
                    {"id": "sv2", "limitlessId": "PAL"}
                ],
                progress_callback=lambda *event: progress.append(event)
            )

        self.assertEqual(
            set(images),
            {
                "https://example.test/sv1.png",
                "https://example.test/sv2.png"
            }
        )
        self.assertEqual(missing, [])
        self.assertEqual(progress[0], ("lookup", 0, 1))
        self.assertEqual(progress[1], ("lookup", 1, 1))
        self.assertEqual(progress[2], ("fallback", 0, 2))
        self.assertEqual(progress[-1], ("fallback", 2, 2))

    def test_set_lookup_falls_back_to_exact_api_card_id_if_query_fails(self):
        card = {
            "name": "API card name",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/card.png"}
        }
        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=RuntimeError("query unavailable")
        ), patch.object(pd, "fetch_card_by_id", return_value=card) as fetch:
            cards = pd.fetch_cards_by_set_ids(["sv1"], ["25"])

        self.assertEqual(cards, [card])
        fetch.assert_called_once_with("sv1-25")

    def test_set_lookup_retries_missing_number_with_an_exact_rest_query(self):
        card = {
            "id": "sv1-25",
            "name": "API card name",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/card.png"}
        }

        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=[RuntimeError("temporary gateway failure"), [card]]
        ) as fetch, patch.object(pd, "fetch_card_by_id") as fetch_by_id:
            cards = pd.fetch_cards_by_set_ids(["sv1"], ["25"])

        self.assertEqual(cards, [card])
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            ["set.id:sv1 number:25", "set.id:sv1 number:25"]
        )
        fetch_by_id.assert_not_called()

    def test_set_lookup_retries_transient_failure_for_the_full_number_batch(self):
        cards = [
            {
                "name": "Nuzleaf",
                "number": "41",
                "set": {"id": "ex12"},
                "images": {"large": "https://example.test/nuzleaf.png"}
            },
            {
                "name": "Roselia",
                "number": "42",
                "set": {"id": "ex12"},
                "images": {"large": "https://example.test/roselia.png"}
            }
        ]
        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=[
                RuntimeError("Pokémon TCG API returned HTTP 500 after 3 attempts"),
                cards
            ]
        ) as fetch, patch.object(pd.time, "sleep"), patch.object(
            pd,
            "fetch_card_by_id"
        ) as fetch_by_id:
            result = pd.fetch_cards_by_set_ids(["ex12"], ["41", "42"])

        self.assertEqual(result, cards)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            [
                "set.id:ex12 (number:41 OR number:42)",
                "set.id:ex12 (number:41 OR number:42)"
            ]
        )
        fetch_by_id.assert_not_called()

    def test_set_lookup_falls_back_to_exact_card_id_after_transient_batch_failure(self):
        card = {
            "id": "sv1-25",
            "name": "API card name",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {"large": "https://example.test/card.png"}
        }
        gateway_error = RuntimeError(
            "Pokémon TCG API returned HTTP 502 after 3 attempts"
        )

        with patch.object(
            pd,
            "fetch_limitless_cards",
            side_effect=gateway_error
        ) as fetch, patch.object(
            pd,
            "fetch_card_by_id",
            return_value=card
        ) as fetch_by_id, patch.object(pd.time, "sleep"):
            cards, errors = pd.fetch_cards_by_set_ids(
                ["sv1"],
                ["25"],
                include_errors=True
            )

        self.assertEqual(cards, [card])
        self.assertEqual(errors, {})
        self.assertEqual(fetch.call_count, 2)
        fetch_by_id.assert_called_once_with("sv1-25")

    def test_set_without_ptcgo_code_uses_exact_api_card_id(self):
        card = {
            "id": "pop5-3",
            "name": "Mew",
            "number": "3",
            "set": {"id": "pop5"},
            "images": {"large": "https://example.test/mew.png"}
        }
        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(pd, "fetch_card_by_id", return_value=card) as find:
            cards = pd.fetch_cards_by_set_ids(["pop5"], ["3"])

        self.assertEqual(cards, [card])
        find.assert_called_once_with("pop5-3")

    def test_empty_or_unrecognized_decklist_fails_before_api_lookup(self):
        with patch.object(pd, "fetch_cards_by_set_ids", side_effect=AssertionError("API lookup should not run")):
            with self.assertRaisesRegex(ValueError, "No valid Limitless card lines"):
                pd.build_decklist_image_list(["Pokémon: 0"], [])

    def test_limitless_lookup_batches_by_set_and_matches_collector_number(self):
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

        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[card, second_card]
        ) as fetch_cards:
            images, missing, _ = pd.build_decklist_image_list(
                ["2 Pikachu SVI 25", "1 Raichu SVI 26"],
                set_records
            )

        self.assertEqual(images, [image_url, image_url, "https://example.test/raichu.png"])
        self.assertEqual(missing, [])
        self.assertEqual(fetch_cards.call_count, 1)
        query = fetch_cards.call_args.args[0]
        self.assertIn("(set.id:sv1 number:25)", query)
        self.assertIn("(set.id:sv1 number:26)", query)
        self.assertEqual(fetch_cards.call_args.args[1:], (1, pd.CARD_QUERY_PAGE_SIZE))

    def test_bulk_queries_split_before_reaching_safe_url_length(self):
        deck_lines = [
            "1 Card SVI {}".format(number)
            for number in range(1, 201)
        ]

        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[]
        ) as fetch, patch.object(
            pd,
            "fetch_cards_by_set_ids",
            return_value=[]
        ):
            _, missing, _ = pd.build_decklist_image_list(
                deck_lines,
                [{"id": "sv1", "limitlessId": "SVI"}]
            )

        self.assertEqual(len(missing), len(deck_lines))
        self.assertGreater(fetch.call_count, 1)
        for call in fetch.call_args_list:
            url = pd.requests.Request(
                "GET",
                pd.API_CARDS_URL,
                params={
                    "q": call.args[0],
                    "page": call.args[1],
                    "pageSize": call.args[2]
                }
            ).prepare().url
            self.assertLessEqual(len(url), pd.MAX_API_QUERY_URL_LENGTH)

    def test_ptcgo_decklist_uses_the_mapped_ptcgo_code(self):
        card = {
            "name": "Promo card",
            "number": "1",
            "set": {"id": "pop1"},
            "images": {"large": "https://example.test/card.png"}
        }
        set_records = [{
            "id": "pop1",
            "limitlessId": "P1",
            "ptcgoCode": "PR-NP"
        }]

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(
                    pd,
                    "fetch_cards_by_set_ids",
                    return_value=[card]
                ) as fetch_cards:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Promo card PR-NP 1"],
                set_records,
                pd.PTCGO_FORMAT
            )

        self.assertEqual(images, ["https://example.test/card.png"])
        self.assertEqual(missing, [])
        fetch_cards.assert_called_once_with(
            ["pop1"],
            ["1"],
            number_candidates={"1": ("1",)},
            include_errors=True
        )

    def test_energy_pseudo_set_resolves_basic_energies_by_name(self):
        cards = [
            {
                "name": "Basic {F} Energy",
                "number": "6",
                "set": {"id": "sve"},
                "images": {"large": "https://example.test/fighting.png"}
            },
            {
                "name": "Basic {M} Energy",
                "number": "8",
                "set": {"id": "sve"},
                "images": {"large": "https://example.test/metal.png"}
            }
        ]
        set_records = [{
            "id": "sve",
            "name": "Scarlet & Violet Energies",
            "limitlessId": "SVE",
            "ptcgoCode": "SVE"
        }]

        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=cards
        ) as fetch, patch.object(
            pd,
            "fetch_cards_by_set_ids",
            side_effect=AssertionError("Energy aliases should use name lookup")
        ):
            images, missing, records = pd.build_decklist_image_list(
                [
                    "7 Fighting Energy Energy 23",
                    "4 Metal Energy Energy 25"
                ],
                set_records,
                pd.PTCGO_FORMAT
            )

        self.assertEqual(
            images,
            ["https://example.test/fighting.png"] * 7
            + ["https://example.test/metal.png"] * 4
        )
        self.assertEqual(missing, [])
        self.assertEqual(len(records), 2)
        self.assertIn("name:*Energy*", fetch.call_args.args[0])

    def test_ptcgo_code_without_limitless_id_resolves_by_api_set_id(self):
        card = {
            "name": "Trainer Gallery card",
            "number": "TG01",
            "set": {"id": "swsh9tg"},
            "images": {"large": "https://example.test/tg.png"}
        }
        set_records = [{
            "id": "swsh9tg",
            "ptcgoCode": "BRS"
        }]

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(
                    pd,
                    "fetch_cards_by_set_ids",
                    return_value=[card]
                ) as fetch_cards:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Trainer Gallery card BRS TG01"],
                set_records,
                pd.PTCGO_FORMAT
            )

        self.assertEqual(images, ["https://example.test/tg.png"])
        self.assertEqual(missing, [])
        fetch_cards.assert_called_once_with(
            ["swsh9tg"],
            ["TG01"],
            number_candidates={"TG01": ("TG01",)},
            include_errors=True
        )

    def test_api_card_id_decklist_fallback_fetches_exact_card_id(self):
        card = {
            "id": "pop5-3",
            "name": "Mew",
            "number": "3",
            "set": {"id": "pop5"},
            "images": {"large": "https://example.test/mew.png"}
        }
        with patch.object(
            pd,
            "fetch_card_by_id",
            return_value=card
        ) as fetch_by_id:
            images, missing, records = pd.build_decklist_image_list(
                ["2 Mew API:pop5-3"],
                [],
                pd.PTCGO_FORMAT
            )

        self.assertEqual(images, ["https://example.test/mew.png"] * 2)
        self.assertEqual(missing, [])
        self.assertEqual(records[0][0]["set_code"], "API")
        self.assertEqual(records[0][0]["number"], "pop5-3")
        fetch_by_id.assert_called_once_with("pop5-3")

    def test_api_card_id_lookup_falls_back_to_set_and_number_after_http_error(self):
        card = {
            "id": "g1-28a",
            "name": "Jolteon-EX",
            "number": "28a",
            "set": {"id": "g1"},
            "images": {"large": "https://example.test/jolteon-ex.png"}
        }
        with patch.object(
            pd,
            "fetch_card_by_id",
            side_effect=RuntimeError(
                "Pokémon TCG API returned HTTP 500 after 3 attempts"
            )
        ) as fetch_by_id, patch.object(
            pd,
            "fetch_cards_by_set_ids",
            return_value=([card], {})
        ) as fetch_by_set_and_number:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Jolteon-EX API:g1-28a"],
                [{"id": "g1", "limitlessId": "GEN", "ptcgoCode": "GEN"}],
                pd.PTCGO_FORMAT
            )

        self.assertEqual(
            images,
            ["https://example.test/jolteon-ex.png"]
        )
        self.assertEqual(missing, [])
        fetch_by_id.assert_called_once_with("g1-28a")
        fetch_by_set_and_number.assert_called_once_with(
            ["g1"],
            ["28a"],
            include_errors=True
        )

    def test_limitless_promo_numbers_are_mapped_to_api_number_prefixes(self):
        set_records = [
            {"id": "bwp", "limitlessId": "BWP", "ptcgoCode": "PR-BLW"},
            {"id": "dpp", "limitlessId": "DPP", "ptcgoCode": "PR-DPP"},
            {"id": "smp", "limitlessId": "SMP", "ptcgoCode": "PR-SM"}
        ]
        cards = [
            {
                "name": "Snivy",
                "number": "BW06",
                "set": {"id": "bwp"},
                "images": {"large": "https://example.test/snivy.png"}
            },
            {
                "name": "N",
                "number": "BW100",
                "set": {"id": "bwp"},
                "images": {"large": "https://example.test/n.png"}
            },
            {
                "name": "Tropical Beach",
                "number": "BW50",
                "set": {"id": "bwp"},
                "images": {"large": "https://example.test/beach.png"}
            },
            {
                "name": "Toxicroak G",
                "number": "DP41",
                "set": {"id": "dpp"},
                "images": {"large": "https://example.test/toxicroak.png"}
            },
            {
                "name": "Solgaleo-GX",
                "number": "SM104",
                "set": {"id": "smp"},
                "images": {"large": "https://example.test/solgaleo.png"}
            }
        ]
        deck_lines = [
            "1 Snivy BWP 6",
            "1 N BWP 100",
            "1 Tropical Beach BWP 50",
            "1 Toxicroak G DPP 41",
            "1 Solgaleo-GX SMP 104"
        ]

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(
                    pd,
                    "fetch_cards_by_set_ids",
                    return_value=cards
                ) as fetch_cards:
            images, missing, records = pd.build_decklist_image_list(deck_lines, set_records)

        self.assertEqual(missing, [])
        self.assertEqual(len(records), 5)
        self.assertEqual(len(images), 5)
        queried_numbers = {
            call.args[0][0]: call.kwargs["number_candidates"]
            for call in fetch_cards.call_args_list
        }
        self.assertTrue(
            {"BW06", "BW100", "BW50"}.issubset(
                {
                    number
                    for candidates in queried_numbers["bwp"].values()
                    for number in candidates
                }
            )
        )
        self.assertIn("DP41", queried_numbers["dpp"]["41"])
        self.assertIn("SM104", queried_numbers["smp"]["104"])

    def test_ptcgo_promo_codes_use_the_mapped_limitless_number_rules(self):
        set_records = [
            {"id": "smp", "limitlessId": "SMP", "ptcgoCode": "PR-SM"}
        ]
        card = {
            "name": "Solgaleo-GX",
            "number": "SM104",
            "set": {"id": "smp"},
            "images": {"large": "https://example.test/solgaleo.png"}
        }

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(
                    pd,
                    "fetch_cards_by_set_ids",
                    return_value=[card]
                ) as fetch_cards:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Solgaleo-GX PR-SM 104"],
                set_records,
                pd.PTCGO_FORMAT
            )

        self.assertEqual(images, ["https://example.test/solgaleo.png"])
        self.assertEqual(missing, [])
        self.assertIn("SM104", fetch_cards.call_args.kwargs["number_candidates"]["104"])

    def test_partial_lookup_keeps_found_cards_and_reports_failed_numbers(self):
        found_card = {
            "name": "Snivy",
            "number": "BW06",
            "set": {"id": "bwp"},
            "images": {"large": "https://example.test/snivy.png"}
        }
        set_records = [{"id": "bwp", "limitlessId": "BWP"}]
        with patch.object(
            pd,
            "fetch_limitless_cards",
            return_value=[]
        ), patch.object(
            pd,
            "fetch_cards_by_set_ids",
            return_value=(
                [found_card],
                {"100": "HTTP 500 while looking up BWP 100"}
            )
        ):
            images, missing, records = pd.build_decklist_image_list(
                ["1 Snivy BWP 6", "10 N BWP 100"],
                set_records
            )

        self.assertEqual(images, ["https://example.test/snivy.png"])
        self.assertEqual(len(records), 1)
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["name"], "N")
        self.assertIn("HTTP 500", missing[0]["error"])

    def test_lookup_uses_set_and_number_when_api_name_differs(self):
        card = {
            "name": "Rayquaza ☆",
            "number": "107",
            "set": {"id": "ex9"},
            "images": {"large": "https://example.test/card.png"}
        }
        set_records = [{"id": "ex9", "limitlessId": "DX"}]

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(pd, "fetch_cards_by_set_ids", return_value=[card]):
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Rayquaza Star DX 107"],
                set_records
            )

        self.assertEqual(images, ["https://example.test/card.png"])
        self.assertEqual(missing, [])

    def test_set_and_number_lookup_uses_first_result_when_records_repeat(self):
        cards = [
            {
                "name": "Card A",
                "number": "25",
                "set": {"id": "sv1"},
                "images": {"large": "https://example.test/a.png"}
            },
            {
                "name": "Card B",
                "number": "25",
                "set": {"id": "sv1"},
                "images": {"large": "https://example.test/b.png"}
            }
        ]
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(pd, "fetch_cards_by_set_ids", return_value=cards):
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(images, ["https://example.test/a.png"])
        self.assertEqual(missing, [])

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

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(
                    pd,
                    "fetch_cards_by_set_ids",
                    return_value=[card]
                ) as fetch_cards:
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu HIF 1"],
                set_records
            )

        self.assertEqual(fetch_cards.call_args.args, (["sm115", "sma"], ["1"]))
        self.assertEqual(
            fetch_cards.call_args.kwargs,
            {"number_candidates": {"1": ("1",)}, "include_errors": True}
        )
        self.assertEqual(images, ["https://example.test/card.png"])
        self.assertEqual(missing, [])

    def test_api_error_bytes_are_decoded_for_missing_card_report(self):
        set_records = [{"id": "sv1", "limitlessId": "SVI"}]
        api_error = PokemonTcgException(b'{"error":"API key invalid"}')

        with patch.object(pd, "fetch_limitless_cards", return_value=[]), \
                patch.object(pd, "fetch_cards_by_set_ids", side_effect=api_error):
            images, missing, _ = pd.build_decklist_image_list(
                ["1 Pikachu SVI 25"],
                set_records
            )

        self.assertEqual(images, [])
        self.assertIn("API lookup failed", missing[0]["error"])
        self.assertIn("API key invalid", missing[0]["error"])

    def test_empty_api_exception_message_includes_exception_type_and_args(self):
        class EmptyMessageError(Exception):
            def __str__(self):
                return ""

        error = EmptyMessageError("upstream unavailable")

        self.assertEqual(
            pd.exception_message(error),
            "EmptyMessageError: ('upstream unavailable',)"
        )
        self.assertIn(
            "PokemonTcgException",
            pd.exception_message(PokemonTcgException(b""))
        )

    def test_selected_decklist_resolves_every_entry_by_set_and_number(self):
        source_dir = os.path.dirname(
            os.path.dirname(os.path.abspath(pd.__file__))
        )
        with open(os.path.join(source_dir, "decklist.txt"), encoding="utf-8") as decklist_file:
            deck_lines = decklist_file.read().splitlines()
        with open(
            os.path.join(source_dir, "ProxyPrintGUI", "en_sets.json"),
            encoding="utf-8"
        ) as set_file:
            set_records = json.load(set_file)

        set_ids_by_code = {}
        for set_record in set_records:
            if set_record.get("limitlessId") and set_record.get("id"):
                set_ids_by_code.setdefault(
                    set_record["limitlessId"].upper(),
                    set()
                ).add(set_record["id"])

        api_cards = []
        seen = set()
        total_requested = 0
        for line in deck_lines:
            parsed = pd.parse_line(line)
            if parsed is None:
                continue
            count, _, set_code, number = parsed
            key = (set_code.upper(), number.upper())
            total_requested += count
            if key in seen:
                continue
            seen.add(key)
            api_set_id = sorted(set_ids_by_code[set_code.upper()])[0]
            api_cards.append({
                "name": "API name intentionally differs",
                "number": number,
                "set": {"id": api_set_id},
                "images": {
                    "large": "https://example.test/{}-{}.png".format(*key)
                }
            })

        def find_cards_for_query(query, page, page_size):
            matching_cards = [
                card for card in api_cards
                if "set.id:{}".format(card["set"]["id"]) in query
                and "number:{}".format(card["number"]) in query
            ]
            start = (page - 1) * page_size
            return matching_cards[start:start + page_size]

        with patch.object(pd, "fetch_limitless_cards", side_effect=find_cards_for_query):
            image_urls, missing_cards, image_records = pd.build_decklist_image_list(
                deck_lines,
                set_records
            )

        self.assertEqual(missing_cards, [])
        self.assertEqual(len(image_records), len(seen))
        self.assertEqual(len(image_urls), total_requested)


if __name__ == "__main__":
    unittest.main()
