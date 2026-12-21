"""
Custom card decklist helpers for the GUI.
"""

import json
import os
import re
import sys

import ProxyResolver as proxies


def _relative_image_path(image_path):
    absolute_path = os.path.abspath(image_path)
    try:
        return os.path.relpath(absolute_path)
    except ValueError:
        return absolute_path


def resolve_image_path(image_path):
    if not image_path:
        return image_path
    if os.path.normcase(os.path.basename(image_path)) == "en_cardback.png":
        bundled_directory = (
            getattr(sys, "_MEIPASS", None)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__))
        )
        bundled_path = os.path.join(bundled_directory, "en_cardback.png")
        if os.path.isfile(bundled_path):
            return bundled_path
    candidates = [
        os.path.expanduser(image_path),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), image_path),
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            os.path.basename(image_path)
        )
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return _relative_image_path(candidate)
    return image_path


def format_custom_line(name, set_code, number, image_path, count=1):
    """
    Formats a custom card with its metadata as a decklist entry.

    Parameters
    ----------
    name : str
        Card name.
    set_code : str
        Displayed set code.
    number : str
        Displayed collector number.
    image_path : str or os.PathLike
        Source image path.
    count : int
        Number of copies.

    Returns
    -------
    str
        Custom-card decklist entry.

    Raises
    ------
    ValueError
        If the image path or copy count is invalid.
    """
    name = str(name).strip()
    set_code = str(set_code).strip()
    number = str(number).strip()
    count = int(count)
    image_path = os.fsdecode(os.fspath(image_path))
    if not image_path.strip():
        raise ValueError("A custom card image path is required.")
    image_path = _relative_image_path(image_path)
    if count < 1:
        raise ValueError("Custom card count must be greater than zero.")
    if not name or not set_code or not number:
        return format_custom_path_line(image_path, count)
    if (
        any(character.isspace() for character in set_code)
        or any(character.isspace() for character in number)
        or "\n" in name
        or "\r" in name
    ):
        raise ValueError("Custom cards need a name, set, and number.")
    count_prefix = "{} ".format(count) if count > 1 else ""
    return "CUSTOM: {}{} {} {} {}".format(
        count_prefix,
        name,
        set_code,
        number,
        json.dumps(image_path)
    )


def format_custom_path_line(image_path, count=1):
    """
    Formats a custom card image path as a decklist entry.

    Parameters
    ----------
    image_path : str or os.PathLike
        Source image path.
    count : int
        Number of copies.

    Returns
    -------
    str
        Custom-card decklist entry.

    Raises
    ------
    ValueError
        If the path is empty or the copy count is invalid.
    """
    count = int(count)
    image_path = os.fsdecode(os.fspath(image_path))
    if not image_path.strip():
        raise ValueError("A custom card image path is required.")
    image_path = _relative_image_path(image_path)
    if count < 1:
        raise ValueError("Custom card count must be greater than zero.")
    count_prefix = "{} ".format(count) if count > 1 else ""
    return "CUSTOM: {}{}".format(count_prefix, json.dumps(image_path))


def parse_custom_line(line):
    """
    Parses a custom-card decklist entry.

    Parameters
    ----------
    line : str
        Decklist line to parse.

    Returns
    -------
    dict or None
        Parsed card metadata, or ``None`` for an invalid or non-custom line.
    """
    line = line.strip()
    path_pattern = r'"(?:\\.|[^"\\])*"|[^\s]+'
    path_only_match = re.fullmatch(
        r"CUSTOM:\s*(?:(\d+)\s+)?(" + path_pattern + r")",
        line,
        re.IGNORECASE
    )
    if path_only_match:
        try:
            path_token = path_only_match.group(2)
            image_path = (
                json.loads(path_token)
                if path_token.startswith('"')
                else path_token
            )
        except json.JSONDecodeError:
            return None
        if not image_path:
            return None
        count = int(path_only_match.group(1) or 1)
        if count < 1:
            return None
        name = os.path.splitext(os.path.basename(image_path))[0]
        if not name:
            return None
        return {
            "name": name,
            "set_code": "",
            "number": "",
            "image_path": image_path,
            "count": count
        }

    custom_match = re.fullmatch(
        r"CUSTOM:\s+(?:(\d+)\s+)?(.+?)\s+(\S+)\s+(\S+)\s+(" + path_pattern + r")",
        line,
        re.IGNORECASE
    )
    if not custom_match:
        return None
    try:
        path_token = custom_match.group(5)
        image_path = (
            json.loads(path_token)
            if path_token.startswith('"')
            else path_token
        )
    except json.JSONDecodeError:
        return None
    count = int(custom_match.group(1) or 1)
    name = custom_match.group(2).strip()
    if not name or not image_path or count < 1:
        return None
    return {
        "name": name,
        "set_code": custom_match.group(3),
        "number": custom_match.group(4),
        "image_path": image_path,
        "count": count
    }


def parse_line(line):
    """
    Parses a custom or standard card decklist line.

    Parameters
    ----------
    line : str
        Decklist line to parse.

    Returns
    -------
    tuple or None
        Copy count, name, set code, and number or image path.
    """
    custom_card = parse_custom_line(line)
    if custom_card is not None:
        return (
            custom_card["count"],
            custom_card["name"],
            "CUSTOM",
            custom_card["image_path"]
        )
    return proxies.parse_line(line)


def collate_decklist(decklist):
    """
    Removes category headers and combines exact duplicate cards in a decklist.

    Parameters
    ----------
    decklist : str
        Decklist text to collate.

    Returns
    -------
    str
        Collated decklist text.
    """
    category_header_pattern = re.compile(
        r"^\s*(Pokémon|Pokemon|Trainer|Energy)\s*:\s*\d+\s*$",
        re.IGNORECASE
    )
    original_lines = [
        line
        for line in decklist.splitlines()
        if category_header_pattern.fullmatch(line) is None
    ]
    has_trailing_newline = decklist.endswith(("\n", "\r"))

    collated_lines = []
    grouped_cards = {}

    for line in original_lines:
        custom_card = parse_custom_line(line)
        parsed = parse_line(line)
        if parsed is None:
            collated_lines.append(line)
            continue

        count, name, set_code, number = parsed
        if custom_card is not None:
            key = (
                "CUSTOM",
                os.path.normcase(os.path.abspath(custom_card["image_path"]))
            )
        else:
            key = (
                name.casefold(),
                set_code.casefold(),
                number.casefold()
            )

        group = grouped_cards.get(key)
        if group is None:
            grouped_cards[key] = {
                "line_index": len(collated_lines),
                "count": count,
                "name": name,
                "set_code": set_code,
                "number": number,
                "custom_card": custom_card
            }
            collated_lines.append(line)
            continue

        group["count"] += count
        if custom_card is not None:
            first_card = group["custom_card"]
            if first_card["set_code"] and first_card["number"]:
                collated_lines[group["line_index"]] = format_custom_line(
                    first_card["name"],
                    first_card["set_code"],
                    first_card["number"],
                    first_card["image_path"],
                    group["count"]
                )
            else:
                collated_lines[group["line_index"]] = format_custom_path_line(
                    first_card["image_path"],
                    group["count"]
                )
        elif group["set_code"].upper() == "API":
            collated_lines[group["line_index"]] = "{} {} API:{}".format(
                group["count"],
                group["name"],
                group["number"]
            )
        else:
            collated_lines[group["line_index"]] = "{} {} {} {}".format(
                group["count"],
                group["name"],
                group["set_code"],
                group["number"]
            )

    result = "\n".join(collated_lines)
    if has_trailing_newline and collated_lines:
        result += "\n"
    return result
