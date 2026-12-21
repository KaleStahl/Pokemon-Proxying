"""
Workspace.py
Created on 2026-12-20 by Kale Stahl
Last Updated on 2026-12-21 by Kale Stahl
"""

import json
import math
import os
import re
import tempfile
from PDFOptions import PDFOptions
from paperSize import PaperSizes


WORKSPACE_VERSION = 1

def serialize_pdf_options(options):
    """
    Serializes a PDFOptions object into a dictionary.
    Args:
        options (PDFOptions): The PDFOptions object to serialize.
    Returns:
        dict: A dictionary representation of the PDFOptions object.
    """
    return {
        "output_file": options.output_file,
        "cards_per_page": options.cards_per_page,
        "paper": options.paper.name,
        "left_margin": options.left_margin,
        "right_margin": options.right_margin,
        "top_margin": options.top_margin,
        "bottom_margin": options.bottom_margin,
        "horizontal_spacing": options.horizontal_spacing,
        "vertical_spacing": options.vertical_spacing,
        "card_width": options.card_width,
        "card_height": options.card_height,
        "orientation": options.orientation,
        "saturation": options.saturation,
        "brightness": options.brightness,
        "contrast": options.contrast,
        "red": options.red,
        "green": options.green,
        "blue": options.blue,
        "card_backs": options.card_backs,
        "card_back_text": options.card_back_text,
        "card_back_text_bold": options.card_back_text_bold,
        "card_back_text_italic": options.card_back_text_italic,
        "card_back_text_color": options.card_back_text_color,
        "card_back_text_font_size": options.card_back_text_font_size,
        "card_back_text_justification": options.card_back_text_justification,
        "card_back_flip_edge": options.card_back_flip_edge,
        "proxy_text": options.proxy_text,
        "proxy_text_bold": options.proxy_text_bold,
        "proxy_text_italic": options.proxy_text_italic,
        "proxy_text_color": options.proxy_text_color,
        "proxy_text_font_size": options.proxy_text_font_size,
        "proxy_text_justification": options.proxy_text_justification,
        "target_dpi": options.target_dpi,
        "print_proxy_text": options.print_proxy_text,
        "card_back_file": options.card_back_file,
        "autofit": options.autofit
    }


def serialize_border_extension_selections(selections):
    """
    Serializes border extension selections into a list of dictionaries.

    Args:
        selections (dict): A dictionary of border extension selections.
    Returns:
        list: A list of dictionaries representing the serialized selections.
    """
    serialized = []
    for key, enabled in selections.items():
        if not isinstance(key, tuple) or len(key) != 3:
            raise ValueError("Border extension selection keys are invalid.")
        decklist_format, set_code, number = key
        if not all(isinstance(value, str) and value for value in key):
            raise ValueError("Border extension selection identifiers are invalid.")
        if not isinstance(enabled, bool):
            raise ValueError("Border extension selections must be boolean.")
        serialized.append({
            "decklist_format": decklist_format,
            "set_code": set_code,
            "number": number,
            "enabled": enabled
        })
    return serialized


def deserialize_border_extension_selections(selections):
    """
    Deserializes a list of border extension selections into a dictionary.
    Args:
        selections (list): A list of dictionaries representing the serialized selections.
    Returns:
        dict: A dictionary of border extension selections.
    """
    if selections is None:
        return {}
    if not isinstance(selections, list):
        raise ValueError("Workspace border extension selections are invalid.")
    return {
        (
            selection["decklist_format"],
            selection["set_code"].upper(),
            selection["number"].upper()
        ): selection["enabled"]
        for selection in selections
    }


def deserialize_pdf_options(data):
    """
    Deserializes a dictionary into a PDFOptions object.

    Args:
        data (dict): A dictionary representing the serialized PDF options.

    Returns:
        PDFOptions: The deserialized PDFOptions object.
    """
    if not isinstance(data, dict):
        raise ValueError("Workspace PDF settings are missing or invalid.")

    try:
        paper = PaperSizes[data["paper"]].value
        numeric_values = {
            key: _finite_number(data[key], key)
            for key in (
                "left_margin",
                "right_margin",
                "top_margin",
                "bottom_margin",
                "horizontal_spacing",
                "vertical_spacing",
                "card_width",
                "card_height",
                "saturation",
                "brightness",
                "contrast",
                "red",
                "green",
                "blue"
            )
        }
        cards_per_page = _positive_integer(data["cards_per_page"], "cards_per_page")
        target_dpi = _positive_integer(data["target_dpi"], "target_dpi")
        style_font_sizes = {
            key: _finite_number(data.get(key, 8), key)
            for key in ("proxy_text_font_size", "card_back_text_font_size")
        }
        style_toggles = {}
        for key in (
            "proxy_text_bold",
            "proxy_text_italic",
            "card_back_text_bold",
            "card_back_text_italic"
        ):
            style_toggles[key] = data.get(key, False)
            if not isinstance(style_toggles[key], bool):
                raise ValueError(
                    "Workspace PDF setting '{}' must be boolean.".format(key)
                )
        style_strings = {
            "proxy_text_color": data.get("proxy_text_color", "#000000"),
            "proxy_text_justification": data.get(
                "proxy_text_justification",
                "left"
            ),
            "card_back_text_color": data.get(
                "card_back_text_color",
                "#000000"
            ),
            "card_back_text_justification": data.get(
                "card_back_text_justification",
                "left"
            ),
            "card_back_flip_edge": data.get("card_back_flip_edge", "long")
        }
        output_file = data["output_file"]
        orientation = data["orientation"]
        card_back_file = data["card_back_file"]
        if not isinstance(output_file, str):
            raise ValueError("Workspace PDF output path must be a string.")
        if orientation not in ("portrait", "landscape"):
            raise ValueError("Workspace PDF orientation is invalid.")
        if card_back_file is not None and not isinstance(card_back_file, str):
            raise ValueError("Workspace card-back path must be a string or null.")
        for key in ("card_backs", "print_proxy_text", "autofit"):
            if not isinstance(data[key], bool):
                raise ValueError("Workspace PDF setting '{}' must be boolean.".format(key))
        for key in ("card_back_text", "proxy_text"):
            if not isinstance(data[key], str):
                raise ValueError("Workspace PDF setting '{}' must be a string.".format(key))
        for key in ("proxy_text_color", "card_back_text_color"):
            color = style_strings[key]
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                raise ValueError(
                    "Workspace PDF setting '{}' must be a #RRGGBB color.".format(key)
                )
        for key in (
            "proxy_text_justification",
            "card_back_text_justification"
        ):
            if style_strings[key] not in ("left", "center", "right"):
                raise ValueError(
                    "Workspace PDF setting '{}' is invalid.".format(key)
                )
        if style_strings["card_back_flip_edge"] not in ("long", "short"):
            raise ValueError("Workspace card-back flip edge is invalid.")
    except KeyError as error:
        raise ValueError(
            "Workspace is missing PDF setting '{}'.".format(error.args[0])
        ) from error

    if numeric_values["card_width"] <= 0 or numeric_values["card_height"] <= 0:
        raise ValueError("Workspace card dimensions must be greater than zero.")
    if not data["autofit"] and any(
        numeric_values[key] < 0
        for key in (
            "left_margin",
            "right_margin",
            "top_margin",
            "bottom_margin",
            "horizontal_spacing",
            "vertical_spacing"
        )
    ):
        raise ValueError("Workspace margins and spacing must be a positive real number.")
    if any(
        numeric_values[key] < 0 or numeric_values[key] > 3
        for key in ("saturation", "brightness", "contrast", "red", "green", "blue")
    ):
        raise ValueError("Workspace color settings must be between 0 and 3.")
    if any(not 1 <= size <= 72 for size in style_font_sizes.values()):
        raise ValueError("Identifier font sizes must be between 1 and 72 points.")

    return PDFOptions(
        output_file=output_file,
        cards_per_page=cards_per_page,
        paper=paper,
        left_margin=numeric_values["left_margin"],
        right_margin=numeric_values["right_margin"],
        top_margin=numeric_values["top_margin"],
        bottom_margin=numeric_values["bottom_margin"],
        horizontal_spacing=numeric_values["horizontal_spacing"],
        vertical_spacing=numeric_values["vertical_spacing"],
        card_width=numeric_values["card_width"],
        card_height=numeric_values["card_height"],
        orientation=orientation,
        saturation=numeric_values["saturation"],
        brightness=numeric_values["brightness"],
        contrast=numeric_values["contrast"],
        red=numeric_values["red"],
        green=numeric_values["green"],
        blue=numeric_values["blue"],
        cardBacks=data["card_backs"],
        cardBackText=data["card_back_text"],
        card_back_text_bold=style_toggles["card_back_text_bold"],
        card_back_text_italic=style_toggles["card_back_text_italic"],
        card_back_text_color=style_strings["card_back_text_color"],
        card_back_text_font_size=style_font_sizes["card_back_text_font_size"],
        card_back_text_justification=style_strings[
            "card_back_text_justification"
        ],
        card_back_flip_edge=style_strings["card_back_flip_edge"],
        proxyText=data["proxy_text"],
        proxy_text_bold=style_toggles["proxy_text_bold"],
        proxy_text_italic=style_toggles["proxy_text_italic"],
        proxy_text_color=style_strings["proxy_text_color"],
        proxy_text_font_size=style_font_sizes["proxy_text_font_size"],
        proxy_text_justification=style_strings["proxy_text_justification"],
        TargetDPI=target_dpi,
        print_proxy_text=data["print_proxy_text"],
        card_back_file=card_back_file,
        autofit=data["autofit"]
    )


def write_workspace(path, manifest):
    """
    Writes the workspace settings to a file.

    Args:
        path (str): The path to the workspace file.
        manifest (dict): The workspace manifest to write.
    """
    _validate_manifest(manifest)
    document = {
        "version": WORKSPACE_VERSION,
        "decklist": manifest["decklist"],
        "decklist_format": manifest["decklist_format"],
        "pdf_options": manifest["pdf_options"],
        "border_extension_selections": manifest.get(
            "border_extension_selections",
            []
        )
    }
    directory = os.path.dirname(os.path.abspath(path))
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".tmp",
            prefix=".workspace-",
            dir=directory,
            delete=False
        ) as temporary_file:
            temporary_path = temporary_file.name
            json.dump(document, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_path, path)
    except Exception:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)
        raise


def read_workspace(path):
    """
    Reads the workspace settings from a file.

    Args:
        path (str): The path to the workspace file.

    Returns:
        dict: The workspace manifest read from the file.

    Raises:
        ValueError: If the workspace file is not valid JSON or fails validation.
    """
    try:
        with open(path, "r", encoding="utf-8") as workspace_file:
            document = json.load(workspace_file)
    except json.JSONDecodeError as error:
        raise ValueError("Workspace text is not valid JSON.") from error
    _validate_manifest(document)
    return document


def _validate_manifest(document):
    """
    Validates the workspace manifest.

    Args:
        document (dict): The workspace manifest to validate.

    Raises:
        ValueError: If the manifest is invalid.
    """
    if not isinstance(document, dict):
        raise ValueError("Workspace settings must be an object.")
    if document.get("version") != WORKSPACE_VERSION:
        raise ValueError("This workspace version is not supported. (I probably will never change the version so if you see this error you f'ed up lol)")
    if not isinstance(document.get("decklist"), str):
        raise ValueError("Workspace decklist data is missing or invalid.")
    if not isinstance(document.get("decklist_format"), str):
        raise ValueError("Workspace decklist format is missing or invalid.")
    if not isinstance(document.get("pdf_options"), dict):
        raise ValueError("Workspace PDF settings are missing or invalid.")
    selections = document.get("border_extension_selections", [])
    if not isinstance(selections, list):
        raise ValueError("Workspace border extension selections are invalid.")
    for selection in selections:
        if not isinstance(selection, dict):
            raise ValueError("Workspace border extension selection is invalid.")
        if any(
            not isinstance(selection.get(key), str) or not selection[key]
            for key in ("decklist_format", "set_code", "number")
        ):
            raise ValueError("Workspace border extension identifiers are invalid.")
        if not isinstance(selection.get("enabled"), bool):
            raise ValueError("Workspace border extension selection must be boolean.")


def _finite_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Workspace PDF setting '{}' must be numeric.".format(name))
    if not math.isfinite(value):
        raise ValueError("Workspace PDF setting '{}' must be finite.".format(name))
    return float(value)


def _positive_integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("Workspace PDF setting '{}' must be a positive integer.".format(name))
    return value
