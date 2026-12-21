"""GUI-local card lookup, image retrieval, and card-image preparation."""

import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from io import BytesIO
from urllib.parse import quote

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter
from pokemontcgsdk import Card, RestClient
import requests
from reportlab.lib.units import inch, mm


LIMITLESS_FORMAT = "Limitless"
PTCGO_FORMAT = "PTCGO/PTCGLive"

CARD_QUERY_PAGE_SIZE = 100
API_SET_LOOKUP_WORKERS = 4
API_MAX_ATTEMPTS = 3
API_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
IMAGE_MAX_ATTEMPTS = 3
IMAGE_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
MAX_API_QUERY_URL_LENGTH = 6000
API_CARDS_URL = "https://api.pokemontcg.io/v2/cards"

CARD_W = 63 * mm
CARD_H = 88 * mm
TARGET_DPI = 600
CARD_WIDTH_IN = CARD_W / inch
CARD_HEIGHT_IN = CARD_H / inch
TARGET_W = int(CARD_WIDTH_IN * TARGET_DPI)
TARGET_H = int(CARD_HEIGHT_IN * TARGET_DPI)
SATURATION = 1.0
BRIGHTNESS = 1.0
CONTRAST = 1.0
CARD_BORDER_WIDTH_MM = 2.4
CARD_CORNER_RADIUS_RATIO = 26 / 734
_BORDER_DETECTION_MAX_SIZE = (200, 280)

api_session = requests.Session()
image_session = requests.Session()
logger = logging.getLogger(__name__)

api_set_cards_cache = {}
api_set_cards_cache_lock = threading.Lock()
image_cache = {}
image_cache_lock = threading.Lock()

_cache_root = (
    os.getenv("LOCALAPPDATA")
    or os.path.join(os.path.expanduser("~"), ".cache")
)
CARD_LOOKUP_CACHE_PATH = os.path.join(
    _cache_root,
    "Pokemon-Proxying",
    "card_lookup_cache.sqlite3"
)
card_lookup_persistence_lock = threading.Lock()


def configure_api_key(api_key=None):
    """
    Configures the card API client with an explicit or environment key.

    Parameters
    ----------
    api_key : str, optional
        API key to configure. When omitted, environment variables are checked.

    Returns
    -------
    bool
        Whether an API key is configured.
    """
    if api_key is None:
        api_key = os.getenv("API_KEY") or os.getenv("POKEMONTCG_IO_API_KEY")
    api_key = api_key.strip() if isinstance(api_key, str) else api_key
    RestClient.configure(api_key or None)
    return bool(api_key)


def has_api_key():
    """
    Checks whether an API key is available to the card API client.

    Returns
    -------
    bool
        Whether an API key is configured.
    """
    return bool(
        getattr(RestClient, "api_key", None)
        or os.getenv("API_KEY")
        or os.getenv("POKEMONTCG_IO_API_KEY")
    )


def parse_line(line):
    """
    Parses a standard or API-ID card decklist line.

    Parameters
    ----------
    line : str
        Decklist line to parse.

    Returns
    -------
    tuple or None
        Copy count, name, set code, and card number, or ``None`` if invalid.
    """
    line = line.strip()
    if not line:
        return None

    match = re.fullmatch(r"(\d+)\s+(.+?)\s+API:([A-Za-z0-9_-]+)", line)
    if match:
        return int(match.group(1)), match.group(2).strip(), "API", match.group(3)

    match = re.fullmatch(
        r"(\d+)\s+(.+?)\s+([A-Za-z0-9-]+)\s+([A-Za-z0-9]+)",
        line
    )
    if not match:
        return None
    return (
        int(match.group(1)),
        match.group(2).strip(),
        match.group(3).strip(),
        match.group(4).strip()
    )


def get_highest_resolution_image_url(images):
    """
    Selects the best available card image URL.

    Parameters
    ----------
    images : dict or object or None
        Image URL data returned by the card API.

    Returns
    -------
    str or None
        Large image URL, falling back to the small image URL.
    """
    if isinstance(images, dict):
        return images.get("large") or images.get("small")
    if images is None:
        return None
    return getattr(images, "large", None) or getattr(images, "small", None)


def exception_message(error):
    """
    Extracts a readable message from an API or network exception.

    Parameters
    ----------
    error : Exception
        Error to describe.

    Returns
    -------
    str
        Human-readable error message.
    """
    description = getattr(error, "description", None)
    if isinstance(description, bytes):
        decoded = description.decode("utf-8", errors="replace")
        try:
            payload = json.loads(decoded)
            if isinstance(payload, dict):
                decoded = payload.get("error") or payload.get("message") or decoded
        except json.JSONDecodeError:
            pass
        if decoded:
            return decoded

    if isinstance(description, str) and description:
        return description
    try:
        message = str(error)
    except TypeError:
        message = ""
    if message:
        return message
    return "{}: {}".format(type(error).__name__, repr(error.args))


def _api_headers():
    """
    Builds HTTP headers for card API requests.

    Returns
    -------
    dict
        Request headers, including the configured API key when available.
    """
    api_key = (
        getattr(RestClient, "api_key", None)
        or os.getenv("API_KEY")
        or os.getenv("POKEMONTCG_IO_API_KEY")
    )
    headers = {"User-Agent": "Mozilla/5.0"}
    if api_key:
        headers["X-Api-Key"] = api_key
    return headers


def _error_detail(response):
    """
    Extracts a concise description from an unsuccessful HTTP response.

    Parameters
    ----------
    response : requests.Response
        HTTP response to describe.

    Returns
    -------
    str
        Response error detail suitable for a user-facing message.
    """
    headers = getattr(response, "headers", {}) or {}
    content_type = str(headers.get("Content-Type", "")).casefold()
    detail = str(getattr(response, "text", "") or "").strip()
    if "html" in content_type or detail.casefold().startswith("<html"):
        return "upstream service returned an HTML error page"
    if len(detail) > 300:
        return detail[:300] + "..."
    return detail or "upstream service returned an empty error response"


def _request_with_retries(session, url, params=None, image=False):
    """
    Sends an HTTP request with bounded retries for transient failures.

    Parameters
    ----------
    session : requests.Session
        Session used to send the request.
    url : str
        Request URL.
    params : dict, optional
        Query parameters.
    image : bool
        Whether this is an image request.

    Returns
    -------
    requests.Response
        Successful response.

    Raises
    ------
    RuntimeError
        If all attempts fail or the service returns an unsuccessful response.
    """
    max_attempts = IMAGE_MAX_ATTEMPTS if image else API_MAX_ATTEMPTS
    retryable_codes = (
        IMAGE_RETRYABLE_STATUS_CODES
        if image
        else API_RETRYABLE_STATUS_CODES
    )
    last_error = None
    for attempt in range(1, max_attempts + 1):
        status_code = None
        detail = None
        try:
            response = session.get(
                url,
                params=params,
                headers=_api_headers(),
                timeout=20
            )
            response_status = getattr(response, "status_code", 200)
            if getattr(response, "ok", response_status < 400):
                return response
            status_code = response_status
            detail = _error_detail(response)
            last_error = RuntimeError(
                "HTTP {}: {}".format(status_code, detail)
            )
            if status_code not in retryable_codes:
                break
        except requests.RequestException as error:
            last_error = error
        if attempt < max_attempts:
            time.sleep(0.5 * attempt)

    prefix = "Card image request" if image else "Pokémon TCG API"
    if last_error is None:
        last_error = RuntimeError("request failed")
    if status_code is not None:
        message = "{} returned HTTP {} after {} attempts: {}".format(
            prefix,
            status_code,
            attempt,
            detail
        )
        raise RuntimeError(message) from last_error
    detail = exception_message(last_error)
    raise RuntimeError(
        "{} failed after {} attempts: {}".format(
            prefix,
            attempt,
            detail.removeprefix("HTTP ")
        )
    ) from last_error


def fetch_limitless_cards(query, page, page_size=CARD_QUERY_PAGE_SIZE):
    """
    Fetches one page of cards from the Pokémon TCG API.

    Parameters
    ----------
    query : str
        API card query.
    page : int
        One-based page number.
    page_size : int
        Number of cards requested per page.

    Returns
    -------
    list of dict
        Cards returned for the requested page.

    Raises
    ------
    ValueError
        If the API response does not contain a card list.
    RuntimeError
        If the API request fails.
    """
    response = _request_with_retries(
        api_session,
        API_CARDS_URL,
        {
            "q": query,
            "page": page,
            "pageSize": page_size
        }
    )
    payload = response.json()
    cards = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(cards, list):
        raise ValueError("Pokémon TCG API response did not contain a card list.")
    return cards


def fetch_card_by_id(card_id):
    """
    Fetches one card by its API identifier.

    Parameters
    ----------
    card_id : str
        Pokémon TCG API card identifier.

    Returns
    -------
    dict
        Card data returned by the API.

    Raises
    ------
    ValueError
        If the API response does not contain a card.
    RuntimeError
        If the API request fails.
    """
    response = _request_with_retries(
        api_session,
        "{}/{}".format(API_CARDS_URL, quote(str(card_id), safe="-")),
        params=None
    )
    payload = response.json()
    card = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(card, dict):
        raise ValueError("Pokémon TCG API response did not contain a card.")
    return card


def _open_card_lookup_cache():
    """
    Opens the local SQLite card-lookup cache.

    Returns
    -------
    sqlite3.Connection
        Connection to the initialized card cache.
    """
    directory = os.path.dirname(CARD_LOOKUP_CACHE_PATH) or "."
    os.makedirs(directory, exist_ok=True)
    connection = sqlite3.connect(CARD_LOOKUP_CACHE_PATH, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS card_lookup_cache (
            api_set_id TEXT NOT NULL,
            collector_number TEXT NOT NULL,
            card_json TEXT NOT NULL,
            PRIMARY KEY (api_set_id, collector_number)
        )
        """
    )
    connection.commit()
    return connection


def _load_persisted_cards(pairs):
    """
    Loads cached card records for the requested set-number pairs.

    Parameters
    ----------
    pairs : iterable of tuple
        API set IDs and collector numbers to retrieve.

    Returns
    -------
    list of dict
        Cached card records that were found.
    """
    pairs = sorted({
        (str(set_id), str(number).upper())
        for set_id, number in pairs
    })
    if not pairs:
        return []
    cards = []
    try:
        with card_lookup_persistence_lock:
            connection = _open_card_lookup_cache()
            try:
                for set_id, number in pairs:
                    row = connection.execute(
                        """
                        SELECT card_json FROM card_lookup_cache
                        WHERE api_set_id = ? AND collector_number = ?
                        """,
                        (set_id, number)
                    ).fetchone()
                    if row is not None:
                        cards.append(json.loads(row[0]))
            finally:
                connection.close()
    except (OSError, sqlite3.Error, json.JSONDecodeError) as error:
        logger.warning(
            "Could not read the local card lookup cache: %s",
            exception_message(error)
        )
    return cards


def _store_persisted_cards(cards):
    """
    Stores cacheable card records in the local SQLite database.

    Parameters
    ----------
    cards : iterable of dict
        Card API records to cache.

    Returns
    -------
    None
    """
    records = {}
    for card in cards:
        if not isinstance(card, dict):
            continue
        set_id = (card.get("set") or {}).get("id")
        number = str(card.get("number", "")).upper()
        if not set_id or not number or not get_highest_resolution_image_url(
            card.get("images")
        ):
            continue
        records[(str(set_id), number)] = json.dumps(card)
    if not records:
        return
    try:
        with card_lookup_persistence_lock:
            connection = _open_card_lookup_cache()
            try:
                connection.executemany(
                    """
                    INSERT OR REPLACE INTO card_lookup_cache
                        (api_set_id, collector_number, card_json)
                    VALUES (?, ?, ?)
                    """,
                    [
                        (set_id, number, card_json)
                        for (set_id, number), card_json in records.items()
                    ]
                )
                connection.commit()
            finally:
                connection.close()
    except (OSError, sqlite3.Error) as error:
        logger.warning(
            "Could not update the local card lookup cache: %s",
            exception_message(error)
        )


def _number_candidates(collector_numbers, candidates):
    """
    Normalizes alternate collector numbers by requested number.

    Parameters
    ----------
    collector_numbers : iterable
        Requested collector numbers.
    candidates : dict or None
        Optional alternate-number mapping.

    Returns
    -------
    dict
        Requested numbers mapped to unique candidate tuples.
    """
    result = {}
    for number in collector_numbers:
        key = str(number)
        values = (candidates or {}).get(key, (key,))
        if isinstance(values, str):
            values = (values,)
        result[key] = tuple(dict.fromkeys(str(value) for value in values))
    return result


def _query_for_set_numbers(api_set_ids, collector_numbers):
    """
    Builds an API query for the requested set and collector numbers.

    Parameters
    ----------
    api_set_ids : iterable of str
        API set identifiers.
    collector_numbers : iterable of str
        Collector numbers to match.

    Returns
    -------
    str
        API query, or an empty string when either input is empty.
    """
    api_set_ids = sorted(set(str(value) for value in api_set_ids))
    numbers = sorted(set(str(value) for value in collector_numbers))
    if not api_set_ids or not numbers:
        return ""
    set_terms = ["set.id:{}".format(value) for value in api_set_ids]
    number_terms = ["number:{}".format(value) for value in numbers]
    set_query = (
        set_terms[0]
        if len(set_terms) == 1
        else "({})".format(" OR ".join(set_terms))
    )
    number_query = (
        number_terms[0]
        if len(number_terms) == 1
        else "({})".format(" OR ".join(number_terms))
    )
    return "{} {}".format(set_query, number_query)


def fetch_cards_by_set_ids(
    api_set_ids,
    collector_numbers,
    number_candidates=None,
    include_errors=False
):
    """
    Resolves cards by API set IDs and collector-number candidates.

    Parameters
    ----------
    api_set_ids : iterable of str
        API set identifiers to search.
    collector_numbers : iterable of str
        Requested collector numbers.
    number_candidates : dict, optional
        Alternate API numbers for each requested number.
    include_errors : bool
        Whether to return per-number lookup errors alongside the cards.

    Returns
    -------
    list of dict or tuple
        Matching cards, optionally paired with a mapping of lookup errors.
    """
    api_set_ids = sorted(set(str(value) for value in api_set_ids))
    candidate_map = _number_candidates(collector_numbers, number_candidates)
    all_numbers = sorted({
        candidate
        for values in candidate_map.values()
        for candidate in values
    })
    cache_key = (
        tuple(api_set_ids),
        tuple(sorted(
            (number, tuple(candidates))
            for number, candidates in candidate_map.items()
        ))
    )
    with api_set_cards_cache_lock:
        cached = api_set_cards_cache.get(cache_key)
    if cached is not None:
        cards, errors = cached
        return (list(cards), dict(errors)) if include_errors else list(cards)

    errors = {}
    pairs = [
        (set_id, number)
        for set_id in api_set_ids
        for number in all_numbers
    ]
    cards = _load_persisted_cards(pairs)
    if not cards:
        query = _query_for_set_numbers(api_set_ids, all_numbers)
        if query:
            last_error = None
            for attempt in range(2):
                try:
                    cards = fetch_limitless_cards(
                        query,
                        1,
                        CARD_QUERY_PAGE_SIZE
                    )
                    last_error = None
                    break
                except Exception as error:
                    last_error = error
                    if attempt == 0:
                        time.sleep(0.5)
            if last_error is not None:
                errors.update({
                    number: exception_message(last_error)
                    for number in candidate_map
                })

        valid_cards = []
        seen_ids = set()
        for card in cards:
            card_set_id = str((card.get("set") or {}).get("id", ""))
            card_number = str(card.get("number", "")).upper()
            if (
                card_set_id in api_set_ids
                and card_number in {
                    number.upper()
                    for number in all_numbers
                }
            ):
                card_id = card.get("id") or (
                    card_set_id,
                    card_number,
                    card.get("name")
                )
                if card_id not in seen_ids:
                    seen_ids.add(card_id)
                    valid_cards.append(card)
        cards = valid_cards

        found_numbers = {
            str(card.get("number", "")).upper()
            for card in cards
        }
        for number, candidates in candidate_map.items():
            if any(candidate.upper() in found_numbers for candidate in candidates):
                errors.pop(number, None)
                continue
            fallback_error = None
            for set_id in api_set_ids:
                for candidate in candidates:
                    try:
                        card = fetch_card_by_id("{}-{}".format(set_id, candidate))
                    except Exception as error:
                        fallback_error = exception_message(error)
                        continue
                    if (
                        str((card.get("set") or {}).get("id", "")) == set_id
                        and str(card.get("number", "")).upper() == candidate.upper()
                    ):
                        cards.append(card)
                        fallback_error = None
                        errors.pop(number, None)
                        break
                if any(
                    str((card.get("set") or {}).get("id", "")) == set_id
                    and str(card.get("number", "")).upper()
                    in {candidate.upper() for candidate in candidates}
                    for card in cards
                ):
                    break
            if fallback_error:
                errors[number] = fallback_error
            elif not any(
                str((card.get("set") or {}).get("id", "")) in api_set_ids
                and str(card.get("number", "")).upper()
                in {candidate.upper() for candidate in candidates}
                for card in cards
            ):
                errors[number] = "No card matched the requested set and collector number."

    _store_persisted_cards(cards)
    with api_set_cards_cache_lock:
        api_set_cards_cache[cache_key] = (list(cards), dict(errors))
    return (cards, errors) if include_errors else cards


def build_possible_numbers(number, set_code):
    """
    Builds API collector-number candidates for a decklist number.

    Parameters
    ----------
    number : str
        Decklist collector number.
    set_code : str
        Decklist set code used to identify promo prefixes.

    Returns
    -------
    tuple of str
        Unique candidate collector numbers in lookup order.
    """
    number = str(number).upper().strip()
    candidates = [number]
    try:
        integer = int(number)
    except ValueError:
        return tuple(candidates)
    prefixes = {
        "BWP": ("BW",),
        "XYP": ("XY",),
        "SMP": ("SM",),
        "WP": ("WP",),
        "DPP": ("DP",)
    }
    for prefix in prefixes.get(str(set_code).upper(), ()):
        candidates.extend((f"{prefix}{integer}", f"{prefix}{integer:02d}"))
    return tuple(dict.fromkeys(candidates))


def _card_item_key(set_code, number):
    """
    Creates a normalized key for a card decklist entry.

    Parameters
    ----------
    set_code : str
        Card set code.
    number : str
        Card number or API ID.

    Returns
    -------
    tuple of str
        Uppercase set code and card number.
    """
    return str(set_code).upper(), str(number).upper()


def _api_set_ids(set_code, set_records, decklist_format):
    """
    Finds API set IDs corresponding to a decklist set code.

    Parameters
    ----------
    set_code : str
        Decklist set code.
    set_records : list of dict
        Set metadata records.
    decklist_format : str
        Format that determines which set-code field to match.

    Returns
    -------
    tuple of str
        Matching API set identifiers.
    """
    code = str(set_code).upper()
    if code == "ENERGY":
        return tuple(sorted({
            str(record["id"])
            for record in set_records
            if record.get("id")
            and "energi" in str(record.get("name", "")).casefold()
        }))
    matching = []
    for record in set_records:
        field = "limitlessId" if decklist_format == LIMITLESS_FORMAT else "ptcgoCode"
        mapped = record.get(field)
        if mapped and str(mapped).upper() == code and record.get("id"):
            matching.append(str(record["id"]))
    return tuple(sorted(set(matching)))


def _get_number_candidates(number, limitless_code):
    """
    Returns alternate API numbers for a decklist collector number.

    Parameters
    ----------
    number : str
        Decklist collector number.
    limitless_code : str
        Limitless set code used for promo mappings.

    Returns
    -------
    tuple of str
        Candidate API collector numbers.
    """
    return build_possible_numbers(number, limitless_code)


def _energy_type(name):
    """
    Detects an energy type from a card name or energy symbol.

    Parameters
    ----------
    name : str
        Card name or symbol text.

    Returns
    -------
    str or None
        Normalized energy type when recognized.
    """
    normalized_name = norm(str(name))
    for energy_type in (
        "darkness",
        "fighting",
        "lightning",
        "psychic",
        "grass",
        "water",
        "metal",
        "fire"
    ):
        if energy_type in normalized_name:
            return energy_type
    symbol_types = {
        "D": "darkness",
        "F": "fighting",
        "L": "lightning",
        "P": "psychic",
        "G": "grass",
        "W": "water",
        "M": "metal",
        "R": "fire"
    }
    symbol_match = re.search(r"\{([DFLPGWMR])\}", str(name), re.IGNORECASE)
    if symbol_match:
        return symbol_types[symbol_match.group(1).upper()]
    return None


def _is_energy_alias(item):
    """
    Checks whether a decklist entry represents a generic energy alias.

    Parameters
    ----------
    item : dict
        Parsed decklist card entry.

    Returns
    -------
    bool
        Whether the entry uses the Energy set code.
    """
    return item["set_code"].casefold() == "energy"


def _card_matches_entry(card, item, api_set_ids):
    """
    Checks whether an API card matches a decklist entry.

    Parameters
    ----------
    card : dict
        API card record.
    item : dict
        Parsed decklist entry.
    api_set_ids : iterable of str
        Permitted API set identifiers.

    Returns
    -------
    bool
        Whether both the set and card number or energy type match.
    """
    if str((card.get("set") or {}).get("id", "")) not in api_set_ids:
        return False
    if _is_energy_alias(item):
        return (
            _energy_type(card.get("name", ""))
            == _energy_type(item["name"])
        )
    number = str(card.get("number", "")).upper()
    return number in {candidate.upper() for candidate in item["number_candidates"]}


def _card_image_url(card):
    """
    Selects the best available image URL from an API card record.

    Parameters
    ----------
    card : dict
        API card record.

    Returns
    -------
    str or None
        Selected card image URL.
    """
    return get_highest_resolution_image_url(card.get("images"))


def _load_cached_requested_cards(entries):
    """
    Loads cached API cards matching requested decklist entries.

    Parameters
    ----------
    entries : list of dict
        Parsed entries with API set and number candidates.

    Returns
    -------
    dict
        Matching card records keyed by normalized decklist identifiers.
    """
    pairs = []
    for item in entries:
        if item["set_code"] == "API":
            continue
        for set_id in item["api_set_ids"]:
            pairs.extend(
                (set_id, candidate)
                for candidate in item["number_candidates"]
            )
    cached = _load_persisted_cards(pairs)
    by_key = {}
    for card in cached:
        for item in entries:
            if item["set_code"] != "API" and _card_matches_entry(
                card,
                item,
                item["api_set_ids"]
            ):
                by_key[_card_item_key(item["set_code"], item["number"])] = card
    return by_key


def _query_clauses(entries):
    """
    Builds one API query clause for each requested set and card number.

    Parameters
    ----------
    entries : list of dict
        Parsed decklist entries.

    Returns
    -------
    list of str
        API query clauses.
    """
    clauses = []
    for item in entries:
        for set_id in item["api_set_ids"]:
            if _is_energy_alias(item):
                clauses.append("(set.id:{} name:*Energy*)".format(set_id))
                continue
            clauses.append(
                "(set.id:{} number:{})".format(set_id, item["number"])
            )
    return clauses


def _split_query_clauses(clauses):
    """
    Groups API query clauses under the maximum request URL length.

    Parameters
    ----------
    clauses : iterable of str
        Individual API query clauses.

    Returns
    -------
    list of str
        Batched API query expressions.
    """
    batches = []
    current = []
    for clause in clauses:
        candidate = " OR ".join(current + [clause])
        url = requests.Request(
            "GET",
            API_CARDS_URL,
            params={
                "q": candidate,
                "page": 1,
                "pageSize": CARD_QUERY_PAGE_SIZE
            }
        ).prepare().url
        if current and len(url) > MAX_API_QUERY_URL_LENGTH:
            batches.append(" OR ".join(current))
            current = [clause]
        else:
            current.append(clause)
    if current:
        batches.append(" OR ".join(current))
    return batches


def build_decklist_image_list(
    deck_lines,
    set_records,
    decklist_format=LIMITLESS_FORMAT,
    progress_callback=None
):
    """
    Resolves a decklist into card image URLs and missing-card details.

    Parameters
    ----------
    deck_lines : iterable of str
        Decklist lines to resolve.
    set_records : list of dict
        Card-set metadata used to map decklist set codes.
    decklist_format : str
        Format of the decklist entries.
    progress_callback : callable, optional
        Receives lookup stage and progress counts.

    Returns
    -------
    tuple
        Image URLs, missing-card records, and grouped image records.

    Raises
    ------
    ValueError
        If the format is unsupported or no valid cards are present.
    """
    if decklist_format not in (LIMITLESS_FORMAT, PTCGO_FORMAT):
        raise ValueError("Unsupported decklist format: {}".format(decklist_format))

    unique_entries = {}
    for line in deck_lines:
        parsed = parse_line(line)
        if parsed is None:
            continue
        count, name, set_code, number = parsed
        key = _card_item_key(set_code, number)
        item = unique_entries.get(key)
        if item is None:
            item = {
                "name": name,
                "set_code": set_code,
                "number": number,
                "count": 0,
                "api_set_ids": (),
                "number_candidates": (),
                "error": None
            }
            unique_entries[key] = item
        item["count"] += count

    if not unique_entries:
        raise ValueError("No valid Limitless card lines were found.")

    entries = list(unique_entries.values())
    for item in entries:
        if item["set_code"] == "API":
            item["number_candidates"] = (item["number"],)
            continue
        item["api_set_ids"] = _api_set_ids(
            item["set_code"],
            set_records,
            decklist_format
        )
        mapped_code = item["set_code"]
        if decklist_format == PTCGO_FORMAT:
            mapped_code = next(
                (
                    str(record.get("limitlessId"))
                    for record in set_records
                    if str(record.get("ptcgoCode", "")).upper()
                    == item["set_code"].upper()
                    and record.get("limitlessId")
                ),
                item["set_code"]
            )
        item["number_candidates"] = _get_number_candidates(
            item["number"],
            mapped_code
        )
        if not item["api_set_ids"]:
            item["error"] = "No API set ID is mapped to set code {}.".format(
                item["set_code"]
            )

    found_cards = _load_cached_requested_cards(entries)
    ordinary_entries = [
        item for item in entries
        if item["set_code"] != "API"
        and item["api_set_ids"]
        and _card_item_key(item["set_code"], item["number"]) not in found_cards
    ]

    primary_entries = [
        item for item in ordinary_entries
        if decklist_format == LIMITLESS_FORMAT or _is_energy_alias(item)
    ]
    if primary_entries:
        clauses = _query_clauses(primary_entries)
        query_batches = _split_query_clauses(clauses)
        if progress_callback is not None:
            progress_callback("lookup", 0, len(query_batches))
        api_cards = []
        for batch_index, query in enumerate(query_batches, start=1):
            page = 1
            while True:
                try:
                    page_cards = fetch_limitless_cards(
                        query,
                        page,
                        CARD_QUERY_PAGE_SIZE
                    )
                except Exception as error:
                    for item in primary_entries:
                        item["lookup_error"] = exception_message(error)
                    break
                api_cards.extend(page_cards)
                if len(page_cards) < CARD_QUERY_PAGE_SIZE:
                    break
                page += 1
            if progress_callback is not None:
                progress_callback("lookup", batch_index, len(query_batches))
        for card in api_cards:
            _store_persisted_cards([card])
            for item in primary_entries:
                if _card_matches_entry(card, item, item["api_set_ids"]):
                    key = _card_item_key(item["set_code"], item["number"])
                    found_cards.setdefault(key, card)

    fallback_entries = [
        item for item in ordinary_entries
        if not _is_energy_alias(item)
        if _card_item_key(item["set_code"], item["number"]) not in found_cards
    ]
    if progress_callback is not None:
        progress_callback("fallback", 0, len(fallback_entries) + sum(
            item["set_code"] == "API" for item in entries
        ))

    fallback_groups = {}
    for item in fallback_entries:
        fallback_groups.setdefault(item["api_set_ids"], []).append(item)

    completed_fallbacks = 0
    api_entry_count = sum(item["set_code"] == "API" for item in entries)
    with ThreadPoolExecutor(
        max_workers=min(API_SET_LOOKUP_WORKERS, max(1, len(fallback_groups)))
    ) as executor:
        futures = {}
        for api_set_ids, group in fallback_groups.items():
            requested_numbers = [item["number"] for item in group]
            candidates = {
                item["number"]: item["number_candidates"]
                for item in group
            }
            futures[executor.submit(
                fetch_cards_by_set_ids,
                list(api_set_ids),
                requested_numbers,
                number_candidates=candidates,
                include_errors=True
            )] = group
        for future in as_completed(futures):
            group = futures[future]
            try:
                result = future.result()
                cards, errors = result if (
                    isinstance(result, tuple) and len(result) == 2
                ) else (result, {})
            except Exception as error:
                cards, errors = [], {
                    item["number"]: exception_message(error)
                    for item in group
                }
            for item in group:
                match = next(
                    (
                        card for card in cards
                        if _card_matches_entry(card, item, item["api_set_ids"])
                    ),
                    None
                )
                if match is not None:
                    found_cards[_card_item_key(
                        item["set_code"],
                        item["number"]
                    )] = match
                else:
                    item["lookup_error"] = errors.get(item["number"])
                completed_fallbacks += 1
                if progress_callback is not None:
                    progress_callback(
                        "fallback",
                        completed_fallbacks,
                        len(fallback_entries) + api_entry_count
                    )

    for item in (item for item in entries if item["set_code"] == "API"):
        try:
            card = fetch_card_by_id(item["number"])
        except Exception as error:
            card = None
            item["lookup_error"] = exception_message(error)
            card_id_parts = item["number"].split("-", 1)
            if len(card_id_parts) == 2:
                fallback = fetch_cards_by_set_ids(
                    [card_id_parts[0]],
                    [card_id_parts[1]],
                    include_errors=True
                )
                fallback_cards, fallback_errors = (
                    fallback
                    if isinstance(fallback, tuple) and len(fallback) == 2
                    else (fallback, {})
                )
                card = next(iter(fallback_cards), None)
                if card is None:
                    item["lookup_error"] = (
                        fallback_errors.get(card_id_parts[1])
                        or item["lookup_error"]
                    )
        if card is not None:
            found_cards[_card_item_key(item["set_code"], item["number"])] = card
        completed_fallbacks += 1
        if progress_callback is not None:
            progress_callback(
                "fallback",
                completed_fallbacks,
                len(fallback_entries) + api_entry_count
            )

    image_urls = []
    missing_cards = []
    image_records = []
    for item in entries:
        key = _card_item_key(item["set_code"], item["number"])
        card = found_cards.get(key)
        image_url = _card_image_url(card) if card else None
        if not image_url:
            error = item.get("lookup_error") or item.get("error")
            if error:
                error = "API lookup failed: {}".format(error)
            else:
                error = "No card matched the requested API set and collector number."
            missing_cards.append({
                "name": item["name"],
                "set_code": item["set_code"],
                "number": item["number"],
                "count": item["count"],
                "error": error
            })
            continue
        record_item = {
            "name": item["name"],
            "set_code": item["set_code"],
            "number": item["number"]
        }
        image_records.append((record_item, item["count"], image_url))
        image_urls.extend([image_url] * item["count"])
    return image_urls, missing_cards, image_records


def get_image(url, target_size=None):
    """
    Downloads, caches, and prepares a card image for printing.

    Parameters
    ----------
    url : str
        Image URL.
    target_size : tuple of int, optional
        Minimum target width and height in pixels.

    Returns
    -------
    PIL.Image.Image
        Processed card image.

    Raises
    ------
    ValueError
        If the requested image dimensions are invalid.
    RuntimeError
        If the image request fails.
    """
    if target_size is None:
        target_size = (TARGET_W, TARGET_H)
    if len(target_size) != 2:
        raise ValueError("Image target size must contain a width and height.")
    target_width, target_height = (int(value) for value in target_size)
    if target_width <= 0 or target_height <= 0:
        raise ValueError("Image target dimensions must be greater than zero.")
    cache_key = (url, target_width, target_height)
    with image_cache_lock:
        cached_image = image_cache.get(cache_key)
    if cached_image is not None:
        return cached_image.copy()

    response = _request_with_retries(image_session, url, image=True)
    with Image.open(BytesIO(response.content)) as source:
        source_image = source.copy()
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

    scale = max(
        target_width / image.width,
        target_height / image.height,
        1.0
    )
    resized_size = (
        int(math.ceil(image.width * scale)),
        int(math.ceil(image.height * scale))
    )
    if image.size != resized_size:
        image = image.resize(resized_size, Image.LANCZOS)
    if alpha is not None and alpha.size != resized_size:
        alpha = alpha.resize(resized_size, Image.LANCZOS)
    image = ImageEnhance.Color(image).enhance(SATURATION)
    image = ImageEnhance.Brightness(image).enhance(BRIGHTNESS)
    image = ImageEnhance.Contrast(image).enhance(CONTRAST)
    image = adjust_gamma(image, 0.92)
    image = image.filter(
        ImageFilter.UnsharpMask(radius=0.5, percent=120, threshold=2)
    )
    if alpha is not None:
        image.putalpha(alpha)
    with image_cache_lock:
        image_cache[cache_key] = image.copy()
    return image


def has_square_cropped_corners(image):
    """
    Detects whether the image has opaque, square-cropped corners.

    Parameters
    ----------
    image : PIL.Image.Image
        Card image to inspect.

    Returns
    -------
    bool
        Whether corner extension should be considered.
    """
    if "A" not in image.getbands() and "transparency" not in image.info:
        return True
    alpha = image.convert("RGBA").getchannel("A")
    width, height = image.size
    sample_size = max(1, int(round(min(width, height) * 0.01)))
    corners = (
        (0, 0, sample_size, sample_size),
        (width - sample_size, 0, width, sample_size),
        (0, height - sample_size, sample_size, height),
        (width - sample_size, height - sample_size, width, height)
    )
    return any(
        alpha.crop(box).getextrema()[1] > 16
        for box in corners
    )


def _pixel_difference(first, second):
    """
    Calculates the largest RGB channel difference between two pixels.

    Parameters
    ----------
    first, second : tuple
        Pixel color values.

    Returns
    -------
    int
        Maximum absolute RGB channel difference.
    """
    return max(abs(int(a) - int(b)) for a, b in zip(first[:3], second[:3]))


def _find_edge_transition(samples, max_search):
    """
    Finds the first stable color transition in edge samples.

    Parameters
    ----------
    samples : sequence of tuple
        Pixel colors sampled inward from an image edge.
    max_search : int
        Maximum transition distance to inspect.

    Returns
    -------
    int
        Transition index, or zero when no stable transition is found.
    """
    limit = min(max_search, len(samples) - 2)
    for index in range(limit):
        difference = _pixel_difference(samples[index], samples[index + 1])
        if difference < 35:
            continue
        stable = all(
            _pixel_difference(samples[index + offset], samples[index + offset + 1])
            < 35
            for offset in range(1, min(4, limit - index))
        )
        if stable:
            return index + 1
    return 0


def _estimate_existing_border_width(image, max_search):
    """
    Estimates the existing border width by sampling scaled image edges.

    Parameters
    ----------
    image : PIL.Image.Image
        Card image to inspect.
    max_search : int
        Maximum border width to search in source pixels.

    Returns
    -------
    int
        Estimated border width in source pixels, or zero if undetected.
    """
    rgb_image = image.convert("RGB")
    width, height = rgb_image.size
    detection_image = rgb_image.copy()
    detection_image.thumbnail(
        _BORDER_DETECTION_MAX_SIZE,
        Image.Resampling.LANCZOS
    )
    scale = min(
        detection_image.width / width,
        detection_image.height / height
    )
    width, height = detection_image.size
    max_search = max(2, int(round(max_search * scale)))
    sample_x = max(1, min(width - 2, int(width * 0.15)))
    sample_y = max(1, min(height - 2, int(height * 0.15)))
    pixels = detection_image.load()
    scans = (
        [pixels[x, sample_y] for x in range(min(width, max_search + 2))],
        [pixels[width - 1 - x, sample_y] for x in range(min(width, max_search + 2))],
        [pixels[sample_x, y] for y in range(min(height, max_search + 2))],
        [pixels[sample_x, height - 1 - y] for y in range(min(height, max_search + 2))]
    )
    transitions = [
        _find_edge_transition(scan, max_search)
        for scan in scans
    ]
    positive = [value for value in transitions if value > 0]
    if not positive:
        return 0
    return int(round(sorted(positive)[len(positive) // 2] / scale))


def _fit_image_dimension(image, target_size, horizontal):
    """
    Crops or edge-extends one image dimension to the target size.

    Parameters
    ----------
    image : PIL.Image.Image
        Source image.
    target_size : int
        Desired width or height in pixels.
    horizontal : bool
        Whether to adjust the width rather than the height.

    Returns
    -------
    PIL.Image.Image
        Image adjusted to the target dimension.
    """
    current_size = image.width if horizontal else image.height
    if current_size == target_size:
        return image
    if current_size > target_size:
        start = (current_size - target_size) // 2
        box = (
            (start, 0, start + target_size, image.height)
            if horizontal
            else (0, start, image.width, start + target_size)
        )
        return image.crop(box)

    before = (target_size - current_size) // 2
    after = target_size - current_size - before
    if horizontal:
        expanded = Image.new(image.mode, (target_size, image.height))
        expanded.paste(image, (before, 0))
        left_edge = image.crop((0, 0, 1, image.height)).resize(
            (before, image.height),
            Image.Resampling.NEAREST
        )
        right_edge = image.crop(
            (image.width - 1, 0, image.width, image.height)
        ).resize((after, image.height), Image.Resampling.NEAREST)
        expanded.paste(left_edge, (0, 0))
        expanded.paste(right_edge, (before + image.width, 0))
        return expanded

    expanded = Image.new(image.mode, (image.width, target_size))
    expanded.paste(image, (0, before))
    top_edge = image.crop((0, 0, image.width, 1)).resize(
        (image.width, before),
        Image.Resampling.NEAREST
    )
    bottom_edge = image.crop(
        (0, image.height - 1, image.width, image.height)
    ).resize((image.width, after), Image.Resampling.NEAREST)
    expanded.paste(top_edge, (0, 0))
    expanded.paste(bottom_edge, (0, before + image.height))
    return expanded


@lru_cache(maxsize=8)
def _get_rounded_card_mask(width, height, radius):
    """
    Creates an antialiased rounded-rectangle alpha mask.

    Parameters
    ----------
    width, height : int
        Mask dimensions in pixels.
    radius : int
        Corner radius in pixels.

    Returns
    -------
    PIL.Image.Image
        Grayscale rounded-corner mask.
    """
    antialias_scale = 4
    mask_size = (width * antialias_scale, height * antialias_scale)
    alpha_mask = Image.new("L", mask_size, 0)
    ImageDraw.Draw(alpha_mask).rounded_rectangle(
        (0, 0, mask_size[0] - 1, mask_size[1] - 1),
        radius=radius * antialias_scale,
        fill=255
    )
    return alpha_mask.resize((width, height), Image.Resampling.LANCZOS)


def extend_card_corners(image, target_border_width):
    """
    Extends a card image's corners to a rounded card border.

    Parameters
    ----------
    image : PIL.Image.Image
        Card image to extend.
    target_border_width : int or float
        Desired border width in source pixels.

    Returns
    -------
    PIL.Image.Image
        Copy of the image with extended corners.

    Raises
    ------
    ValueError
        If the requested border width is not positive.
    """
    if target_border_width <= 0:
        raise ValueError("Target border width must be greater than zero.")
    width, height = image.size
    max_border = max(0, min((width - 2) // 2, (height - 2) // 2))
    target = min(int(round(target_border_width)), max_border)
    if target <= 0:
        return image.copy()

    existing = _estimate_existing_border_width(
        image,
        max_search=max(target * 2, 2)
    )
    source = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    content_width = max(1, width - 2 * existing)
    content_height = max(1, height - 2 * existing)
    resized_width = max(
        1,
        int(round(width * (width - 2 * target) / content_width))
    )
    resized_height = max(
        1,
        int(round(height * (height - 2 * target) / content_height))
    )
    resized = source.resize(
        (resized_width, resized_height),
        Image.Resampling.LANCZOS
    )
    resized = _fit_image_dimension(resized, width, horizontal=True)
    extended = _fit_image_dimension(resized, height, horizontal=False)
    if extended.mode != "RGBA":
        extended = extended.convert("RGBA")

    radius = max(1, int(round(height * CARD_CORNER_RADIUS_RATIO)))
    alpha_mask = _get_rounded_card_mask(width, height, radius)
    extended.putalpha(ImageChops.multiply(extended.getchannel("A"), alpha_mask))
    return extended


def norm(text):
    text = str(text).lower()
    text = text.replace("★", "star").replace("◇", "prism star")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(
        character
        for character in text
        if not unicodedata.combining(character)
    )
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_name_for_api(name):
    name = re.sub(r"\bprism\s*star\b", "◇", name, flags=re.IGNORECASE)
    name = re.sub(r"\bstar\b", "★", name, flags=re.IGNORECASE)

    def replace_energy(match):
        return " ".join("{{{}}}".format(letter) for letter in match.group(1))

    if re.search(r"\b(unit|blend)\s+energy\b", name, re.IGNORECASE):
        name = re.sub(r"\b([LWMFPDC]+)\b$", replace_energy, name)
    return re.sub(r"\s+", " ", name).strip()


def build_name_aliases(name):
    if not name:
        return []
    raw = str(name).strip()
    lowered = raw.lower()
    aliases = [raw, lowered]
    normalized = re.sub(r"[^a-z0-9]+", " ", lowered).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    compact = re.sub(r"[^a-z0-9]+", "", lowered)
    apostrophe_safe = re.sub(r"['’]", "", lowered)
    apostrophe_normalized = re.sub(
        r"[^a-z0-9]+",
        " ",
        apostrophe_safe
    ).strip()
    apostrophe_normalized = re.sub(r"\s+", " ", apostrophe_normalized)
    apostrophe_compact = re.sub(r"[^a-z0-9]+", "", apostrophe_safe)
    aliases.extend((
        normalized,
        compact,
        apostrophe_normalized,
        apostrophe_compact
    ))
    for suffix in (
        " ex", " gx", " legend", " star", " prism star",
        " lv x", " lv.x", " g", " v"
    ):
        if suffix in lowered:
            without_suffix = lowered.replace(suffix, " ").strip()
            aliases.extend((
                without_suffix,
                re.sub(r"[^a-z0-9]+", " ", without_suffix).strip(),
                re.sub(r"[^a-z0-9]+", "", without_suffix)
            ))
    return list(dict.fromkeys(alias.strip() for alias in aliases if alias.strip()))


def make_lookup_key(name, number, set_code):
    return (
        norm(name),
        str(number).upper().strip(),
        str(set_code).upper().strip()
    )


def resolve(cards, name, number, set_code):
    if not cards:
        return None
    target_name = norm(name)
    target_number = str(number).upper()
    target_aliases = set(build_name_aliases(name))
    best = None
    best_score = -999
    best_name_score = -1
    for card in cards:
        score = 0
        name_score = 0
        card_name = norm(card.name)
        card_number = str(card.number).upper()
        same_set = False
        card_aliases = set(build_name_aliases(card.name))
        if card_name == target_name:
            name_score = 100
            score += 100
        alias_overlap = len(target_aliases & card_aliases)
        if alias_overlap:
            name_score = max(name_score, 80 * alias_overlap)
            score += 80 * alias_overlap
        elif target_name in card_name or card_name in target_name:
            name_score = 50
            score += 50
        if card_number == target_number:
            score += 100
        elif target_number and card_number.endswith(target_number):
            score += 50
        if hasattr(card, "set") and card.set:
            set_id = card.set.id.lower()
            if set_code.lower() in set_id:
                score += 50
                same_set = True
            if card.set.ptcgoCode and (
                card.set.ptcgoCode.upper() == set_code.upper()
            ):
                score += 100
                same_set = True
        if card_number == target_number and same_set:
            score += 150
        if hasattr(card, "images"):
            score += 5
        if name_score >= 50 and (
            name_score > best_name_score
            or (name_score == best_name_score and score > best_score)
        ):
            best_name_score = name_score
            best_score = score
            best = card
    return best


def adjust_gamma(image, gamma=0.92):
    inverse = 1.0 / gamma
    table = [
        ((index / 255.0) ** inverse) * 255
        for index in range(256)
    ]
    return image.point(table * 3)
