"""
CardSearch.py
Created on 2026-12-20 by Kale Stahl
Last Updated on 2026-12-21 by Kale Stahl
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image, ImageDraw
import ProxyResolver as proxies

CARD_SEARCH_PAGE_SIZE = 250
CARD_SEARCH_IMAGE_WORKERS = 8


def get_sets():
    """
    Loads and groups the available card sets from the local data file.

    Returns
    -------
    list of dict
        Available set records grouped by card-set identifiers.
    """
    set_data_path = os.path.join(os.path.dirname(__file__), "en_sets.json")
    with open(set_data_path, "r", encoding="utf-8") as set_data_file:
        set_records = json.load(set_data_file)

    sets_by_code = {}
    for record in set_records:
        limitless_id = record.get("limitlessId")
        api_set_id = record.get("id")
        if not api_set_id:
            continue

        entry_key = limitless_id or ("api_set", api_set_id)
        entry = sets_by_code.setdefault(entry_key, {
            "limitless_id": limitless_id,
            "name": record.get("name") or limitless_id or record.get("ptcgoCode") or api_set_id,
            "api_set_ids": [],
            "ptcgo_code_by_api_id": {}
        })
        if api_set_id not in entry["api_set_ids"]:
            entry["api_set_ids"].append(api_set_id)
        ptcgo_code = record.get("ptcgoCode")
        if ptcgo_code:
            entry["ptcgo_code_by_api_id"][api_set_id] = ptcgo_code

    return sorted(
        sets_by_code.values(),
        key=lambda entry: (entry["name"], entry["limitless_id"] or "")
    )


def search_cards(name_fragment, set_records, progress_callback=None):
    """
    Searches the card API and prepares matching cards for display.

    Parameters
    ----------
    name_fragment : str
        Card-name fragment to search for.
    set_records : list of dict
        Available card-set records.
    progress_callback : callable, optional
        Receives a stage, completed count, and total count.

    Returns
    -------
    list of dict
        Matching cards and their prepared preview images.

    Raises
    ------
    ValueError
        If the name fragment is empty.
    """
    name_fragment = name_fragment.strip()
    if not name_fragment:
        raise ValueError("Enter part of a card name to search.")

    query = " ".join(
        "name:*{}*".format(_escape_query_token(token))
        for token in name_fragment.split()
    )
    api_cards = []
    page = 1
    while True:
        page_cards = proxies.fetch_limitless_cards(
            query,
            page,
            CARD_SEARCH_PAGE_SIZE
        )
        api_cards.extend(page_cards)
        if progress_callback is not None:
            progress_callback("query", len(api_cards), 0)
        if len(page_cards) < CARD_SEARCH_PAGE_SIZE:
            break
        page += 1

    set_records_by_api_id = {
        api_set_id: set_record
        for set_record in set_records
        for api_set_id in set_record["api_set_ids"]
    }
    cards = [
        card
        for card in api_cards
        if name_fragment.casefold() in str(card.get("name", "")).casefold()
    ]

    def prepare_result(card):
        image_urls = card.get("images") or {}
        image_url = (
            image_urls.get("small")
            or proxies.get_highest_resolution_image_url(image_urls)
        )
        thumbnail = None
        preview_image = None
        image_error = None
        if image_url:
            try:
                preview_image = proxies.get_image(
                    image_url,
                    target_size=(240, 336)
                ).copy()
                thumbnail_image = preview_image.copy()
                thumbnail_image.thumbnail((80, 112), Image.LANCZOS)
                thumbnail = Image.new("RGB", (80, 112), "white")
                thumbnail.paste(
                    thumbnail_image.convert("RGB"),
                    (
                        (80 - thumbnail_image.width) // 2,
                        (112 - thumbnail_image.height) // 2
                    ),
                    thumbnail_image.getchannel("A")
                    if "A" in thumbnail_image.getbands()
                    else None
                )
            except (
                OSError,
                ValueError,
                RuntimeError,
                proxies.requests.RequestException
            ) as error:
                image_error = proxies.exception_message(error)
        else:
            image_error = "No card image is available."

        if thumbnail is None:
            thumbnail = Image.new("RGB", (80, 112), (245, 245, 245))
            ImageDraw.Draw(thumbnail).rectangle(
                (0, 0, 79, 111),
                outline=(180, 180, 180)
            )

        api_set_id = (card.get("set") or {}).get("id")
        return {
            "card": card,
            "set_record": set_records_by_api_id.get(api_set_id),
            "thumbnail": thumbnail,
            "preview_image": preview_image,
            "image_error": image_error
        }

    results = []
    total = len(cards)
    completed = 0
    if progress_callback is not None:
        progress_callback("images", completed, total)
    with ThreadPoolExecutor(max_workers=CARD_SEARCH_IMAGE_WORKERS) as executor:
        futures = {
            executor.submit(prepare_result, card): index
            for index, card in enumerate(cards)
        }
        prepared_results = [None] * total
        for future in as_completed(futures):
            prepared_results[futures[future]] = future.result()
            completed += 1
            if progress_callback is not None:
                progress_callback("images", completed, total)
        results.extend(prepared_results)

    return results


def _escape_query_token(token):
    """
    Escapes special characters in a card-search query token.

    Parameters
    ----------
    token : str
        Query token to escape.

    Returns
    -------
    str
        Escaped query token.
    """
    special_characters = set(r'+-&|!(){}[]^"~*?:\/')
    return "".join(
        "\\" + character if character in special_characters else character
        for character in token
    )
