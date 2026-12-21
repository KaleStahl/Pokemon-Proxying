'''
PDFGenerator.py
Created on 2026-08-24 by Kale Stahl
Last Updated on 2026-12-21 by Kale Stahl
'''

import json
import math
import os
import textwrap
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.lib.units import inch, mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
import reportlab.rl_config as rl_config
import reportlab

import ProxyResolver as proxies
import CustomCards
from PDFOptions import PDFOptions


class PDFGenerator:
    """
    PDFGenerator is responsible for resolving decklists, preparing card images, and generating PDFs for the cards.
    """

    _MAX_PRINT_IMAGE_CACHE_BYTES = 128 * 1024 * 1024
    _REPORTLAB_ENCODING_LOCK = threading.RLock()

    def __init__(self):
        """
        Initializes the image, preview, and border-extension caches.

        Returns
        -------
        None
        """
        self._prepared_decklists = {}
        self._preview_images_by_card = {}
        self._border_extension_candidates = {}
        self._border_extension_overrides = {}
        self._border_extension_selections = {}
        self._border_extension_items_by_decklist = {}
        self._print_image_cache = {
            "images": OrderedDict(),
            "size_bytes": 0,
            "lock": threading.RLock()
        }

    @staticmethod
    def _getCardKey(decklist_format, set_code, number):
        """
        Builds a stable key for a card in a decklist.

        Parameters
        ----------
        decklist_format : str
            The decklist format.
        set_code : str
            The card's set code.
        number : str
            The card number or custom image path.

        Returns
        -------
        tuple
            The normalized decklist format, set code, and card number.
        """
        if set_code.upper() == "CUSTOM":
            try:
                number = os.path.relpath(os.path.abspath(number))
            except ValueError:
                pass
            number = os.path.normcase(number).upper()
        else:
            number = number.upper()
        return (decklist_format, set_code.upper(), number)

    @staticmethod
    @lru_cache(maxsize=64)
    def _loadLocalImage(image_path, target_width, target_height, _modified_ns):
        """
        Loads, scales, and adjusts a local card image.

        Parameters
        ----------
        image_path : str
            Path to the source image.
        target_width : int
            Minimum output width in pixels.
        target_height : int
            Minimum output height in pixels.
        _modified_ns : int
            Source modification time used to invalidate cached results.

        Returns
        -------
        PIL.Image.Image
            The processed card image.
        """
        with Image.open(image_path) as source_image:
            source_image = source_image.copy()
        has_alpha = (
            "A" in source_image.getbands()
            or "transparency" in source_image.info
        )
        if has_alpha:
            source_image = source_image.convert("RGBA")
            alpha = source_image.getchannel("A")
            image = source_image.convert("RGB")
        else:
            alpha = None
            image = source_image.convert("RGB")

        source_width, source_height = image.size
        scale = max(
            target_width / source_width,
            target_height / source_height,
            1.0
        )
        resized_size = (
            int(math.ceil(source_width * scale)),
            int(math.ceil(source_height * scale))
        )
        if image.size != resized_size:
            image = image.resize(resized_size, Image.LANCZOS)
        if alpha is not None and alpha.size != resized_size:
            alpha = alpha.resize(resized_size, Image.LANCZOS)

        image = ImageEnhance.Color(image).enhance(proxies.SATURATION)
        image = ImageEnhance.Brightness(image).enhance(proxies.BRIGHTNESS)
        image = ImageEnhance.Contrast(image).enhance(proxies.CONTRAST)
        image = proxies.adjust_gamma(image, 0.92)
        image = image.filter(
            ImageFilter.UnsharpMask(
                radius=0.5,
                percent=120,
                threshold=2
            )
        )
        if alpha is not None:
            image.putalpha(alpha)
        return image

    @staticmethod
    def _getImageSource(image_source, target_size=None):
        """
        Loads a local image or downloads an HTTP image at the requested size.

        Parameters
        ----------
        image_source : str
            Local image path or HTTP(S) URL.
        target_size : tuple of int, optional
            Requested image width and height in pixels.

        Returns
        -------
        PIL.Image.Image
            The loaded and processed image.

        Raises
        ------
        ValueError
            If the target dimensions are invalid.
        FileNotFoundError
            If a local image path does not exist.
        """
        if os.path.isfile(image_source):
            if target_size is None:
                target_size = (proxies.TARGET_W, proxies.TARGET_H)
            if len(target_size) != 2:
                raise ValueError("Image target size must contain a width and height.")
            target_width, target_height = (int(size) for size in target_size)
            if target_width <= 0 or target_height <= 0:
                raise ValueError("Image target dimensions must be greater than zero.")
            image_path = os.path.abspath(image_source)
            modified_ns = os.stat(image_path).st_mtime_ns
            return PDFGenerator._loadLocalImage(
                image_path,
                target_width,
                target_height,
                modified_ns
            ).copy()
        if not str(image_source).lower().startswith(("http://", "https://")):
            raise FileNotFoundError(
                "Custom card image file does not exist: {}".format(image_source)
            )
        return proxies.get_image(image_source, target_size=target_size)

    def fetch_images(
        self,
        decklist,
        decklist_format=proxies.LIMITLESS_FORMAT,
        progress_callback=None,
        options=None
    ):
        """
        Resolves a decklist and caches its card images.

        Parameters
        ----------
        decklist : str
            Card entries to resolve.
        decklist_format : str
            Format used to parse the decklist.
        progress_callback : callable, optional
            Receives lookup progress updates.
        options : PDFOptions, optional
            PDF settings used when preparing images.

        Returns
        -------
        tuple
            Image URLs and card entries that could not be resolved.
        """
        decklist = decklist.strip()
        cache_key = (decklist_format, decklist)
        cached_result = self._prepared_decklists.get(cache_key)
        if cached_result is not None:
            missing_cards = list(cached_result[0])
            image_records = list(cached_result[1])
        else:
            set_data_path = os.path.join(os.path.dirname(__file__), "en_sets.json")
            with open(set_data_path, "r", encoding="utf-8") as set_data_file:
                set_records = json.load(set_data_file)
            standard_lines = []
            custom_records = {}
            for line in decklist.splitlines():
                custom_card = CustomCards.parse_custom_line(line)
                if custom_card is None:
                    standard_lines.append(line)
                    continue
                image_path = os.path.abspath(custom_card["image_path"])
                path_key = os.path.normcase(image_path)
                record = custom_records.get(path_key)
                if record is None:
                    record = {
                        "item": {
                            "name": custom_card["name"],
                            "number": image_path,
                            "set_code": "CUSTOM",
                            "custom_set_code": custom_card["set_code"],
                            "custom_number": custom_card["number"]
                        },
                        "count": 0,
                        "image_path": image_path
                    }
                    custom_records[path_key] = record
                record["count"] += custom_card["count"]

            if any(proxies.parse_line(line) for line in standard_lines):
                _, missing_cards, image_records = (
                    proxies.build_decklist_image_list(
                        standard_lines,
                        set_records,
                        decklist_format,
                        progress_callback=progress_callback
                    )
                )
            elif custom_records:
                missing_cards = []
                image_records = []
            else:
                _, missing_cards, image_records = (
                    proxies.build_decklist_image_list(
                        standard_lines,
                        set_records,
                        decklist_format,
                        progress_callback=progress_callback
                    )
                )

            image_records.extend(
                (
                    record["item"],
                    record["count"],
                    record["image_path"]
                )
                for record in custom_records.values()
            )
            card_order = {}
            for line_index, line in enumerate(decklist.splitlines()):
                parsed = CustomCards.parse_line(line)
                if parsed is None:
                    continue
                _, _, set_code, number = parsed
                key = self._getCardKey(decklist_format, set_code, number)
                card_order.setdefault(key, line_index)
            image_records.sort(
                key=lambda record: card_order.get(
                    self._getCardKey(
                        decklist_format,
                        record[0]["set_code"],
                        record[0]["number"]
                    ),
                    len(card_order)
                )
            )
        image_errors = {}
        image_urls_by_source = {image_url for _, _, image_url in image_records}
        target_size = (
            PDFGenerator._get_target_image_size(options)
            if options is not None
            else None
        )
        if progress_callback is not None:
            progress_callback("images", 0, len(image_urls_by_source))
        if image_urls_by_source:
            with ThreadPoolExecutor(
                max_workers=min(4, len(image_urls_by_source))
            ) as executor:
                futures = {
                    executor.submit(
                        self._getImageSource,
                        image_url,
                        target_size=target_size
                    ): image_url
                    for image_url in image_urls_by_source
                }
                completed_images = 0
                for future in as_completed(futures):
                    image_url = futures[future]
                    try:
                        image = future.result()
                        self._border_extension_candidates[image_url] = (
                            proxies.has_square_cropped_corners(image)
                        )
                    except Exception as error:
                        image_errors[image_url] = proxies.exception_message(error)
                    completed_images += 1
                    if progress_callback is not None:
                        progress_callback(
                            "images",
                            completed_images,
                            len(image_urls_by_source)
                        )

        image_urls = []
        for item, count, image_url in image_records:
            if image_url in image_errors:
                missing_card = {
                    "name": item["name"],
                    "set_code": item["set_code"],
                    "number": item["number"],
                    "count": count,
                    "error": "Card image download failed: {}".format(image_errors[image_url])
                }
                if item["set_code"] == "CUSTOM":
                    missing_card.update({
                        "custom_set_code": item.get("custom_set_code", ""),
                        "custom_number": item.get("custom_number", ""),
                        "display_set_code": (
                            item.get("custom_set_code") or "CUSTOM"
                        ),
                        "display_number": (
                            item.get("custom_number")
                            or os.path.basename(item["number"])
                        )
                    })
                missing_cards.append(missing_card)
            else:
                card_key = self._getCardKey(
                    decklist_format,
                    item["set_code"],
                    item["number"]
                )
                self._preview_images_by_card[card_key] = image_url
                selected = self._border_extension_selections.get(card_key)
                if selected is not None:
                    self._border_extension_overrides[image_url] = selected
                image_urls.extend([image_url] * count)

        border_items_by_card = {}
        for item, count, image_url in image_records:
            card_key = self._getCardKey(
                decklist_format,
                item["set_code"],
                item["number"]
            )
            border_items_by_card[card_key] = {
                "name": item["name"],
                "set_code": (
                    item.get("custom_set_code") or "CUSTOM"
                    if item["set_code"] == "CUSTOM"
                    else item["set_code"]
                ),
                "number": (
                    item.get("custom_number")
                    or os.path.basename(item["number"])
                    if item["set_code"] == "CUSTOM"
                    else item["number"]
                ),
                "card_key": card_key,
                "count": count,
                "image_url": (
                    image_url if image_url not in image_errors else None
                )
            }
        for item in missing_cards:
            card_key = self._getCardKey(
                decklist_format,
                item["set_code"],
                item["number"]
            )
            border_items_by_card.setdefault(card_key, {
                "name": item["name"],
                "set_code": (
                    item.get("custom_set_code") or "CUSTOM"
                    if item["set_code"] == "CUSTOM"
                    else item["set_code"]
                ),
                "number": (
                    item.get("custom_number")
                    or os.path.basename(item["number"])
                    if item["set_code"] == "CUSTOM"
                    else item["number"]
                ),
                "card_key": card_key,
                "count": item["count"],
                "image_url": None
            })
        self._border_extension_items_by_decklist[cache_key] = tuple(
            border_items_by_card.values()
        )

        if not missing_cards:
            self._prepared_decklists[cache_key] = (
                tuple(missing_cards),
                tuple(image_records)
            )
        return image_urls, missing_cards

    def get_preview_cards(self, decklist, decklist_format=proxies.LIMITLESS_FORMAT):
        """
        Creates preview-card records from a decklist.

        Parameters
        ----------
        decklist : str
            Card entries to display.
        decklist_format : str
            Format used to parse the decklist.

        Returns
        -------
        list of dict
            Card metadata and associated preview image URLs.

        Raises
        ------
        ValueError
            If the format is unsupported or no valid cards are present.
        """
        if decklist_format not in (proxies.LIMITLESS_FORMAT, proxies.PTCGO_FORMAT):
            raise ValueError("Unsupported decklist format: {}".format(decklist_format))

        preview_cards = []
        for line in decklist.splitlines():
            custom_card = CustomCards.parse_custom_line(line)
            if custom_card is not None:
                name = custom_card["name"]
                set_code = custom_card["set_code"] or "CUSTOM"
                number = custom_card["number"] or os.path.basename(
                    custom_card["image_path"]
                )
                image_key = self._getCardKey(
                    decklist_format,
                    "CUSTOM",
                    custom_card["image_path"]
                )
                count = custom_card["count"]
            else:
                parsed = CustomCards.parse_line(line)
                if parsed is None:
                    continue
                count, name, set_code, number = parsed
                image_key = self._getCardKey(decklist_format, set_code, number)
            image_url = self._preview_images_by_card.get(image_key)
            preview_cards.extend(
                {
                    "name": name,
                    "set_code": set_code,
                    "number": number,
                    "image_url": image_url
                }
                for _ in range(count)
            )

        if not preview_cards:
            raise ValueError("No valid card lines were found in the decklist.")
        return preview_cards

    def get_border_extension_items(
        self,
        decklist,
        decklist_format=proxies.LIMITLESS_FORMAT
    ):
        """
        Returns deduplicated border-extension choices for a decklist.

        Parameters
        ----------
        decklist : str
            Card entries to inspect.
        decklist_format : str
            Format used to parse the decklist.

        Returns
        -------
        list of dict
            Card metadata and detected or selected extension states.
        """
        cached_items = self._border_extension_items_by_decklist.get(
            (decklist_format, decklist.strip())
        )
        if cached_items is not None:
            items = []
            for cached_item in cached_items:
                item = dict(cached_item)
                image_url = item["image_url"]
                detected = self._border_extension_candidates.get(
                    image_url,
                    False
                )
                item["detected"] = detected
                item["enabled"] = self._border_extension_selections.get(
                    item["card_key"],
                    self._border_extension_overrides.get(image_url, detected)
                )
                items.append(item)
            return items

        items_by_card = {}
        for line in decklist.splitlines():
            custom_card = CustomCards.parse_custom_line(line)
            if custom_card is not None:
                name = custom_card["name"]
                set_code = custom_card["set_code"] or "CUSTOM"
                number = custom_card["number"] or os.path.basename(
                    custom_card["image_path"]
                )
                card_key = self._getCardKey(
                    decklist_format,
                    "CUSTOM",
                    custom_card["image_path"]
                )
                count = custom_card["count"]
            else:
                parsed = CustomCards.parse_line(line)
                if parsed is None:
                    continue
                count, name, set_code, number = parsed
                card_key = self._getCardKey(decklist_format, set_code, number)
            item = items_by_card.get(card_key)
            if item is None:
                image_url = self._preview_images_by_card.get(card_key)
                detected = self._border_extension_candidates.get(image_url, False)
                item = {
                    "name": name,
                    "set_code": set_code,
                    "number": number,
                    "card_key": card_key,
                    "count": 0,
                    "image_url": image_url,
                    "detected": detected,
                    "enabled": self._border_extension_selections.get(
                        card_key,
                        self._border_extension_overrides.get(
                            image_url,
                            detected
                        )
                    )
                }
                items_by_card[card_key] = item
            item["count"] += count
        return list(items_by_card.values())

    def set_border_extension_overrides(self, selections):
        """
        Updates card- or image-specific border-extension overrides.

        Parameters
        ----------
        selections : dict
            Selection keys and their enabled states.

        Returns
        -------
        None
        """
        for key, enabled in selections.items():
            if isinstance(key, tuple) and len(key) == 3:
                card_key = key
                selected = bool(enabled)
                self._border_extension_selections[card_key] = selected
                image_url = self._preview_images_by_card.get(card_key)
                if image_url:
                    self._border_extension_overrides[image_url] = selected
            elif key:
                self._border_extension_overrides[key] = bool(enabled)

    def get_border_extension_selections(self):
        """
        Returns the current card-specific border-extension selections.

        Returns
        -------
        dict
            A copy of the active selections.
        """
        return dict(self._border_extension_selections)

    def clear_border_extension_overrides(self):
        """
        Clears all card- and image-specific border-extension selections.

        Returns
        -------
        None
        """
        self._border_extension_overrides.clear()
        self._border_extension_selections.clear()

    def get_border_extension_overrides(self):
        """
        Returns the current image-specific border-extension overrides.

        Returns
        -------
        dict
            A copy of the active overrides.
        """
        return dict(self._border_extension_overrides)

    def __call__(
        self,
        decklist,
        options: PDFOptions,
        output_file=None,
        decklist_format=proxies.LIMITLESS_FORMAT,
        progress_callback=None
    ):
        """
        Resolves a decklist and optionally writes its PDF.

        Parameters
        ----------
        decklist : str
            Card entries to process.
        options : PDFOptions
            Page layout and image settings.
        output_file : str, optional
            Destination PDF path. If omitted, only images are resolved.
        decklist_format : str
            Format used to parse the decklist.
        progress_callback : callable, optional
            Receives image and PDF progress updates.

        Returns
        -------
        tuple
            Image URLs and card entries that could not be resolved.
        """
        image_urls, missing_cards = self.fetch_images(
            decklist,
            decklist_format,
            progress_callback=progress_callback,
            options=options
        )
        if output_file is not None:
            if not image_urls:
                raise ValueError("No cards could be included in the PDF.")
            if progress_callback is not None:
                progress_callback("pdf", 0, 1)
            self._create_pdf(
                image_urls,
                output_file,
                options,
                self._border_extension_overrides,
                self._print_image_cache
            )
            if progress_callback is not None:
                progress_callback("pdf", 1, 1)
        return image_urls, missing_cards

    @staticmethod
    def get_preview_image(
        preview_cards,
        page_index,
        options,
        max_width,
        max_height,
        border_extension_overrides=None,
        print_image_cache=None
    ):
        """
        Renders one preview page from prepared card images.

        Parameters
        ----------
        preview_cards : list of dict
            Cards to render.
        page_index : int
            Zero-based page index.
        options : PDFOptions
            Page layout and rendering settings.
        max_width : int
            Maximum preview width in pixels.
        max_height : int
            Maximum preview height in pixels.
        border_extension_overrides : dict, optional
            Per-image extension selections.
        print_image_cache : dict, optional
            Cache used for prepared print images.

        Returns
        -------
        PIL.Image.Image
            Rendered preview page.
        """
        if max_width <= 0 or max_height <= 0:
            raise ValueError("Preview dimensions must be greater than zero.")
        if not preview_cards:
            raise ValueError("There are no cards to preview.")

        columns, _, cards_per_page, _ = PDFGenerator.get_page_layout(options)
        (
            card_width_points,
            card_height_points,
            horizontal_spacing,
            vertical_spacing,
            left_margin,
            _,
            top_margin,
            _
        ) = PDFGenerator.get_effective_geometry(options)
        scale = min(max_width / options.page_width, max_height / options.page_height)
        page_width = max(1, round(options.page_width * scale))
        page_height = max(1, round(options.page_height * scale))
        page_image = Image.new("RGB", (page_width, page_height), "white")
        preview_draw = ImageDraw.Draw(page_image)
        border_extension_overrides = border_extension_overrides or {}
        card_width = max(1, round(card_width_points * scale))
        card_height = max(1, round(card_height_points * scale))

        is_back_page = options.card_backs and page_index % 2 == 1
        front_page_index = (
            page_index // 2 if options.card_backs else page_index
        )
        start = front_page_index * cards_per_page
        page_cards = preview_cards[start:start + cards_per_page]
        card_back_image = None
        if is_back_page:
            card_back_file = CustomCards.resolve_image_path(
                options.card_back_file
            )
            if not card_back_file:
                raise ValueError("Choose a card-back image or turn off card backs.")
            with Image.open(card_back_file) as image_file:
                card_back_image = image_file.convert("RGB")
            card_back_image.thumbnail((card_width, card_height), Image.LANCZOS)

        for index, card in enumerate(page_cards):
            row, column = divmod(index, columns)
            point_x = left_margin + column * (
                card_width_points + horizontal_spacing
            )
            point_y = options.page_height - top_margin - card_height_points - row * (
                card_height_points + vertical_spacing
            )
            if is_back_page:
                point_x, point_y = PDFGenerator._get_back_card_position(
                    point_x,
                    point_y,
                    card_width_points,
                    card_height_points,
                    options.page_width,
                    options.page_height,
                    options.orientation,
                    options.card_back_flip_edge
                )
            x = round(point_x * scale)
            y = round(
                (options.page_height - point_y - card_height_points) * scale
            )

            if is_back_page:
                image = card_back_image
                page_image.paste(
                    image,
                    (
                        x + (card_width - image.width) // 2,
                        y + (card_height - image.height) // 2
                    )
                )
            else:
                image_url = card.get("image_url")
                if image_url:
                    image = PDFGenerator.get_print_image(
                        image_url,
                        options,
                        border_extension_overrides.get(image_url),
                        max_size=(card_width, card_height),
                        print_image_cache=print_image_cache
                    )
                    image.thumbnail((card_width, card_height), Image.LANCZOS)
                    page_image.paste(
                        image,
                        (
                            x + (card_width - image.width) // 2,
                            y + (card_height - image.height) // 2
                        ),
                        image.getchannel("A") if "A" in image.getbands() else None
                    )
                else:
                    PDFGenerator._draw_card_placeholder(
                        page_image,
                        card,
                        x,
                        y,
                        card_width,
                        card_height
                    )

            if is_back_page and options.card_back_text:
                PDFGenerator._draw_preview_identifier(
                    preview_draw,
                    options.card_back_text,
                    x,
                    y,
                    card_width_points,
                    card_height_points,
                    scale,
                    options.card_back_text_bold,
                    options.card_back_text_italic,
                    options.card_back_text_color,
                    options.card_back_text_font_size,
                    options.card_back_text_justification
                )
            elif not is_back_page and options.print_proxy_text and options.proxy_text:
                PDFGenerator._draw_preview_identifier(
                    preview_draw,
                    options.proxy_text,
                    x,
                    y,
                    card_width_points,
                    card_height_points,
                    scale,
                    options.proxy_text_bold,
                    options.proxy_text_italic,
                    options.proxy_text_color,
                    options.proxy_text_font_size,
                    options.proxy_text_justification
                )

        return page_image

    @staticmethod
    def _draw_card_placeholder(page_image, card, x, y, width, height):
        """
        Draws a text placeholder for a card without an image.

        Parameters
        ----------
        page_image : PIL.Image.Image
            Preview page to update.
        card : dict
            Card metadata shown in the placeholder.
        x, y : int
            Top-left placeholder position in pixels.
        width, height : int
            Placeholder dimensions in pixels.

        Returns
        -------
        None
        """
        placeholder = Image.new("RGB", (width, height), (248, 248, 248))
        draw = ImageDraw.Draw(placeholder)
        draw.rectangle(
            (0, 0, width - 1, height - 1),
            outline=(110, 110, 110),
            width=1
        )
        font = ImageFont.load_default()
        max_characters = max(8, int((width - 16) / max(font.getlength("M"), 1)))
        name_lines = [
            line
            for text in (card["name"], "{} #{}".format(card["set_code"], card["number"]))
            for line in textwrap.wrap(
                text,
                width=max_characters,
                break_long_words=True,
                break_on_hyphens=False
            )
        ]
        text = "\n".join(name_lines)
        text_box = draw.multiline_textbbox((0, 0), text, font=font, spacing=3, align="center")
        text_width = text_box[2] - text_box[0]
        text_height = text_box[3] - text_box[1]
        draw.multiline_text(
            (
                (width - text_width) // 2,
                (height - text_height) // 2
            ),
            text,
            fill=(35, 35, 35),
            font=font,
            spacing=3,
            align="center"
        )
        page_image.paste(placeholder, (x, y))

    @staticmethod
    def get_print_image(
        image_url,
        options,
        extend_corners=None,
        max_size=None,
        print_image_cache=None
    ):
        """
        Prepares a source image for preview or PDF output.

        Parameters
        ----------
        image_url : str
            Image URL or local image path.
        options : PDFOptions
            Image processing and card-size settings.
        extend_corners : bool, optional
            Whether to extend the image corners automatically when omitted.
        max_size : tuple of int, optional
            Maximum returned image dimensions in pixels.
        print_image_cache : dict, optional
            Cache for reusable processed images.

        Returns
        -------
        PIL.Image.Image
            Processed card image.
        """
        cache_key = None
        if print_image_cache is not None:
            cache_key = PDFGenerator._get_print_image_cache_key(
                image_url,
                options,
                extend_corners
            )
            with print_image_cache["lock"]:
                cached = print_image_cache["images"].get(cache_key)
                if cached is not None:
                    print_image_cache["images"].move_to_end(cache_key)
                    cached_image = cached[0].copy()
                else:
                    cached_image = None
            if cached_image is not None:
                if max_size is not None:
                    if len(max_size) != 2 or any(size <= 0 for size in max_size):
                        raise ValueError("Preview image dimensions must be greater than zero.")
                    cached_image.thumbnail(max_size, Image.LANCZOS)
                return cached_image

        image = PDFGenerator._getImageSource(
            image_url,
            target_size=PDFGenerator._get_target_image_size(options)
        ).copy()
        if max_size is not None:
            if len(max_size) != 2 or any(size <= 0 for size in max_size):
                raise ValueError("Preview image dimensions must be greater than zero.")
        if extend_corners is None:
            extend_corners = proxies.has_square_cropped_corners(image)
        if extend_corners:
            points_per_pixel = min(
                options.card_width / image.width,
                options.card_height / image.height
            )
            target_border_width = (
                proxies.CARD_BORDER_WIDTH_MM
                * mm
                / points_per_pixel
            )
            image = proxies.extend_card_corners(image, target_border_width)
        alpha = image.getchannel("A") if "A" in image.getbands() else None
        image = image.convert("RGB")
        image = ImageEnhance.Color(image).enhance(options.saturation)
        image = ImageEnhance.Brightness(image).enhance(options.brightness)
        image = ImageEnhance.Contrast(image).enhance(options.contrast)
        if (options.red, options.green, options.blue) != (1.0, 1.0, 1.0):
            channels = image.split()
            image = Image.merge(
                "RGB",
                tuple(
                    channel.point(
                        lambda value, scale=scale: max(0, min(255, round(value * scale)))
                    )
                    for channel, scale in zip(
                        channels,
                        (options.red, options.green, options.blue)
                    )
                )
            )
        if alpha is not None:
            image.putalpha(alpha)
        if print_image_cache is not None:
            size_bytes = image.width * image.height * len(image.getbands())
            if size_bytes <= PDFGenerator._MAX_PRINT_IMAGE_CACHE_BYTES:
                cached_image = image.copy()
                with print_image_cache["lock"]:
                    previous = print_image_cache["images"].pop(cache_key, None)
                    if previous is not None:
                        print_image_cache["size_bytes"] -= previous[1]
                    print_image_cache["images"][cache_key] = (
                        cached_image,
                        size_bytes
                    )
                    print_image_cache["size_bytes"] += size_bytes
                    while (
                        print_image_cache["size_bytes"]
                        > PDFGenerator._MAX_PRINT_IMAGE_CACHE_BYTES
                    ):
                        _, (_, removed_size) = print_image_cache["images"].popitem(
                            last=False
                        )
                        print_image_cache["size_bytes"] -= removed_size
        if max_size is not None:
            image.thumbnail(max_size, Image.LANCZOS)
        return image

    @staticmethod
    def _get_print_image_cache_key(image_url, options, extend_corners):
        """
        Builds the cache key for a processed print image.

        Parameters
        ----------
        image_url : str
            Image URL or local image path.
        options : PDFOptions
            Settings that affect the processed result.
        extend_corners : bool or None
            Corner-extension override.

        Returns
        -------
        tuple
            Source identity and all processing options.
        """
        source_identity = str(image_url)
        modified_ns = None
        if os.path.isfile(image_url):
            source_identity = os.path.normcase(os.path.abspath(image_url))
            modified_ns = os.stat(source_identity).st_mtime_ns
        return (
            source_identity,
            modified_ns,
            PDFGenerator._get_target_image_size(options),
            options.card_width,
            options.card_height,
            options.saturation,
            options.brightness,
            options.contrast,
            options.red,
            options.green,
            options.blue,
            proxies.CARD_BORDER_WIDTH_MM,
            proxies.CARD_CORNER_RADIUS_RATIO,
            extend_corners
        )

    @staticmethod
    def _get_target_image_size(options):
        """
        Calculates the raster dimensions required by the configured print DPI.

        Parameters
        ----------
        options : PDFOptions
            Card dimensions and target resolution.

        Returns
        -------
        tuple of int
            Target image width and height in pixels.
        """
        values = (options.card_width, options.card_height, options.target_dpi)
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError("Card dimensions and target DPI must be greater than zero.")
        return (
            int(math.ceil(options.card_width * options.target_dpi / inch)),
            int(math.ceil(options.card_height * options.target_dpi / inch))
        )

    @staticmethod
    def get_page_layout(options):
        """
        Calculates the card grid and capacity for a PDF page.

        Parameters
        ----------
        options : PDFOptions
            Page, margin, spacing, and card-size settings.

        Returns
        -------
        tuple of int
            Column count, row count, configured capacity, and maximum capacity.

        Raises
        ------
        ValueError
            If the configured cards cannot fit the selected page.
        """
        if (
            not math.isfinite(options.card_width)
            or not math.isfinite(options.card_height)
            or options.card_width <= 0
            or options.card_height <= 0
        ):
            raise ValueError("Card width and height must be greater than zero.")
        if options.autofit:
            spacing = 0.125 * inch
            columns = int(
                (options.page_width + spacing)
                / (options.card_width + spacing)
            )
            rows = int(
                (options.page_height + spacing)
                / (options.card_height + spacing)
            )
            if columns < 1 or rows < 1:
                raise ValueError(
                    "The selected paper size cannot fit the autofit card layout."
                )
            cards_per_page = columns * rows
            return columns, rows, cards_per_page, cards_per_page

        if options.horizontal_spacing < 0 or options.vertical_spacing < 0:
            raise ValueError("Card spacing cannot be negative.")
        margins = (
            options.left_margin,
            options.right_margin,
            options.top_margin,
            options.bottom_margin
        )
        if any(not math.isfinite(margin) or margin < 0 for margin in margins):
            raise ValueError("Page margins must be finite and cannot be negative.")
        if options.cards_per_page < 1:
            raise ValueError("At least one card must be configured per page.")

        max_columns = int(
            (
                options.page_width - options.left_margin - options.right_margin
                + options.horizontal_spacing
            )
            / (options.card_width + options.horizontal_spacing)
        )
        max_rows = int(
            (
                options.page_height - options.top_margin - options.bottom_margin
                + options.vertical_spacing
            )
            / (options.card_height + options.vertical_spacing)
        )
        max_cards_per_page = max_columns * max_rows
        if max_columns < 1 or max_rows < 1:
            raise ValueError("The selected paper size cannot fit the configured card size and margins.")

        cards_per_page = min(options.cards_per_page, max_cards_per_page)
        columns = min(max_columns, cards_per_page)
        rows = min(max_rows, math.ceil(cards_per_page / columns))
        return columns, rows, cards_per_page, max_cards_per_page

    @staticmethod
    def get_effective_geometry(options):
        """
        Returns card dimensions, spacing, and margins after autofit.

        Parameters
        ----------
        options : PDFOptions
            Page layout settings.

        Returns
        -------
        tuple of float
            Card width and height, spacing, and page margins in points.
        """
        if not options.autofit:
            return (
                options.card_width,
                options.card_height,
                options.horizontal_spacing,
                options.vertical_spacing,
                options.left_margin,
                options.right_margin,
                options.top_margin,
                options.bottom_margin
            )

        columns, rows, _, _ = PDFGenerator.get_page_layout(options)
        minimum_spacing = 0.125 * inch
        remaining_width = (
            options.page_width
            - columns * options.card_width
            - (columns - 1) * minimum_spacing
        )
        remaining_height = (
            options.page_height
            - rows * options.card_height
            - (rows - 1) * minimum_spacing
        )
        if remaining_width < 0 or remaining_height < 0:
            raise ValueError(
                "The selected paper size cannot fit the autofit card layout."
            )

        horizontal_margin = remaining_width / 2
        vertical_margin = remaining_height / 2
        return (
            options.card_width,
            options.card_height,
            minimum_spacing,
            minimum_spacing,
            horizontal_margin,
            horizontal_margin,
            vertical_margin,
            vertical_margin
        )

    @staticmethod
    def get_page_count(image_count, options):
        """
        Calculates the number of PDF pages required for the card images.

        Parameters
        ----------
        image_count : int
            Number of card images.
        options : PDFOptions
            Page layout and card-back settings.

        Returns
        -------
        int
            Number of front and, if enabled, back pages.
        """
        cards_per_page = PDFGenerator.get_page_layout(options)[2]
        front_page_count = math.ceil(image_count / cards_per_page)
        return front_page_count * (2 if options.card_backs else 1)

    @staticmethod
    def _create_pdf(
        image_urls,
        output_file,
        options,
        border_extension_overrides=None,
        print_image_cache=None
    ):
        """
        Writes card images and optional backs to a PDF file.

        Parameters
        ----------
        image_urls : list of str
            Card image sources in print order.
        output_file : str
            Destination PDF path.
        options : PDFOptions
            Page layout, image, and identifier settings.
        border_extension_overrides : dict, optional
            Image-specific corner-extension selections.
        print_image_cache : dict, optional
            Cache for processed print images.

        Returns
        -------
        None
        """
        page_width = options.page_width
        page_height = options.page_height
        columns, _, cards_per_page, _ = PDFGenerator.get_page_layout(options)
        (
            card_width,
            card_height,
            horizontal_spacing,
            vertical_spacing,
            left_margin,
            _,
            top_margin,
            _
        ) = PDFGenerator.get_effective_geometry(options)

        card_back_reader = None
        if options.card_backs:
            card_back_file = CustomCards.resolve_image_path(
                options.card_back_file
            )
            if not card_back_file:
                raise ValueError("Choose a card-back image or turn off card backs.")
            if options.card_back_flip_edge not in ("long", "short"):
                raise ValueError("Card backs must flip on the long or short edge.")
            with Image.open(card_back_file) as card_back_image:
                card_back_reader = ImageReader(card_back_image.convert("RGB"))

        pdf = canvas.Canvas(
            output_file,
            pagesize=(page_width, page_height),
            pageCompression=0
        )
        border_extension_overrides = border_extension_overrides or {}

        def draw_image(*args, **kwargs):
            with PDFGenerator._REPORTLAB_ENCODING_LOCK:
                use_a85 = rl_config.useA85
                rl_config.useA85 = 0
                try:
                    pdf.drawImage(*args, **kwargs)
                finally:
                    rl_config.useA85 = use_a85

        for page_start in range(0, len(image_urls), cards_per_page):
            page_urls = image_urls[page_start:page_start + cards_per_page]
            page_positions = []
            image_readers = {}
            for offset, image_url in enumerate(page_urls):
                row = offset // columns
                column = offset % columns
                x = left_margin + column * (card_width + horizontal_spacing)
                y = page_height - top_margin - card_height - row * (
                    card_height + vertical_spacing
                )
                page_positions.append((x, y))
                image_reader = image_readers.get(image_url)
                if image_reader is None:
                    image_reader = ImageReader(PDFGenerator.get_print_image(
                        image_url,
                        options,
                        border_extension_overrides.get(image_url),
                        print_image_cache=print_image_cache
                    ))
                    image_readers[image_url] = image_reader
                draw_image(
                    image_reader,
                    x,
                    y,
                    width=card_width,
                    height=card_height,
                    preserveAspectRatio=True,
                    mask="auto"
                )
                if options.print_proxy_text and options.proxy_text:
                    PDFGenerator._draw_identifier(
                        pdf,
                        options.proxy_text,
                        x,
                        y,
                        card_width,
                        card_height,
                        options.proxy_text_bold,
                        options.proxy_text_italic,
                        options.proxy_text_color,
                        options.proxy_text_font_size,
                        options.proxy_text_justification
                    )

            has_more_pages = page_start + cards_per_page < len(image_urls)
            if card_back_reader is not None:
                pdf.showPage()
                for x, y in page_positions:
                    x, y = PDFGenerator._get_back_card_position(
                        x,
                        y,
                        card_width,
                        card_height,
                        page_width,
                        page_height,
                        options.orientation,
                        options.card_back_flip_edge
                    )
                    draw_image(
                        card_back_reader,
                        x,
                        y,
                        width=card_width,
                        height=card_height,
                        preserveAspectRatio=True,
                        mask="auto"
                    )
                    if options.card_back_text:
                        PDFGenerator._draw_identifier(
                            pdf,
                            options.card_back_text,
                            x,
                            y,
                            card_width,
                            card_height,
                            options.card_back_text_bold,
                            options.card_back_text_italic,
                            options.card_back_text_color,
                            options.card_back_text_font_size,
                            options.card_back_text_justification
                        )
            if has_more_pages:
                pdf.showPage()

        pdf.save()

    @staticmethod
    def _get_back_card_position(
        x,
        y,
        card_width,
        card_height,
        page_width,
        page_height,
        orientation,
        flip_edge
    ):
        """
        Mirrors a card position for the configured duplex flip edge.

        Parameters
        ----------
        x, y : float
            Front-side card position in points.
        card_width, card_height : float
            Card dimensions in points.
        page_width, page_height : float
            Page dimensions in points.
        orientation : str
            Page orientation.
        flip_edge : str
            Duplex flip edge.

        Returns
        -------
        tuple of float
            Mirrored x and y coordinates.
        """
        if orientation not in ("portrait", "landscape"):
            raise ValueError("PDF orientation must be portrait or landscape.")
        if flip_edge not in ("long", "short"):
            raise ValueError("Card backs must flip on the long or short edge.")

        mirror_x = (orientation == "portrait") == (flip_edge == "long")
        if mirror_x:
            x = page_width - x - card_width
        else:
            y = page_height - y - card_height
        return x, y

    @staticmethod
    def _draw_identifier(
        pdf,
        text,
        x,
        y,
        card_width,
        card_height,
        bold,
        italic,
        color,
        requested_font_size,
        justification
    ):
        """
        Draws a configured text identifier onto a PDF card.

        Parameters
        ----------
        pdf : reportlab.pdfgen.canvas.Canvas
            PDF canvas to draw on.
        text : str
            Identifier text.
        x, y : float
            Card origin in points.
        card_width, card_height : float
            Card dimensions in points.
        bold, italic : bool
            Font style settings.
        color : str
            Hexadecimal text color.
        requested_font_size : float
            Maximum identifier font size in points.
        justification : str
            Text alignment within the identifier area.

        Returns
        -------
        None
        """
        font_name, font_size, text_offset, baseline_inset, _ = (
            PDFGenerator._get_identifier_layout(
                text,
                card_width,
                card_height,
                bold,
                italic,
                requested_font_size,
                justification
            )
        )
        pdf.setFillColor(colors.HexColor(color))
        pdf.setFont(font_name, font_size)
        pdf.drawString(
            x + card_width / 2 + text_offset,
            y + baseline_inset,
            text
        )

    @staticmethod
    def _draw_preview_identifier(
        draw,
        text,
        x,
        y,
        card_width_points,
        card_height_points,
        scale,
        bold,
        italic,
        color,
        requested_font_size,
        justification
    ):
        """
        Draws the configured text identifier onto a preview image.

        Parameters
        ----------
        draw : PIL.ImageDraw.ImageDraw
            Preview drawing context.
        text : str
            Identifier text.
        x, y : int
            Card origin in preview pixels.
        card_width_points, card_height_points : float
            Card dimensions in points.
        scale : float
            Preview scaling factor.
        bold, italic : bool
            Font style settings.
        color : str
            Hexadecimal text color.
        requested_font_size : float
            Maximum identifier font size in points.
        justification : str
            Text alignment within the identifier area.

        Returns
        -------
        None
        """
        font_name, font_size, _, baseline_inset, right_inset = (
            PDFGenerator._get_identifier_layout(
                text,
                card_width_points,
                card_height_points,
                bold,
                italic,
                requested_font_size,
                justification
            )
        )
        max_width = max(
            1,
            round((card_width_points / 2 - right_inset) * scale)
        )
        pixel_font_size = max(1, round(font_size * scale))
        font_suffix = {
            "Helvetica": "",
            "Helvetica-Bold": "Bd",
            "Helvetica-Oblique": "It",
            "Helvetica-BoldOblique": "BI"
        }[font_name]
        font_path = os.path.join(
            os.path.dirname(reportlab.__file__),
            "fonts",
            "Vera{}.ttf".format(font_suffix)
        )
        font = ImageFont.truetype(font_path, pixel_font_size)
        bbox = draw.textbbox((0, 0), text, font=font)
        while pixel_font_size > 1 and bbox[2] - bbox[0] > max_width:
            pixel_font_size -= 1
            font = ImageFont.truetype(font_path, pixel_font_size)
            bbox = draw.textbbox((0, 0), text, font=font)

        text_width = bbox[2] - bbox[0]
        if justification == "left":
            text_offset = 0
        elif justification == "center":
            text_offset = (max_width - text_width) / 2
        else:
            text_offset = max_width - text_width
        baseline = y + round(card_height_points * scale) - round(
            baseline_inset * scale
        )
        left = (
            x
            + round(card_width_points * scale / 2)
            + round(text_offset)
        )
        draw.text(
            (left - bbox[0], baseline - bbox[3]),
            text,
            fill=ImageColor.getrgb(color),
            font=font
        )

    @staticmethod
    def _get_identifier_layout(
        text,
        card_width,
        card_height,
        bold=False,
        italic=False,
        requested_font_size=8,
        justification="left"
    ):
        """
        Calculates identifier font and placement values.

        Parameters
        ----------
        text : str
            Identifier text to size.
        card_width, card_height : float
            Card dimensions in points.
        bold, italic : bool
            Font style settings.
        requested_font_size : float
            Maximum font size in points.
        justification : str
            Text alignment within the identifier area.

        Returns
        -------
        tuple
            Font name and size, text offset, baseline inset, and right inset.

        Raises
        ------
        ValueError
            If the style, dimensions, or text cannot be rendered.
        """
        if justification not in ("left", "center", "right"):
            raise ValueError("Identifier justification must be left, center, or right.")
        if not math.isfinite(requested_font_size) or requested_font_size <= 0:
            raise ValueError("Identifier font size must be greater than zero.")
        font_name = "Helvetica"
        if bold and italic:
            font_name = "Helvetica-BoldOblique"
        elif bold:
            font_name = "Helvetica-Bold"
        elif italic:
            font_name = "Helvetica-Oblique"

        right_inset = max(2, card_width * 0.02)
        available_width = card_width / 2 - right_inset
        if available_width <= 0:
            raise ValueError("Card is too narrow for an identifier.")
        text_width_at_unit_size = stringWidth(text, font_name, 1)
        if text_width_at_unit_size <= 0:
            raise ValueError("Identifier text must have a printable width.")
        font_size = min(
            requested_font_size,
            available_width / text_width_at_unit_size
        )
        text_width = stringWidth(text, font_name, font_size)
        if justification == "left":
            text_offset = 0
        elif justification == "center":
            text_offset = (available_width - text_width) / 2
        else:
            text_offset = available_width - text_width
        baseline_inset = max(2, card_height * 0.01)
        return (
            font_name,
            font_size,
            text_offset,
            baseline_inset,
            right_inset
        )
