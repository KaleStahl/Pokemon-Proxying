"""
test_pdf_generator.py
Created on 2026-12-20 by Kale Stahl
Last Updated on 2026-12-20 by Kale Stahl
"""

from collections import OrderedDict
import json
import os
import queue
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PIL import Image, ImageChops, ImageDraw
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
import reportlab.rl_config as rl_config

SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
GUI_DIR = SOURCE_DIR
sys.path.insert(0, SOURCE_DIR)
sys.path.insert(0, GUI_DIR)

import CardSearch
import CustomCards
import ProxyResolver as proxies
from PDFGenerator import PDFGenerator
from PDFOptions import PDFOptions
import UserInterface
import Workspace


class PDFGeneratorTests(unittest.TestCase):
    @staticmethod
    def _create_card_selection_app(decklist_format, decklist=""):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_active = False
        app._decklist_collate_after_id = None
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = decklist_format
        app._decklist = Mock()
        app._decklist.get.return_value = decklist
        app._card_search_selected_cards = {}
        app._card_search_selection_text = Mock()
        app._card_search_add_button = Mock()
        return app

    def test_application_starts_maximized(self):
        root = Mock()
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = root

        with patch.object(app, "uxFileMenu"), patch.object(app, "uxLayout"):
            app.uxInitialize()

        root.state.assert_called_once_with("zoomed")
        root.mainloop.assert_called_once()

    def test_save_before_exit_option_defaults_unchecked(self):
        root = Mock()
        save_before_exit = Mock()
        with patch(
            "UserInterface.tk.BooleanVar",
            return_value=save_before_exit
        ) as boolean_var, patch.object(UserInterface, "PDFGenerator"):
            UserInterface.UserInterface(root)

        boolean_var.assert_called_once_with(master=root, value=False)

    def test_window_title_includes_saved_workspace_name(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._workspace_file = None
        app._workspaceHasUnsavedChanges = Mock(return_value=True)

        app._updateWindowTitle()
        app._workspace_file = os.path.join("workspaces", "Deck One.txt")
        app._updateWindowTitle()

        self.assertEqual(
            app._root.title.call_args_list,
            [call("ProxyPrintGUI"), call("ProxyPrintGUI - Deck One")]
        )

    def test_window_title_marks_unchanged_workspace_as_saved(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._workspace_file = os.path.join("workspaces", "Deck One.txt")
        app._last_saved_workspace_state = ("saved",)
        app._captureWorkspaceState = Mock(return_value=("saved",))

        app._updateWindowTitle()
        app._captureWorkspaceState.return_value = ("changed",)
        app._updateWindowTitle()

        self.assertEqual(
            app._root.title.call_args_list,
            [
                call("ProxyPrintGUI - Deck One - Saved"),
                call("ProxyPrintGUI - Deck One")
            ]
        )

    def test_save_workspace_as_updates_window_title(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_active = False
        app._workspace_file = None
        app._root = Mock()
        app._workspaceHasUnsavedChanges = Mock(return_value=False)
        app._writeWorkspace = Mock(return_value=True)
        path = os.path.join("workspaces", "Deck One.txt")

        with patch(
            "UserInterface.filedialog.asksaveasfilename",
            return_value=path
        ):
            self.assertTrue(app.uxSaveWorkspaceAs())

        app._root.title.assert_called_once_with(
            "ProxyPrintGUI - Deck One - Saved"
        )

    def test_save_pdf_uses_loaded_workspace_name_and_folder(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = os.path.join("workspaces", "Deck One.txt")
        app._pdf_options = PDFOptions(output_file="default.pdf")
        app._startGeneration = Mock(return_value="started")

        result = app.uxSavePDF()

        expected_path = os.path.join("workspaces", "Deck One.pdf")
        self.assertEqual(result, "started")
        self.assertEqual(app._pdf_options.output_file, expected_path)
        app._startGeneration.assert_called_once_with(expected_path)

    def test_save_pdf_uses_default_path_without_saved_workspace(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = None
        app._pdf_options = PDFOptions(output_file="default.pdf")
        app._startGeneration = Mock(return_value="started")

        result = app.uxSavePDF()

        self.assertEqual(result, "started")
        app._startGeneration.assert_called_once_with("default.pdf")

    def test_open_pdf_uses_loaded_workspace_name(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = os.path.join("workspaces", "Deck One.txt")
        app._pdf_options = PDFOptions(output_file="default.pdf")
        expected_path = os.path.join("workspaces", "Deck One.pdf")

        with patch("UserInterface.os.path.isfile", return_value=True), patch(
            "UserInterface.os.startfile",
            create=True
        ) as startfile:
            app.uxOpenPDF()

        startfile.assert_called_once_with(os.path.abspath(expected_path))

    def test_open_pdf_uses_default_output_path_without_saved_workspace(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = None
        app._pdf_options = PDFOptions(output_file="default.pdf")

        with patch("UserInterface.os.path.isfile", return_value=True), patch(
            "UserInterface.os.startfile",
            create=True
        ) as startfile:
            app.uxOpenPDF()

        startfile.assert_called_once_with(os.path.abspath("default.pdf"))

    def test_open_pdf_reports_missing_file(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = None
        app._pdf_options = PDFOptions(output_file="missing.pdf")

        with patch("UserInterface.os.path.isfile", return_value=False), patch(
            "UserInterface.messagebox.showwarning"
        ) as showwarning, patch(
            "UserInterface.os.startfile",
            create=True
        ) as startfile:
            app.uxOpenPDF()

        showwarning.assert_called_once_with(
            "PDF not found",
            "Export the PDF before opening it."
        )
        startfile.assert_not_called()

    def test_open_pdf_reports_default_viewer_failure(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspace_file = None
        app._pdf_options = PDFOptions(output_file="existing.pdf")

        with patch("UserInterface.os.path.isfile", return_value=True), patch(
            "UserInterface.os.startfile",
            create=True,
            side_effect=OSError("No default viewer")
        ), patch("UserInterface.messagebox.showerror") as showerror:
            app.uxOpenPDF()

        showerror.assert_called_once_with(
            "Could not open PDF",
            "No default viewer"
        )

    def test_custom_card_line_round_trips_metadata_and_paths_with_spaces(self):
        image_path = os.path.join(
            os.getcwd(),
            "custom card images",
            "card front.png"
        )
        line = CustomCards.format_custom_line(
            "Custom Proxy Card",
            "HOMEMADE",
            "07",
            image_path
        )

        self.assertEqual(
            CustomCards.parse_custom_line(line),
            {
                "name": "Custom Proxy Card",
                "set_code": "HOMEMADE",
                "number": "07",
                "image_path": os.path.relpath(image_path),
                "count": 1
            }
        )
        self.assertEqual(
            CustomCards.parse_line(line),
            (1, "Custom Proxy Card", "CUSTOM", os.path.relpath(image_path))
        )

    def test_custom_card_without_set_or_number_uses_only_image_path(self):
        image_path = os.path.join(os.getcwd(), "custom card.png")

        for set_code, number in (
            ("", "07"),
            ("HOMEMADE", ""),
            ("", "")
        ):
            line = CustomCards.format_custom_line(
                "Custom Proxy Card",
                set_code,
                number,
                image_path
            )

            self.assertEqual(
                CustomCards.parse_custom_line(line),
                {
                    "name": "custom card",
                    "set_code": "",
                    "number": "",
                    "image_path": os.path.relpath(image_path),
                    "count": 1
                }
            )

    def test_custom_path_only_line_uses_filename_without_metadata(self):
        image_path = os.path.join(os.getcwd(), "my custom card.png")
        line = CustomCards.format_custom_path_line(image_path)

        self.assertEqual(
            CustomCards.parse_custom_line(line),
            {
                "name": "my custom card",
                "set_code": "",
                "number": "",
                "image_path": os.path.relpath(image_path),
                "count": 1
            }
        )

    def test_custom_card_parser_accepts_unquoted_image_paths(self):
        parsed = CustomCards.parse_custom_line(
            r"CUSTOM: Proxy Pikachu HOMEMADE 07 C:\cards\proxy.png"
        )

        self.assertEqual(parsed["name"], "Proxy Pikachu")
        self.assertEqual(parsed["set_code"], "HOMEMADE")
        self.assertEqual(parsed["number"], "07")
        self.assertEqual(parsed["image_path"], r"C:\cards\proxy.png")

    def test_custom_decklist_collation_merges_duplicates_and_preserves_other_lines(self):
        decklist = (
            "2 Pikachu SVI 25\n"
            "Pokémon\n"
            "3 Pikachu SVI 25\n"
            "1 Mew API:pop5-3\n"
            "2 Mew API:POP5-3"
        )

        self.assertEqual(
            CustomCards.collate_decklist(decklist),
            "5 Pikachu SVI 25\nPokémon\n3 Mew API:pop5-3"
        )

    def test_decklist_collation_removes_headers_without_reclassifying_cards(self):
        decklist = (
            "Pokémon: 2\n"
            "1 Pikachu SVI 25\n"
            "1 Eevee SVI 133\n\n"
            "Trainer: 1\n"
            "1 Potion SVI 188\n\n"
            "Energy: 0\n\n"
            "Pokemon: 3\n"
            "2 Pikachu SVI 25\n"
            "1 Charmander SVI 26\n\n"
            "Trainer: 2\n"
            "2 Potion SVI 188\n\n"
            "Energy: 1\n"
            "1 Lightning Energy SVE 12"
        )

        self.assertEqual(
            CustomCards.collate_decklist(decklist),
            "3 Pikachu SVI 25\n"
            "1 Eevee SVI 133\n"
            "\n"
            "3 Potion SVI 188\n"
            "\n"
            "\n"
            "1 Charmander SVI 26\n"
            "\n"
            "\n"
            "1 Lightning Energy SVE 12"
        )

    def test_decklist_collation_only_merges_exact_standard_cards(self):
        decklist = (
            "1 Pikachu SVI 25\n"
            "2 Pikachu SVI 25\n"
            "1 Pikachu ex SVI 25"
        )

        self.assertEqual(
            CustomCards.collate_decklist(decklist),
            "3 Pikachu SVI 25\n"
            "1 Pikachu ex SVI 25"
        )

    def test_custom_decklist_collation_merges_same_image_path(self):
        image_path = os.path.abspath("same custom image.png")
        decklist = "\n".join((
            CustomCards.format_custom_path_line(image_path),
            CustomCards.format_custom_path_line(image_path)
        ))

        collated = CustomCards.collate_decklist(decklist)

        self.assertEqual(
            collated,
            CustomCards.format_custom_path_line(image_path, count=2)
        )
        self.assertEqual(CustomCards.parse_custom_line(collated)["count"], 2)

    def test_append_custom_cards_to_decklist(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_active = False
        app._decklist_collate_after_id = None
        app._decklist = Mock()
        app._decklist.get.return_value = "1 Pikachu SVI 25"
        app._markDecklistChanged = Mock()

        self.assertTrue(app._appendCustomCards([
            'CUSTOM: Proxy Pikachu HOMEMADE 1 "C:\\cards\\proxy.png"'
        ]))

        app._decklist.delete.assert_called_once_with("1.0", "end")
        app._decklist.insert.assert_called_once_with(
            "1.0",
            '1 Pikachu SVI 25\nCUSTOM: Proxy Pikachu HOMEMADE 1 "C:\\cards\\proxy.png"'
        )
        app._decklist.edit_modified.assert_called_once_with(False)
        app._markDecklistChanged.assert_called_once()

    def test_decklist_edit_schedules_collation_after_typing_pauses(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._collating_decklist = False
        app._decklist_collate_after_id = None
        app._decklist = Mock()
        app._decklist.edit_modified.return_value = True
        app._decklist.get.return_value = "2 Pikachu SVI 25\n3 Pikachu SVI 25"
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._fetched_decklist = None
        app._fetched_decklist_format = None
        app._root = Mock()
        app._root.after.return_value = "collate-timer"
        app._status = Mock()

        app._onDecklistModified()

        app._root.after.assert_called_once_with(
            600,
            app._runScheduledDecklistCollation
        )
        self.assertEqual(app._decklist_collate_after_id, "collate-timer")

    def test_custom_card_uses_local_image_in_pdf_and_preview(self):
        generator = PDFGenerator()
        options = PDFOptions()
        with tempfile.TemporaryDirectory(prefix="custom card images ") as folder:
            image_path = os.path.join(folder, "proxy front.png")
            output_path = os.path.join(folder, "custom proxies.pdf")
            Image.new("RGB", (63, 88), "white").save(image_path)
            line = CustomCards.format_custom_line(
                "Proxy Pikachu",
                "HOMEMADE",
                "07",
                image_path
            )

            image_urls, missing_cards = generator(
                line,
                options,
                output_path
            )

            preview_cards = generator.get_preview_cards(line)
            extension_items = generator.get_border_extension_items(line)
            self.assertEqual(image_urls, [image_path])
            self.assertEqual(missing_cards, [])
            self.assertEqual(preview_cards[0]["name"], "Proxy Pikachu")
            self.assertEqual(preview_cards[0]["set_code"], "HOMEMADE")
            self.assertEqual(preview_cards[0]["number"], "07")
            self.assertEqual(preview_cards[0]["image_url"], image_path)
            self.assertEqual(extension_items[0]["set_code"], "HOMEMADE")
            self.assertEqual(extension_items[0]["number"], "07")
            self.assertGreater(os.path.getsize(output_path), 0)

    def test_workspace_state_detects_changes_since_last_save(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._decklist = Mock()
        app._decklist.get.return_value = ""
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._pdf_options = PDFOptions()
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_selections.return_value = {}
        app._last_saved_workspace_state = app._captureWorkspaceState()

        self.assertFalse(app._workspaceHasUnsavedChanges())

        app._decklist.get.return_value = "1 Pikachu SVI 25"
        self.assertTrue(app._workspaceHasUnsavedChanges())

    def test_clean_exit_does_not_prompt_to_save(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspaceHasUnsavedChanges = Mock(return_value=False)
        root = Mock()

        app.onClose(root)

        root.destroy.assert_called_once_with()

    def test_exit_prompt_can_be_disabled_from_options(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._save_before_exit_var = Mock()
        app._save_before_exit_var.get.return_value = False
        app._workspaceHasUnsavedChanges = Mock(return_value=True)
        app._promptSaveChoice = Mock()
        root = Mock()

        app.onClose(root)

        app._workspaceHasUnsavedChanges.assert_not_called()
        app._promptSaveChoice.assert_not_called()
        root.destroy.assert_called_once_with()

    def test_exit_save_workspace_failure_keeps_application_open(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspaceHasUnsavedChanges = Mock(return_value=True)
        app._promptSaveChoice = Mock(return_value="workspace")
        app.uxSaveWorkspace = Mock(return_value=False)
        root = Mock()

        app.onClose(root)

        root.destroy.assert_not_called()

    def test_exit_save_pdf_waits_for_generation_before_closing(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._workspaceHasUnsavedChanges = Mock(return_value=True)
        app._promptSaveChoice = Mock(return_value="pdf")
        app._generation_active = False
        app.uxSavePDFAs = Mock(
            side_effect=lambda: setattr(app, "_generation_active", True)
        )
        root = Mock()

        app.onClose(root)

        self.assertTrue(app._close_after_pdf_save)
        root.destroy.assert_not_called()

    def test_exit_closes_after_pdf_generation_succeeds(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_progress = queue.Queue()
        app._generation_results = queue.Queue()
        app._generation_results.put((
            "1 Pikachu SVI 25",
            proxies.LIMITLESS_FORMAT,
            [],
            [],
            None,
            "output.pdf",
            False
        ))
        app._generation_active = True
        app._new_workspace_after_pdf = False
        app._close_after_pdf_save = True
        app._generation_progress_bar = Mock()
        app._fetch_images_button = Mock()
        app._generate_preview_button = Mock()
        app._export_pdf_button = Mock()
        app._open_pdf_button = Mock()
        app._decklist = Mock()
        app._decklist_format_combobox = Mock()
        app._import_decklist_button = Mock()
        app._add_card_button = Mock()
        app._add_custom_cards_button = Mock()
        app._pdf_generator = Mock()
        app._pdf_generator.get_preview_cards.return_value = []
        app._root = Mock()
        app._status = Mock()

        app._pollGenerationResults()

        app._root.destroy.assert_called_once_with()
        self.assertFalse(app._close_after_pdf_save)

    def test_new_workspace_restores_defaults_and_clears_preview_state(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_active = False
        app._card_search_popup = None
        app._custom_card_popup = None
        app._decklist_collate_after_id = None
        app._border_extension_window = None
        app._advanced_options_window = None
        app._root = Mock()
        app._decklist = Mock()
        app._decklist.get.return_value = ""
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._pdf_options = PDFOptions(cards_per_page=6)
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_selections.return_value = {}
        app._pdf_generator.clear_border_extension_overrides.return_value = None
        app._setPDFOptionVariables = Mock()
        app._workspace_file = "old-workspace.txt"
        app._new_workspace_after_pdf = True
        app._fetched_decklist = "1 Pikachu SVI 25"
        app._fetched_decklist_format = proxies.PTCGO_FORMAT
        app._preview_zoom = 2.0
        app._preview_zoom_label_var = Mock()
        app._preview_render_cache = OrderedDict({"old-page": object()})
        app._preview_cards = [{"name": "Pikachu"}]
        app._preview_page = 1
        app._clearPreview = Mock()
        app._status = Mock()

        self.assertTrue(app._resetWorkspaceToDefaults())

        app._decklist.delete.assert_called_once_with("1.0", "end")
        app._decklist.insert.assert_called_once_with("1.0", "")
        app._decklist.edit_modified.assert_called_once_with(False)
        app._decklist_format.set.assert_called_once_with(proxies.LIMITLESS_FORMAT)
        self.assertEqual(
            Workspace.serialize_pdf_options(app._pdf_options),
            Workspace.serialize_pdf_options(PDFOptions())
        )
        app._pdf_generator.clear_border_extension_overrides.assert_called_once_with()
        self.assertIsNone(app._workspace_file)
        app._root.title.assert_called_once_with("ProxyPrintGUI")
        self.assertFalse(app._new_workspace_after_pdf)
        self.assertIsNone(app._fetched_decklist)
        self.assertEqual(app._preview_zoom, 1.0)
        self.assertEqual(app._preview_render_cache, {})
        self.assertEqual(app._preview_cards, [])
        app._clearPreview.assert_called_once_with()
        app._status.set.assert_called_once_with("New workspace created.")

    def test_new_workspace_detects_non_default_pdf_options(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._decklist = Mock()
        app._decklist.get.return_value = ""
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._pdf_options = PDFOptions()
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_items.return_value = []

        self.assertFalse(app._workspaceIsModifiedFromDefaults())

        app._pdf_options = PDFOptions(cards_per_page=6)
        self.assertTrue(app._workspaceIsModifiedFromDefaults())

    def test_new_workspace_save_both_waits_for_pdf_generation(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_active = False
        app._new_workspace_after_pdf = False
        app.uxSaveWorkspace = Mock(return_value=True)
        app.uxSavePDFAs = Mock(
            side_effect=lambda: setattr(app, "_generation_active", True)
        )
        app._resetWorkspaceToDefaults = Mock()

        app._handleNewWorkspaceSaveChoice("both")

        app.uxSaveWorkspace.assert_called_once_with()
        app.uxSavePDFAs.assert_called_once_with()
        self.assertTrue(app._new_workspace_after_pdf)
        app._resetWorkspaceToDefaults.assert_not_called()

    def test_new_workspace_resets_after_successful_pdf_generation(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._generation_progress = queue.Queue()
        app._generation_results = queue.Queue()
        app._generation_results.put((
            "1 Pikachu SVI 25",
            proxies.LIMITLESS_FORMAT,
            [],
            [],
            None,
            "output.pdf",
            False
        ))
        app._generation_active = True
        app._new_workspace_after_pdf = True
        app._generation_progress_bar = Mock()
        app._fetch_images_button = Mock()
        app._generate_preview_button = Mock()
        app._export_pdf_button = Mock()
        app._open_pdf_button = Mock()
        app._decklist = Mock()
        app._decklist_format_combobox = Mock()
        app._import_decklist_button = Mock()
        app._add_card_button = Mock()
        app._add_custom_cards_button = Mock()
        app._pdf_generator = Mock()
        app._pdf_generator.get_preview_cards.return_value = []
        app._resetWorkspaceToDefaults = Mock()
        app._status = Mock()

        app._pollGenerationResults()

        app._resetWorkspaceToDefaults.assert_called_once_with()
        self.assertFalse(app._new_workspace_after_pdf)

    def test_card_search_selection_is_staged_until_add_cards(self):
        app = self._create_card_selection_app(proxies.PTCGO_FORMAT)
        popup = Mock()
        app._root = Mock()
        app._card_search_popup = popup
        app._card_search_after_id = None
        app._card_search_hover_window = None
        card = {
            "id": "swsh9tg-TG01",
            "name": "Trainer Gallery card",
            "number": "TG01",
            "set": {"id": "swsh9tg"}
        }
        set_record = {
            "limitless_id": None,
            "name": "Brilliant Stars Trainer Gallery",
            "api_set_ids": ["swsh9tg"],
            "ptcgo_code_by_api_id": {}
        }

        app._selectCardForDecklist(card, set_record)

        app._decklist.delete.assert_not_called()
        app._decklist.insert.assert_not_called()
        self.assertIn(
            "1x Trainer Gallery card | Brilliant Stars Trainer Gallery (API ID) | TG01 [API ID: swsh9tg-TG01]",
            app._card_search_selection_text.insert.call_args.args[1]
        )

        app._commitCardSearchSelection(popup)

        app._decklist.insert.assert_called_once_with(
            "1.0",
            "1 Trainer Gallery card API:swsh9tg-TG01"
        )
        popup.destroy.assert_called_once()

    def test_closing_card_search_discards_staged_cards(self):
        app = self._create_card_selection_app(proxies.PTCGO_FORMAT)
        popup = Mock()
        app._root = Mock()
        app._card_search_popup = popup
        app._card_search_after_id = None
        app._card_search_hover_window = None

        app._selectCardForDecklist(
            {
                "id": "swsh9tg-TG01",
                "name": "Trainer Gallery card",
                "number": "TG01",
                "set": {"id": "swsh9tg"}
            },
            {
                "limitless_id": None,
                "name": "Brilliant Stars Trainer Gallery",
                "api_set_ids": ["swsh9tg"],
                "ptcgo_code_by_api_id": {}
            }
        )
        app._closeCardSearch(popup)

        app._decklist.delete.assert_not_called()
        app._decklist.insert.assert_not_called()
        self.assertEqual(app._card_search_selected_cards, {})
        popup.destroy.assert_called_once()

    def test_card_search_selection_uses_ptcgo_code_without_limitless_id(self):
        app = self._create_card_selection_app(proxies.PTCGO_FORMAT)
        card = {
            "id": "swsh9tg-TG01",
            "name": "Trainer Gallery card",
            "number": "TG01",
            "set": {"id": "swsh9tg"}
        }
        set_record = {
            "limitless_id": None,
            "name": "Brilliant Stars Trainer Gallery",
            "api_set_ids": ["swsh9tg"],
            "ptcgo_code_by_api_id": {"swsh9tg": "BRS"}
        }

        app._selectCardForDecklist(card, set_record)

        app._decklist.delete.assert_not_called()
        self.assertIn(
            "1x Trainer Gallery card | Brilliant Stars Trainer Gallery (BRS) | TG01",
            app._card_search_selection_text.insert.call_args.args[1]
        )

    def test_card_search_uses_api_id_when_collector_number_is_not_parseable(self):
        app = self._create_card_selection_app(proxies.PTCGO_FORMAT)
        card = {
            "id": "swsh9tg-1",
            "name": "Trainer Gallery card",
            "number": "1/2",
            "set": {"id": "swsh9tg"}
        }
        set_record = {
            "limitless_id": None,
            "name": "Brilliant Stars Trainer Gallery",
            "api_set_ids": ["swsh9tg"],
            "ptcgo_code_by_api_id": {"swsh9tg": "BRS"}
        }

        app._selectCardForDecklist(card, set_record)

        selected = next(iter(app._card_search_selected_cards.values()))
        self.assertEqual(selected["set_code"], "API")
        self.assertEqual(selected["number"], "swsh9tg-1")
        self.assertIn(
            "1x Trainer Gallery card | Brilliant Stars Trainer Gallery (API ID) | 1/2 [API ID: swsh9tg-1]",
            app._card_search_selection_text.insert.call_args.args[1]
        )

    def test_selecting_same_card_twice_updates_pending_count(self):
        app = self._create_card_selection_app(proxies.PTCGO_FORMAT)
        card = {
            "id": "swsh9tg-TG01",
            "name": "Trainer Gallery card",
            "number": "TG01",
            "set": {"id": "swsh9tg"}
        }
        set_record = {
            "limitless_id": None,
            "name": "Brilliant Stars Trainer Gallery",
            "api_set_ids": ["swsh9tg"],
            "ptcgo_code_by_api_id": {"swsh9tg": "BRS"}
        }

        app._selectCardForDecklist(card, set_record)
        app._selectCardForDecklist(card, set_record)

        self.assertEqual(len(app._card_search_selected_cards), 1)
        self.assertEqual(
            next(iter(app._card_search_selected_cards.values()))["count"],
            2
        )
        self.assertIn(
            "2x Trainer Gallery card | Brilliant Stars Trainer Gallery (BRS) | TG01",
            app._card_search_selection_text.insert.call_args.args[1]
        )

    def test_corner_extension_menu_lists_cards_without_downloaded_images(self):
        decklist = "1 Uxie LA 43"
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._generation_active = False
        app._decklist = Mock()
        app._decklist.get.return_value = decklist
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._fetched_decklist = None
        app._fetched_decklist_format = None
        app._border_extension_window = None
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_items.return_value = [{
            "name": "Uxie",
            "set_code": "LA",
            "number": "43",
            "card_key": (proxies.LIMITLESS_FORMAT, "LA", "43"),
            "count": 1,
            "image_url": None,
            "detected": False,
            "enabled": False
        }]
        app._preview_cards = []
        app._status = Mock()
        popup = Mock()
        card_canvas = Mock()
        card_canvas.create_window.return_value = "embedded-list"
        card_canvas.winfo_width.return_value = 320
        card_canvas.bbox.return_value = (0, 0, 320, 100)
        auto_filter_var = Mock()
        auto_filter_var.get.return_value = False
        selection_var = Mock()
        selection_var.get.return_value = True
        buttons = []

        def create_button(*args, **kwargs):
            button = Mock()
            buttons.append((button, kwargs))
            return button

        with patch("UserInterface.tk.Toplevel", return_value=popup), patch(
            "UserInterface.tk.Canvas",
            return_value=card_canvas
        ), patch(
            "UserInterface.tk.BooleanVar",
            side_effect=[auto_filter_var, selection_var]
        ), patch(
            "UserInterface.ttk.Label"
        ), patch("UserInterface.ttk.Frame"), patch(
            "UserInterface.ttk.Scrollbar"
        ), patch("UserInterface.ttk.Checkbutton") as checkbutton, patch(
            "UserInterface.ttk.Button",
            side_effect=create_button
        ):
            app.uxSelectBorderExtensions()
            buttons[0][1]["command"]()

        card_checkbutton = next(
            call.kwargs for call in checkbutton.call_args_list
            if "Uxie" in call.kwargs.get("text", "")
        )
        self.assertEqual(card_checkbutton["state"], "normal")
        self.assertIn(
            "Show only auto-flagged cards",
            checkbutton.call_args_list[0].kwargs["text"]
        )
        app._pdf_generator.set_border_extension_overrides.assert_called_once_with({
            (proxies.LIMITLESS_FORMAT, "LA", "43"): True
        })
        resize_callback = next(
            call.args[1]
            for call in card_canvas.bind.call_args_list
            if call.args[0] == "<Configure>"
        )
        resize_callback(SimpleNamespace(width=420))
        card_canvas.itemconfigure.assert_any_call("embedded-list", width=420)

    def test_corner_extension_menu_applies_selected_cards(self):
        decklist = "1 Uxie LA 43"
        image_url = "https://example.test/uxie.png"
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._generation_active = False
        app._decklist = Mock()
        app._decklist.get.return_value = decklist
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._fetched_decklist = decklist
        app._fetched_decklist_format = proxies.LIMITLESS_FORMAT
        app._border_extension_window = None
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_items.return_value = [{
            "name": "Uxie",
            "set_code": "LA",
            "number": "43",
            "card_key": (proxies.LIMITLESS_FORMAT, "LA", "43"),
            "count": 1,
            "image_url": image_url,
            "detected": True,
            "enabled": True
        }]
        app._preview_cards = []
        app._status = Mock()
        popup = Mock()
        buttons = []
        auto_filter_var = Mock()
        auto_filter_var.get.return_value = False
        selection_var = Mock()
        selection_var.get.return_value = True

        def create_button(*args, **kwargs):
            button = Mock()
            buttons.append((button, kwargs))
            return button

        with patch("UserInterface.tk.Toplevel", return_value=popup), patch(
            "UserInterface.tk.Canvas"
        ), patch(
            "UserInterface.tk.BooleanVar",
            side_effect=[auto_filter_var, selection_var]
        ), patch(
            "UserInterface.ttk.Label"
        ), patch("UserInterface.ttk.Frame"), patch(
            "UserInterface.ttk.Scrollbar"
        ), patch("UserInterface.ttk.Checkbutton") as checkbutton, patch(
            "UserInterface.ttk.Button",
            side_effect=create_button
        ):
            app.uxSelectBorderExtensions()
            buttons[0][1]["command"]()

        card_checkbutton = next(
            call.kwargs for call in checkbutton.call_args_list
            if "Uxie" in call.kwargs.get("text", "")
        )
        self.assertEqual(card_checkbutton["state"], "normal")
        self.assertIn("(auto-detected)", card_checkbutton["text"])
        app._pdf_generator.set_border_extension_overrides.assert_called_once_with({
            (proxies.LIMITLESS_FORMAT, "LA", "43"): True
        })
        app._status.set.assert_called_once_with(
            "Card corner selections saved; fetch images or generate a preview to apply them."
        )
        popup.destroy.assert_called_once()

    def test_corner_extension_filter_shows_only_auto_flagged_cards(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._generation_active = False
        app._decklist = Mock()
        app._decklist.get.return_value = "1 Uxie LA 43\n1 Pikachu SVI 25"
        app._decklist_format = Mock()
        app._decklist_format.get.return_value = proxies.LIMITLESS_FORMAT
        app._border_extension_window = None
        app._pdf_generator = Mock()
        app._pdf_generator.get_border_extension_items.return_value = [
            {
                "name": "Uxie",
                "set_code": "LA",
                "number": "43",
                "card_key": (proxies.LIMITLESS_FORMAT, "LA", "43"),
                "count": 1,
                "image_url": "https://example.test/uxie.png",
                "detected": True,
                "enabled": True
            },
            {
                "name": "Pikachu",
                "set_code": "SVI",
                "number": "25",
                "card_key": (proxies.LIMITLESS_FORMAT, "SVI", "25"),
                "count": 1,
                "image_url": "https://example.test/pikachu.png",
                "detected": False,
                "enabled": False
            }
        ]
        popup = Mock()
        card_canvas = Mock()
        card_canvas.create_window.return_value = "embedded-list"
        card_canvas.winfo_width.return_value = 320
        card_canvas.bbox.return_value = (0, 0, 320, 100)
        auto_filter_var = Mock()
        auto_filter_var.get.return_value = False
        selection_vars = [Mock(), Mock()]
        checkbutton_calls = []

        def create_checkbutton(*args, **kwargs):
            checkbutton = Mock()
            checkbutton_calls.append((args, kwargs))
            return checkbutton

        with patch("UserInterface.tk.Toplevel", return_value=popup), patch(
            "UserInterface.tk.Canvas",
            return_value=card_canvas
        ), patch(
            "UserInterface.tk.BooleanVar",
            side_effect=[auto_filter_var] + selection_vars
        ), patch(
            "UserInterface.ttk.Label"
        ), patch("UserInterface.ttk.Frame"), patch(
            "UserInterface.ttk.Scrollbar"
        ), patch(
            "UserInterface.ttk.Checkbutton",
            side_effect=create_checkbutton
        ) as checkbutton:
            app.uxSelectBorderExtensions()
            auto_filter_var.get.return_value = True
            checkbutton.call_args_list[0].kwargs["command"]()

        self.assertIn("Pikachu", checkbutton.call_args_list[2].kwargs["text"])
        self.assertEqual(len(checkbutton_calls), 4)
        self.assertIn("Uxie", checkbutton_calls[-1][1]["text"])
        self.assertNotIn("Pikachu", checkbutton_calls[-1][1]["text"])

    def test_default_layout_fits_nine_portrait_and_eight_landscape(self):
        portrait_options = PDFOptions()
        landscape_options = PDFOptions(orientation="landscape")

        self.assertEqual(PDFGenerator.get_page_layout(portrait_options), (3, 3, 9, 9))
        self.assertEqual(PDFGenerator.get_page_layout(landscape_options), (4, 2, 8, 8))

    def test_autofit_preserves_card_size_and_maximizes_margins(self):
        for orientation, expected_layout in (
            ("portrait", (3, 3, 9, 9)),
            ("landscape", (4, 2, 8, 8))
        ):
            options = PDFOptions(
                orientation=orientation,
                cards_per_page=1,
                autofit=True
            )

            self.assertEqual(
                PDFGenerator.get_page_layout(options),
                expected_layout
            )
            (
                card_width,
                card_height,
                horizontal_spacing,
                vertical_spacing,
                left,
                right,
                top,
                bottom
            ) = PDFGenerator.get_effective_geometry(options)
            columns, rows, _, _ = expected_layout
            expected_horizontal_margin = (
                options.page_width
                - columns * options.card_width
                - (columns - 1) * 0.125 * 72
            ) / 2
            expected_vertical_margin = (
                options.page_height
                - rows * options.card_height
                - (rows - 1) * 0.125 * 72
            ) / 2

            self.assertEqual(card_width, options.card_width)
            self.assertEqual(card_height, options.card_height)
            self.assertAlmostEqual(horizontal_spacing, 0.125 * 72)
            self.assertAlmostEqual(vertical_spacing, 0.125 * 72)
            self.assertAlmostEqual(left, expected_horizontal_margin)
            self.assertAlmostEqual(right, expected_horizontal_margin)
            self.assertAlmostEqual(top, expected_vertical_margin)
            self.assertAlmostEqual(bottom, expected_vertical_margin)
            self.assertAlmostEqual(
                left + columns * card_width + (columns - 1) * horizontal_spacing + right,
                options.page_width
            )
            self.assertAlmostEqual(
                top + rows * card_height + (rows - 1) * vertical_spacing + bottom,
                options.page_height
            )

    def test_autofit_uses_maximum_capacity_for_card_size_and_orientation(self):
        portrait_options = PDFOptions(
            card_width=72,
            card_height=72,
            autofit=True
        )
        landscape_options = PDFOptions(
            card_width=72,
            card_height=72,
            orientation="landscape",
            autofit=True
        )

        self.assertEqual(
            PDFGenerator.get_page_layout(portrait_options),
            (7, 9, 63, 63)
        )
        self.assertEqual(
            PDFGenerator.get_page_layout(landscape_options),
            (9, 7, 63, 63)
        )

    def test_autofit_populates_and_locks_computed_layout_controls(self):
        class Variable:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._autofit_var = Variable(True)
        app._cards_per_page_var = Variable("1")
        app._horizontal_spacing_var = Variable("0.00")
        app._vertical_spacing_var = Variable("0.00")
        app._left_margin_var = Variable("0.00")
        app._right_margin_var = Variable("0.00")
        app._top_margin_var = Variable("0.00")
        app._bottom_margin_var = Variable("0.00")
        app._margin_var = Variable("0.00")
        app._main_autofit_controls = [Mock()]
        app._advanced_autofit_controls = [Mock()]
        app._cards_per_page_spinbox = Mock()
        app._page_capacity_status = Mock()
        app._pdf_generator = PDFGenerator()
        app._buildPDFOptionsFromControls = lambda: PDFOptions(
            card_width=72,
            card_height=72,
            cards_per_page=int(app._cards_per_page_var.get()),
            autofit=app._autofit_var.get()
        )

        app._refreshPageCapacity()

        self.assertEqual(app._cards_per_page_var.get(), "63")
        self.assertEqual(app._horizontal_spacing_var.get(), "0.125")
        self.assertEqual(app._vertical_spacing_var.get(), "0.125")
        self.assertEqual(app._left_margin_var.get(), "0.375")
        self.assertEqual(app._right_margin_var.get(), "0.375")
        self.assertEqual(app._top_margin_var.get(), "0.500")
        self.assertEqual(app._bottom_margin_var.get(), "0.500")
        app._cards_per_page_spinbox.configure.assert_called_with(to=63)
        app._main_autofit_controls[0].configure.assert_called_with(
            state="disabled"
        )
        app._advanced_autofit_controls[0].configure.assert_called_with(
            state="disabled"
        )

        app._autofit_var.set(False)
        app._refreshPageCapacity()

        app._main_autofit_controls[0].configure.assert_called_with(
            state="normal"
        )
        app._advanced_autofit_controls[0].configure.assert_called_with(
            state="normal"
        )

    def test_page_layout_caps_requested_cards_to_physical_capacity(self):
        options = PDFOptions(cards_per_page=12)

        self.assertEqual(PDFGenerator.get_page_layout(options), (3, 3, 9, 9))
        self.assertEqual(PDFGenerator.get_page_count(13, options), 2)

    def test_page_layout_rejects_cards_that_do_not_fit(self):
        options = PDFOptions(card_width=10 * 72)

        with self.assertRaisesRegex(ValueError, "cannot fit"):
            PDFGenerator.get_page_layout(options)

    def test_autofit_does_not_shrink_cards_that_cannot_fit(self):
        options = PDFOptions(card_width=10 * 72, autofit=True)

        with self.assertRaisesRegex(ValueError, "cannot fit"):
            PDFGenerator.get_page_layout(options)

    def test_page_layout_uses_each_margin_independently(self):
        options = PDFOptions(
            card_width=2 * 72,
            card_height=3 * 72,
            left_margin=1 * 72,
            right_margin=2 * 72,
            top_margin=3 * 72,
            bottom_margin=4 * 72,
            horizontal_spacing=0,
            vertical_spacing=0
        )

        self.assertEqual(PDFGenerator.get_page_layout(options), (2, 1, 2, 2))

    def test_api_key_configuration_uses_environment_by_default(self):
        with patch.dict(os.environ, {"API_KEY": "test-key", "POKEMONTCG_IO_API_KEY": ""}), \
                patch.object(CardSearch.proxies.RestClient, "configure") as configure:
            self.assertTrue(CardSearch.proxies.configure_api_key())

        configure.assert_called_once_with("test-key")

    def test_api_key_menu_is_nested_under_options(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._save_before_exit_var = Mock()
        app._recent_workspaces = []
        app.uxNewWorkspace = Mock()
        app.uxSaveWorkspace = Mock()
        app.uxSaveWorkspaceAs = Mock()
        menus = [Mock() for _ in range(6)]
        with patch("UserInterface.tk.Menu", side_effect=menus), patch.object(
            proxies,
            "has_api_key",
            return_value=False
        ):
            app.uxFileMenu()

        options_menu = menus[3]
        file_commands = {
            call.kwargs["label"]: call.kwargs
            for call in menus[1].add_command.call_args_list
        }
        self.assertEqual(
            file_commands["New Workspace"]["accelerator"],
            "Ctrl+N"
        )
        self.assertEqual(
            file_commands["Save Workspace"]["accelerator"],
            "Ctrl+S"
        )
        self.assertEqual(
            file_commands["Save Workspace As..."]["accelerator"],
            "Ctrl+Shift+S"
        )
        shortcuts = {
            menu_call.args[0]: menu_call.args[1]
            for menu_call in app._root.bind_all.call_args_list
        }
        self.assertEqual(shortcuts["<Return>"].__name__, "_handleReturnKey")
        for sequence, command in (
            ("<Control-n>", app.uxNewWorkspace),
            ("<Control-s>", app.uxSaveWorkspace),
            ("<Control-Shift-S>", app.uxSaveWorkspaceAs)
        ):
            self.assertEqual(shortcuts[sequence](None), "break")
            command.assert_called_once_with()
        self.assertEqual(
            [
                call.kwargs["label"]
                for call in menus[1].add_checkbutton.call_args_list
            ],
            ["Save Before Exit"]
        )
        self.assertEqual(
            [menu_call[0] for menu_call in menus[1].method_calls[-2:]],
            ["add_checkbutton", "add_command"]
        )
        self.assertEqual(
            menus[1].method_calls[-1].kwargs["label"],
            "Exit"
        )
        self.assertEqual(
            [
                call.kwargs["label"]
                for call in options_menu.add_command.call_args_list
            ],
            [
                "Advanced PDF Options",
                "Reset PDF Options",
                "Select Cards for Corner Extension..."
            ]
        )
        self.assertIn(
            ("Load Recent Workspace", menus[2]),
            [
                (call.kwargs["label"], call.kwargs["menu"])
                for call in menus[1].add_cascade.call_args_list
            ]
        )
        self.assertIn(
            ("API Key", menus[4]),
            [
                (call.kwargs["label"], call.kwargs["menu"])
                for call in options_menu.add_cascade.call_args_list
            ]
        )
        self.assertEqual(
            [
                call.kwargs["label"]
                for call in menus[0].add_cascade.call_args_list
            ],
            ["File", "Options", "Help"]
        )

    def test_recent_workspaces_are_deduplicated_and_limited_to_three(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        with tempfile.TemporaryDirectory() as directory:
            recent_file = os.path.join(directory, "recent.json")
            with patch.object(app, "_recentWorkspacesFile", return_value=recent_file):
                paths = [
                    os.path.join(directory, "one.txt"),
                    os.path.join(directory, "two.txt"),
                    os.path.join(directory, "three.txt"),
                    os.path.join(directory, "four.txt"),
                ]
                for path in paths:
                    app._recordRecentWorkspace(path)
                app._recordRecentWorkspace(paths[2])

                with open(recent_file, "r", encoding="utf-8") as file:
                    persisted_paths = json.load(file)
                app._recent_workspace_menu = Mock()
                app._loadWorkspace = Mock()
                app._refreshRecentWorkspaceMenu()
                first_recent_command = (
                    app._recent_workspace_menu.add_command.call_args_list[0]
                    .kwargs["command"]
                )
                first_recent_command()

        self.assertEqual(
            persisted_paths,
            [
                Workspace.relative_path(paths[2]),
                Workspace.relative_path(paths[3]),
                Workspace.relative_path(paths[1])
            ]
        )
        app._loadWorkspace.assert_called_once_with(
            Workspace.relative_path(paths[2])
        )

    def test_enter_generates_preview_but_preserves_decklist_newlines(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._root.winfo_toplevel.return_value = app._root
        app._decklist = Mock()
        app._page_number_spinbox = Mock()
        app.uxGeneratePreview = Mock()

        self.assertEqual(
            app._handleReturnKey(SimpleNamespace(widget=app._root)),
            "break"
        )
        app.uxGeneratePreview.assert_called_once_with()
        self.assertIsNone(
            app._handleReturnKey(SimpleNamespace(widget=app._decklist))
        )
        app.uxGeneratePreview.assert_called_once_with()

    def test_enter_invokes_default_popup_button(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        popup = Mock()
        button = Mock()
        app._bindEnterToButton(popup, button)

        handler = popup.bind.call_args.args[1]
        self.assertEqual(handler(SimpleNamespace(widget=Mock())), "break")
        button.invoke.assert_called_once_with()

    def test_workspace_round_trips_decklist_and_pdf_options_as_text(self):
        options = PDFOptions(
            cards_per_page=6,
            paper=Workspace.PaperSizes.A4.value,
            left_margin=11,
            right_margin=12,
            top_margin=13,
            bottom_margin=14,
            horizontal_spacing=15,
            vertical_spacing=16,
            card_width=180,
            card_height=252,
            orientation="landscape",
            saturation=1.2,
            brightness=0.9,
            contrast=1.1,
            red=0.8,
            green=1.3,
            blue=1.4,
            cardBacks=True,
            cardBackText="back",
            proxyText="proxy",
            TargetDPI=300,
            print_proxy_text=True,
            card_back_file="back.png",
            autofit=True,
            proxy_text_bold=True,
            proxy_text_italic=True,
            proxy_text_color="#123ABC",
            proxy_text_font_size=14,
            proxy_text_justification="center",
            card_back_text_bold=True,
            card_back_text_italic=False,
            card_back_text_color="#FEDCBA",
            card_back_text_font_size=11,
            card_back_text_justification="right",
            card_back_flip_edge="short"
        )
        manifest = {
            "version": Workspace.WORKSPACE_VERSION,
            "decklist": "1 Pikachu SVI 25",
            "decklist_format": proxies.LIMITLESS_FORMAT,
            "pdf_options": Workspace.serialize_pdf_options(options),
            "border_extension_selections": [{
                "decklist_format": proxies.LIMITLESS_FORMAT,
                "set_code": "svi",
                "number": "25",
                "enabled": False
            }]
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "test.txt")
            Workspace.write_workspace(path, manifest)
            with open(path, "r", encoding="utf-8") as workspace_file:
                contents = workspace_file.read()
            loaded_manifest = Workspace.read_workspace(path)

        loaded_options = Workspace.deserialize_pdf_options(
            loaded_manifest["pdf_options"]
        )
        self.assertTrue(contents.lstrip().startswith("{"))
        self.assertNotIn("cached_images", contents)
        self.assertEqual(loaded_manifest["decklist"], manifest["decklist"])
        self.assertEqual(loaded_manifest["decklist_format"], proxies.LIMITLESS_FORMAT)
        self.assertEqual(
            Workspace.deserialize_border_extension_selections(
                loaded_manifest["border_extension_selections"]
            ),
            {(proxies.LIMITLESS_FORMAT, "SVI", "25"): False}
        )
        self.assertEqual(loaded_options.paper.name, "A4")
        self.assertEqual(loaded_options.orientation, "landscape")
        self.assertEqual(loaded_options.cards_per_page, 6)
        self.assertEqual(loaded_options.target_dpi, 300)
        self.assertEqual(loaded_options.card_width, 180)
        self.assertEqual(loaded_options.card_height, 252)
        self.assertEqual(loaded_options.saturation, 1.2)
        self.assertEqual(loaded_options.brightness, 0.9)
        self.assertEqual(loaded_options.contrast, 1.1)
        self.assertEqual((loaded_options.red, loaded_options.green, loaded_options.blue), (0.8, 1.3, 1.4))
        self.assertTrue(loaded_options.autofit)
        self.assertTrue(loaded_options.card_backs)
        self.assertTrue(loaded_options.print_proxy_text)
        self.assertEqual(loaded_options.proxy_text, "proxy")
        self.assertEqual(loaded_options.card_back_text, "back")
        self.assertEqual(loaded_options.card_back_file, "back.png")
        self.assertTrue(loaded_options.proxy_text_bold)
        self.assertTrue(loaded_options.proxy_text_italic)
        self.assertEqual(loaded_options.proxy_text_color, "#123ABC")
        self.assertEqual(loaded_options.proxy_text_font_size, 14)
        self.assertEqual(loaded_options.proxy_text_justification, "center")
        self.assertTrue(loaded_options.card_back_text_bold)
        self.assertFalse(loaded_options.card_back_text_italic)
        self.assertEqual(loaded_options.card_back_text_color, "#FEDCBA")
        self.assertEqual(loaded_options.card_back_text_font_size, 11)
        self.assertEqual(loaded_options.card_back_text_justification, "right")
        self.assertEqual(loaded_options.card_back_flip_edge, "short")

    def test_workspace_without_identifier_styles_uses_style_defaults(self):
        data = Workspace.serialize_pdf_options(PDFOptions())
        for key in (
            "proxy_text_bold",
            "proxy_text_italic",
            "proxy_text_color",
            "proxy_text_font_size",
            "proxy_text_justification",
            "card_back_text_bold",
            "card_back_text_italic",
            "card_back_text_color",
            "card_back_text_font_size",
            "card_back_text_justification",
            "card_back_flip_edge"
        ):
            data.pop(key)

        options = Workspace.deserialize_pdf_options(data)

        self.assertFalse(options.proxy_text_bold)
        self.assertFalse(options.proxy_text_italic)
        self.assertEqual(options.proxy_text_color, "#000000")
        self.assertEqual(options.proxy_text_font_size, 8)
        self.assertEqual(options.proxy_text_justification, "left")
        self.assertFalse(options.card_back_text_bold)
        self.assertFalse(options.card_back_text_italic)
        self.assertEqual(options.card_back_text_color, "#000000")
        self.assertEqual(options.card_back_text_font_size, 8)
        self.assertEqual(options.card_back_text_justification, "left")
        self.assertEqual(options.card_back_flip_edge, "long")

    def test_callable_generates_pdf_from_cached_decklist_images(self):
        image_url = "https://example.test/card.png"
        image_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            1,
            image_url
        )
        options = PDFOptions(cards_per_page=1)
        generator = PDFGenerator()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_file = os.path.join(temp_dir, "proxies.pdf")
            back_file = os.path.join(temp_dir, "back.png")
            Image.new("RGB", (63, 88), "white").save(back_file)
            with patch(
                "PDFGenerator.proxies.build_decklist_image_list",
                return_value=([], [], [image_record])
            ) as build_image_list, patch(
                "PDFGenerator.proxies.get_image",
                return_value=Image.new("RGB", (63, 88), "white")
            ):
                image_urls, missing_cards = generator("1 Pikachu SVI 25", options)
                generator(
                    "1 Pikachu SVI 25",
                    PDFOptions(
                        cards_per_page=1,
                        orientation="landscape",
                        print_proxy_text=True,
                        proxyText="PRINTED PROXY",
                        proxy_text_bold=True,
                        proxy_text_italic=True,
                        proxy_text_color="#123ABC",
                        proxy_text_justification="right",
                        cardBacks=True,
                        cardBackText="PRINTED BACK",
                        card_back_file=back_file,
                        card_back_text_bold=True,
                        card_back_text_italic=True,
                        card_back_text_color="#FF8800",
                        card_back_text_font_size=10,
                        card_back_text_justification="center"
                    ),
                    output_file
                )
            with open(output_file, "rb") as pdf_file:
                pdf_signature = pdf_file.read(4)

        self.assertEqual(image_urls, [image_url])
        self.assertEqual(missing_cards, [])
        self.assertEqual(build_image_list.call_count, 1)
        self.assertTrue(pdf_signature.startswith(b"%PDF"))

    def test_proxy_identifier_starts_at_card_midpoint_and_fits_right_side(self):
        image_url = "https://example.test/card.png"
        identifier = "PROXY-IDENTIFIER-THAT-MUST-FIT-ON-THE-BOTTOM-RIGHT"
        options = PDFOptions(
            cards_per_page=1,
            left_margin=18,
            right_margin=18,
            top_margin=18,
            bottom_margin=18,
            card_width=180,
            card_height=252,
            print_proxy_text=True,
            proxyText=identifier,
            proxy_text_bold=True,
            proxy_text_italic=True,
            proxy_text_color="#123ABC",
            proxy_text_font_size=18,
            proxy_text_justification="right"
        )
        pdf = Mock()

        with tempfile.TemporaryDirectory() as temp_dir:
            output_file = os.path.join(temp_dir, "proxies.pdf")
            with patch("PDFGenerator.canvas.Canvas", return_value=pdf), patch(
                "PDFGenerator.ImageReader",
                side_effect=lambda image: image
            ), patch.object(
                PDFGenerator,
                "get_print_image",
                return_value=Image.new("RGB", (63, 88), "white")
            ):
                PDFGenerator._create_pdf([image_url], output_file, options)

        x, y, drawn_text = pdf.drawString.call_args.args
        font_name, font_size = pdf.setFont.call_args.args
        available_width = options.card_width / 2 - max(
            2,
            options.card_width * 0.02
        )
        expected_x = (
            options.left_margin
            + options.card_width / 2
            + available_width
            - stringWidth(drawn_text, font_name, font_size)
        )
        card_y = options.page_height - options.top_margin - options.card_height

        self.assertEqual(drawn_text, identifier)
        self.assertEqual(x, expected_x)
        self.assertEqual(y, card_y + max(2, options.card_height * 0.01))
        self.assertEqual(font_name, "Helvetica-BoldOblique")
        self.assertLess(font_size, 18)
        self.assertLessEqual(
            stringWidth(drawn_text, font_name, font_size),
            available_width
        )
        fill_color = pdf.setFillColor.call_args.args[0]
        self.assertEqual(
            (fill_color.red, fill_color.green, fill_color.blue),
            (
                colors.HexColor("#123ABC").red,
                colors.HexColor("#123ABC").green,
                colors.HexColor("#123ABC").blue
            )
        )

    def test_card_back_identifier_uses_its_own_style_options(self):
        options = PDFOptions(
            cards_per_page=1,
            left_margin=18,
            right_margin=18,
            top_margin=18,
            bottom_margin=18,
            card_width=180,
            card_height=252,
            cardBacks=True,
            cardBackText="BACK",
            card_back_text_italic=True,
            card_back_text_color="#FF8800",
            card_back_text_font_size=10,
            card_back_text_justification="center"
        )
        pdf = Mock()

        with tempfile.TemporaryDirectory() as temp_dir:
            back_path = os.path.join(temp_dir, "back.png")
            Image.new("RGB", (63, 88), "white").save(back_path)
            options.card_back_file = back_path
            with patch("PDFGenerator.canvas.Canvas", return_value=pdf), patch(
                "PDFGenerator.ImageReader",
                side_effect=lambda image: image
            ), patch.object(
                PDFGenerator,
                "get_print_image",
                return_value=Image.new("RGB", (63, 88), "white")
            ):
                PDFGenerator._create_pdf(
                    ["https://example.test/card.png"],
                    os.path.join(temp_dir, "proxies.pdf"),
                    options
                )

        text_x, _, text = pdf.drawString.call_args.args
        available_width = options.card_width / 2 - max(
            2,
            options.card_width * 0.02
        )
        expected_width = stringWidth(text, "Helvetica-Oblique", 10)
        back_x = options.page_width - options.left_margin - options.card_width
        expected_x = (
            back_x
            + options.card_width / 2
            + (available_width - expected_width) / 2
        )

        self.assertEqual(text, "BACK")
        self.assertAlmostEqual(text_x, expected_x)
        self.assertEqual(
            pdf.setFont.call_args.args,
            ("Helvetica-Oblique", 10)
        )
        fill_color = pdf.setFillColor.call_args.args[0]
        expected_color = colors.HexColor("#FF8800")
        self.assertEqual(
            (fill_color.red, fill_color.green, fill_color.blue),
            (expected_color.red, expected_color.green, expected_color.blue)
        )

    def test_preview_includes_proxy_identifier_at_bottom_right(self):
        card = {
            "name": "Pikachu",
            "set_code": "SVI",
            "number": "25",
            "image_url": None
        }
        options = PDFOptions(
            cards_per_page=1,
            left_margin=18,
            right_margin=18,
            top_margin=18,
            bottom_margin=18,
            card_width=180,
            card_height=252,
            print_proxy_text=True,
            proxyText="PROXY",
            proxy_text_bold=True,
            proxy_text_italic=True,
            proxy_text_color="#FF0000",
            proxy_text_font_size=14,
            proxy_text_justification="right"
        )
        options_without_identifier = PDFOptions(
            cards_per_page=1,
            left_margin=18,
            right_margin=18,
            top_margin=18,
            bottom_margin=18,
            card_width=180,
            card_height=252
        )

        with_identifier = PDFGenerator.get_preview_image(
            [card], 0, options, 612, 792
        )
        without_identifier = PDFGenerator.get_preview_image(
            [card], 0, options_without_identifier, 612, 792
        )
        difference = ImageChops.difference(
            with_identifier,
            without_identifier
        ).getbbox()

        self.assertIsNotNone(difference)
        self.assertGreaterEqual(difference[0], 108)
        self.assertGreaterEqual(difference[1], 250)
        self.assertLessEqual(difference[2], 198)
        self.assertLessEqual(difference[3], 270)
        self.assertTrue(any(
            red > 200 and green < 50 and blue < 50
            for red, green, blue in with_identifier.crop(
                (108, 250, 198, 270)
            ).getdata()
        ))

    def test_preview_renders_card_images_at_screen_resolution(self):
        options = PDFOptions(
            cards_per_page=1,
            left_margin=36,
            right_margin=36,
            top_margin=36,
            bottom_margin=36,
            card_width=144,
            card_height=216
        )
        card = {
            "name": "Pikachu",
            "set_code": "SVI",
            "number": "25",
            "image_url": "https://example.test/card.png"
        }

        with patch.object(
            PDFGenerator,
            "get_print_image",
            return_value=Image.new("RGB", (72, 108), "white")
        ) as get_print_image:
            PDFGenerator.get_preview_image([card], 0, options, 306, 396)

        self.assertEqual(get_print_image.call_args.kwargs["max_size"], (72, 108))

    def test_update_preview_reuses_cached_render_for_the_same_page(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._preview_cards = [{
            "name": "Pikachu",
            "set_code": "SVI",
            "number": "25",
            "image_url": None
        }]
        app._preview_page = 0
        app._preview_zoom = 1.0
        app._preview_render_cache = OrderedDict()
        app._pdf_options = PDFOptions()
        app._pdf_generator = Mock()
        app._pdf_generator.get_page_count.return_value = 1
        app._pdf_generator.get_page_layout.return_value = (1, 1, 1, 1)
        app._pdf_generator.get_border_extension_overrides.return_value = {}
        app._pdf_generator.get_preview_image.return_value = Image.new(
            "RGB",
            (300, 400),
            "white"
        )
        app._page_number_spinbox = Mock()
        app._page_number_var = Mock()
        app._page_count_label = Mock()
        app._previous_button = Mock()
        app._next_button = Mock()
        app._preview_canvas = Mock()
        app._preview_canvas.winfo_width.return_value = 500
        app._preview_canvas.winfo_height.return_value = 700

        with patch("UserInterface.ImageTk.PhotoImage", return_value=Mock()):
            app._updatePreview()
            app._updatePreview()

        app._pdf_generator.get_preview_image.assert_called_once()

    def test_update_preview_uses_front_page_cards_for_its_back_page(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._preview_cards = [
            {"name": "Pikachu", "set_code": "SVI", "number": "25", "image_url": None},
            {"name": "Mew", "set_code": "SVI", "number": "151", "image_url": None}
        ]
        app._preview_page = 1
        app._preview_zoom = 1.0
        app._preview_render_cache = OrderedDict()
        app._pdf_options = PDFOptions(cards_per_page=1, cardBacks=True)
        app._pdf_generator = Mock()
        app._pdf_generator.get_page_count.return_value = 4
        app._pdf_generator.get_page_layout.return_value = (1, 1, 1, 1)
        app._pdf_generator.get_border_extension_overrides.return_value = {}
        app._pdf_generator.get_preview_image.return_value = Image.new(
            "RGB",
            (300, 400),
            "white"
        )
        app._page_number_spinbox = Mock()
        app._page_number_var = Mock()
        app._page_count_label = Mock()
        app._previous_button = Mock()
        app._next_button = Mock()
        app._preview_canvas = Mock()
        app._preview_canvas.winfo_width.return_value = 500
        app._preview_canvas.winfo_height.return_value = 700

        with patch("UserInterface.ImageTk.PhotoImage", return_value=Mock()):
            app._updatePreview()

        preview_call = app._pdf_generator.get_preview_image.call_args
        self.assertEqual(preview_call.args[0], app._preview_cards)
        self.assertEqual(preview_call.args[1], 1)

    def test_preview_zoom_controls_clamp_and_reset_zoom(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._preview_zoom = 1.0
        app._preview_zoom_label_var = Mock()
        app._updatePreview = Mock()

        app._changePreviewZoom(2.5)
        self.assertEqual(app._preview_zoom, 3.0)
        app._preview_zoom_label_var.set.assert_called_with("300%")

        app._changePreviewZoom(-10)
        self.assertEqual(app._preview_zoom, 0.5)
        app._preview_zoom_label_var.set.assert_called_with("50%")

        app._resetPreviewZoom()
        self.assertEqual(app._preview_zoom, 1.0)
        app._preview_zoom_label_var.set.assert_called_with("Fit")
        self.assertEqual(app._updatePreview.call_count, 3)

    def test_fetch_images_caches_each_decklist_for_the_session(self):
        first_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            1,
            "https://example.test/first.png"
        )
        second_record = (
            {"name": "Raichu", "set_code": "SVI", "number": "26"},
            1,
            "https://example.test/second.png"
        )
        generator = PDFGenerator()
        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            side_effect=[([], [], [first_record]), ([], [], [second_record])]
        ) as build_image_list, patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (63, 88), "white")
        ) as get_image:
            first = generator.fetch_images("1 Pikachu SVI 25")
            second = generator.fetch_images("1 Raichu SVI 26")
            first_again = generator.fetch_images("1 Pikachu SVI 25")

        self.assertEqual(first[0], [first_record[2]])
        self.assertEqual(second[0], [second_record[2]])
        self.assertEqual(first_again, first)
        self.assertEqual(build_image_list.call_count, 2)
        self.assertEqual(get_image.call_count, 3)

    def test_fetch_images_uses_pdf_dimensions_and_dpi_for_upscaling(self):
        image_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            1,
            "https://example.test/card.png"
        )
        options = PDFOptions(
            card_width=3 * 72,
            card_height=4 * 72,
            TargetDPI=300
        )
        generator = PDFGenerator()
        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], [image_record])
        ) as build_image_list, patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (63, 88), "white")
        ) as get_image:
            generator.fetch_images(
                "1 Pikachu SVI 25",
                options=options
            )
            generator.fetch_images(
                "1 Pikachu SVI 25",
                options=PDFOptions(
                    card_width=2 * 72,
                    card_height=3 * 72,
                    TargetDPI=300
                )
            )

        self.assertEqual(build_image_list.call_count, 1)
        self.assertEqual(
            [call.kwargs["target_size"] for call in get_image.call_args_list],
            [(900, 1200), (600, 900)]
        )

    def test_border_extension_menu_lists_all_cards_and_applies_overrides(self):
        rounded_image = proxies.extend_card_corners(
            Image.new("RGB", (700, 980), "silver"),
            30
        )
        image_urls = {
            "https://example.test/square-corners.png": Image.new(
                "RGB",
                (700, 980),
                "gold"
            ),
            "https://example.test/rounded-corners.png": rounded_image
        }
        image_records = [
            (
                {"name": "Uxie", "set_code": "LA", "number": "43"},
                2,
                "https://example.test/square-corners.png"
            ),
            (
                {"name": "Unown Q", "set_code": "MD", "number": "49"},
                1,
                "https://example.test/rounded-corners.png"
            )
        ]
        decklist = "2 Uxie LA 43\n1 Unown Q MD 49"
        generator = PDFGenerator()
        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], image_records)
        ), patch(
            "PDFGenerator.proxies.get_image",
            side_effect=lambda url, target_size=None: image_urls[url]
        ):
            generator.fetch_images(decklist, options=PDFOptions())

        with patch(
            "PDFGenerator.proxies.parse_line",
            side_effect=AssertionError("Menu should use fetched card records.")
        ):
            items = generator.get_border_extension_items(decklist)
        self.assertEqual(len(items), 2)
        self.assertEqual(
            [(item["name"], item["count"], item["detected"], item["enabled"]) for item in items],
            [
                ("Uxie", 2, True, True),
                ("Unown Q", 1, False, False)
            ]
        )

        generator.set_border_extension_overrides({
            "https://example.test/square-corners.png": False,
            "https://example.test/rounded-corners.png": True
        })
        items = generator.get_border_extension_items(decklist)
        self.assertEqual(
            [item["enabled"] for item in items],
            [False, True]
        )

    def test_border_extension_menu_keeps_cards_when_image_download_fails(self):
        image_record = (
            {"name": "Uxie", "set_code": "LA", "number": "43"},
            2,
            "https://example.test/uxie.png"
        )
        generator = PDFGenerator()
        decklist = "2 Uxie LA 43"

        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], [image_record])
        ), patch(
            "PDFGenerator.proxies.get_image",
            side_effect=RuntimeError("image unavailable")
        ):
            _, missing_cards = generator.fetch_images(decklist)

        items = generator.get_border_extension_items(decklist)
        self.assertEqual(len(missing_cards), 1)
        self.assertEqual(
            (
                items[0]["name"],
                items[0]["set_code"],
                items[0]["number"],
                items[0]["count"],
                items[0]["image_url"]
            ),
            ("Uxie", "LA", "43", 2, None)
        )

    def test_border_extension_items_are_available_before_image_fetch(self):
        generator = PDFGenerator()
        card_key = (proxies.LIMITLESS_FORMAT, "LA", "43")
        generator.set_border_extension_overrides({card_key: True})

        items = generator.get_border_extension_items("1 Uxie LA 43")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["card_key"], card_key)
        self.assertIsNone(items[0]["image_url"])
        self.assertTrue(items[0]["enabled"])

    def test_corner_selection_before_fetch_applies_when_image_is_downloaded(self):
        image_record = (
            {"name": "Uxie", "set_code": "LA", "number": "43"},
            1,
            "https://example.test/uxie.png"
        )
        card_key = (proxies.LIMITLESS_FORMAT, "LA", "43")
        generator = PDFGenerator()
        generator.set_border_extension_overrides({card_key: True})

        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], [image_record])
        ), patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (700, 980), "gold")
        ):
            generator.fetch_images("1 Uxie LA 43")

        self.assertTrue(
            generator.get_border_extension_overrides()[image_record[2]]
        )
        self.assertTrue(
            generator.get_border_extension_items("1 Uxie LA 43")[0]["enabled"]
        )

    def test_supplied_legacy_cards_are_selected_for_corner_extension(self):
        cards = [
            ("Uxie", "LA", "43", 11),
            ("Uxie LV.X", "LA", "146", 3),
            ("Unown [Q]", "MD", "49", 6),
            ("Unown [G]", "GE", "57", 3),
            ("Unown", "UD", "40", 1),
            ("Unown", "UF", "E", 1)
        ]
        decklist = "\n".join(
            "{} {} {} {}".format(count, name, set_code, number)
            for name, set_code, number, count in cards
        )
        image_records = [
            (
                {"name": name, "set_code": set_code, "number": number},
                count,
                "https://example.test/{}-{}.png".format(set_code, number)
            )
            for name, set_code, number, count in cards
        ]
        images = {
            image_url: Image.new("RGB", (700, 980), "gold")
            for _, _, image_url in image_records
        }
        generator = PDFGenerator()

        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], image_records)
        ), patch(
            "PDFGenerator.proxies.get_image",
            side_effect=lambda url, target_size=None: images[url]
        ):
            generator.fetch_images(decklist, options=PDFOptions())

        items = generator.get_border_extension_items(decklist)
        self.assertEqual(
            {
                (item["set_code"], item["number"], item["count"], item["enabled"])
                for item in items
            },
            {
                (set_code, number, count, True)
                for _, set_code, number, count in cards
            }
        )

    def test_pdf_keeps_transparent_rounded_corners(self):
        options = PDFOptions(cards_per_page=1)
        card_image = Image.new("RGBA", (80, 112), (255, 0, 0, 255))
        card_image.putpixel((0, 0), (0, 0, 0, 0))

        with tempfile.TemporaryDirectory() as temp_dir:
            output_file = os.path.join(temp_dir, "rounded-corners.pdf")
            with patch(
                "PDFGenerator.PDFGenerator.get_print_image",
                return_value=card_image
            ):
                PDFGenerator._create_pdf(["front"], output_file, options)

            with open(output_file, "rb") as pdf_file:
                pdf_contents = pdf_file.read()

        self.assertIn(b"/SMask", pdf_contents)

    def test_fetch_images_reports_lookup_and_download_progress(self):
        image_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            1,
            "https://example.test/card.png"
        )
        progress = []

        def build_image_list(deck_lines, set_records, decklist_format, progress_callback):
            progress_callback("lookup", 0, 1)
            progress_callback("lookup", 1, 1)
            return [], [], [image_record]

        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            side_effect=build_image_list
        ), patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (63, 88), "white")
        ):
            PDFGenerator().fetch_images(
                "1 Pikachu SVI 25",
                progress_callback=lambda *event: progress.append(event)
            )

        self.assertEqual(
            progress,
            [
                ("lookup", 0, 1),
                ("lookup", 1, 1),
                ("images", 0, 1),
                ("images", 1, 1)
            ]
        )

    def test_preview_reuses_cached_cards_and_placeholders_for_new_cards(self):
        image_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            2,
            "https://example.test/pikachu.png"
        )
        generator = PDFGenerator()
        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], [image_record])
        ), patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (63, 88), "white")
        ):
            generator.fetch_images("2 Pikachu SVI 25")

        preview_cards = generator.get_preview_cards(
            "2 Pikachu SVI 25\n1 Mew SVI 151"
        )

        self.assertEqual(len(preview_cards), 3)
        self.assertEqual(
            [card["image_url"] for card in preview_cards],
            [
                "https://example.test/pikachu.png",
                "https://example.test/pikachu.png",
                None
            ]
        )
        self.assertEqual(
            (preview_cards[2]["name"], preview_cards[2]["set_code"], preview_cards[2]["number"]),
            ("Mew", "SVI", "151")
        )

    def test_fetch_image_cache_is_separate_for_each_format(self):
        image_record = (
            {"name": "Pikachu", "set_code": "SVI", "number": "25"},
            1,
            "https://example.test/card.png"
        )
        generator = PDFGenerator()
        with patch(
            "PDFGenerator.proxies.build_decklist_image_list",
            return_value=([], [], [image_record])
        ) as build_image_list, patch(
            "PDFGenerator.proxies.get_image",
            return_value=Image.new("RGB", (63, 88), "white")
        ):
            generator.fetch_images("1 Pikachu SVI 25", CardSearch.proxies.LIMITLESS_FORMAT)
            generator.fetch_images("1 Pikachu SVI 25", CardSearch.proxies.PTCGO_FORMAT)

        self.assertEqual(build_image_list.call_count, 2)
        self.assertEqual(
            [call.args[2] for call in build_image_list.call_args_list],
            [CardSearch.proxies.LIMITLESS_FORMAT, CardSearch.proxies.PTCGO_FORMAT]
        )

    def test_preview_renders_full_paper_with_print_margins(self):
        options = PDFOptions(
            left_margin=0.5 * 72,
            right_margin=0.75 * 72,
            top_margin=0.5 * 72,
            bottom_margin=0.75 * 72,
            card_width=2 * 72,
            card_height=3 * 72,
            cards_per_page=1
        )
        card_image = Image.new("RGB", (200, 300), "red")

        with patch.object(PDFGenerator, "get_print_image", return_value=card_image):
            page = PDFGenerator.get_preview_image(
                [{"image_url": "https://example.test/card.png"}],
                0,
                options,
                306,
                396
            )

        card_x = round(options.left_margin * 0.5)
        card_y = round(options.top_margin * 0.5)
        self.assertEqual(page.size, (306, 396))
        self.assertEqual(page.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(page.getpixel((card_x - 1, card_y)), (255, 255, 255))
        self.assertEqual(page.getpixel((card_x, card_y)), (255, 0, 0))

    def test_preview_renders_mirrored_card_backs_on_duplex_pages(self):
        options = PDFOptions(
            left_margin=18,
            right_margin=18,
            top_margin=18,
            bottom_margin=18,
            card_width=180,
            card_height=252,
            cards_per_page=1,
            cardBacks=True,
            card_back_flip_edge="long"
        )
        card = {
            "name": "Pikachu",
            "set_code": "SVI",
            "number": "25",
            "image_url": "https://example.test/card.png"
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            back_path = os.path.join(temp_dir, "back.png")
            Image.new("RGB", (63, 88), "blue").save(back_path)
            options.card_back_file = back_path
            page = PDFGenerator.get_preview_image([card], 1, options, 306, 396)

        self.assertEqual(PDFGenerator.get_page_count(1, options), 2)
        self.assertEqual(page.getpixel((54, 72)), (255, 255, 255))
        self.assertEqual(page.getpixel((252, 72)), (0, 0, 255))

    def test_autofit_preview_uses_configured_card_size_and_computed_margins(self):
        options = PDFOptions(autofit=True)
        page = PDFGenerator.get_preview_image(
            [{
                "name": "Pikachu",
                "set_code": "SVI",
                "number": "25",
                "image_url": None
            }],
            0,
            options,
            306,
            396
        )

        (
            card_width,
            card_height,
            _,
            _,
            left_margin,
            _,
            top_margin,
            _
        ) = PDFGenerator.get_effective_geometry(options)
        scale = 0.5
        self.assertEqual(
            page.getpixel((round(left_margin * scale), round(top_margin * scale))),
            (110, 110, 110)
        )
        self.assertAlmostEqual(card_width, options.card_width)
        self.assertAlmostEqual(card_height, options.card_height)

    def test_preview_composites_transparent_corners_over_page_white(self):
        options = PDFOptions(
            card_width=2 * 72,
            card_height=3 * 72,
            cards_per_page=1,
            horizontal_margin=0,
            vertical_margin=0,
            horizontal_spacing=0,
            vertical_spacing=0
        )
        card_image = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
        card_image.putpixel((0, 0), (0, 0, 0, 0))

        with patch.object(PDFGenerator, "get_print_image", return_value=card_image):
            page = PDFGenerator.get_preview_image(
                [{
                    "name": "Pikachu",
                    "set_code": "SVI",
                    "number": "25",
                    "image_url": "https://example.test/card.png"
                }],
                0,
                options,
                306,
                396
            )

        image_left = (round(options.card_width * 0.5) - 4) // 2
        image_top = (round(options.card_height * 0.5) - 4) // 2
        self.assertEqual(page.getpixel((image_left, image_top)), (255, 255, 255))
        self.assertEqual(
            page.getpixel((image_left + 1, image_top + 1)),
            (255, 0, 0)
        )

    def test_get_print_image_auto_extends_but_manual_override_can_disable_it(self):
        options = PDFOptions()
        card_image = Image.new("RGB", (700, 980), "yellow")
        image_url = "https://example.test/square-corners.png"

        with patch("PDFGenerator.proxies.get_image", return_value=card_image):
            automatically_extended = PDFGenerator.get_print_image(image_url, options)
            left_square = PDFGenerator.get_print_image(
                image_url,
                options,
                extend_corners=False
            )

        self.assertEqual(automatically_extended.mode, "RGBA")
        self.assertEqual(automatically_extended.getpixel((0, 0))[3], 0)
        self.assertEqual(automatically_extended.size, card_image.size)
        self.assertEqual(left_square.mode, "RGB")

    def test_corner_extension_targets_total_border_width_of_2_4_mm(self):
        options = PDFOptions(
            card_width=2.5 * 72,
            card_height=3.5 * 72,
            TargetDPI=300
        )
        card_image = Image.new("RGB", (750, 1050), "yellow")
        image_url = "https://example.test/square-corners.png"

        with patch("PDFGenerator.proxies.get_image", return_value=card_image), patch(
            "PDFGenerator.proxies.extend_card_corners",
            return_value=card_image.convert("RGBA")
        ) as extend_card_corners:
            PDFGenerator.get_print_image(image_url, options)

        expected_width = (
            proxies.CARD_BORDER_WIDTH_MM
            * mm
            * card_image.width
            / options.card_width
        )
        self.assertAlmostEqual(
            extend_card_corners.call_args.args[1],
            expected_width
        )

    def test_corner_extension_accounts_for_pdf_aspect_fit(self):
        options = PDFOptions(
            card_width=2.5 * 72,
            card_height=3.5 * 72,
            TargetDPI=300
        )
        card_image = Image.new("RGB", (400, 700), "yellow")
        image_url = "https://example.test/tall-card.png"

        with patch(
            "PDFGenerator.proxies.get_image",
            return_value=card_image
        ), patch(
            "PDFGenerator.proxies.extend_card_corners",
            return_value=card_image.convert("RGBA")
        ) as extend_card_corners:
            PDFGenerator.get_print_image(image_url, options)

        points_per_pixel = min(
            options.card_width / card_image.width,
            options.card_height / card_image.height
        )
        expected_width = (
            proxies.CARD_BORDER_WIDTH_MM * mm / points_per_pixel
        )
        self.assertAlmostEqual(
            extend_card_corners.call_args.args[1],
            expected_width
        )

    def test_preview_uses_print_resolution_for_border_extension(self):
        options = PDFOptions()
        card_image = Image.new("RGB", (400, 560), (220, 180, 60))
        ImageDraw.Draw(card_image).rectangle(
            (12, 12, 387, 547),
            fill=(30, 70, 200)
        )
        image_url = "https://example.test/square-corners.png"

        with patch(
            "PDFGenerator.proxies.get_image",
            return_value=card_image
        ):
            print_image = PDFGenerator.get_print_image(
                image_url,
                options
            )
            preview_image = PDFGenerator.get_print_image(
                image_url,
                options,
                max_size=(200, 280)
            )

        expected_preview = print_image.copy()
        expected_preview.thumbnail((200, 280), Image.Resampling.LANCZOS)
        difference = ImageChops.difference(
            preview_image.convert("RGB"),
            expected_preview.convert("RGB")
        )

        self.assertIsNone(difference.getbbox())

    def test_corner_extension_preserves_source_and_printed_card_dimensions(self):
        options = PDFOptions(cards_per_page=1)
        card_image = Image.new("RGB", (700, 980), "yellow")
        image_url = "https://example.test/square-corners.png"
        pdf = Mock()

        with patch(
            "PDFGenerator.proxies.get_image",
            return_value=card_image
        ), patch("PDFGenerator.canvas.Canvas", return_value=pdf):
            rounded_image = PDFGenerator.get_print_image(image_url, options)
            PDFGenerator._create_pdf([image_url], "unused.pdf", options)

        draw_call = pdf.drawImage.call_args
        self.assertEqual(rounded_image.size, card_image.size)
        self.assertAlmostEqual(draw_call.kwargs["width"], options.card_width)
        self.assertAlmostEqual(draw_call.kwargs["height"], options.card_height)

    def test_preview_draws_a_labeled_placeholder_without_an_image(self):
        options = PDFOptions(
            left_margin=0.5 * 72,
            top_margin=0.5 * 72,
            card_width=2 * 72,
            card_height=3 * 72,
            cards_per_page=1
        )

        with patch.object(PDFGenerator, "get_print_image") as get_print_image:
            page = PDFGenerator.get_preview_image(
                [{
                    "name": "Mew",
                    "set_code": "SVI",
                    "number": "151",
                    "image_url": None
                }],
                0,
                options,
                306,
                396
            )

        self.assertEqual(page.getpixel((18, 18)), (110, 110, 110))
        self.assertEqual(page.getpixel((20, 20)), (248, 248, 248))
        get_print_image.assert_not_called()

    def test_card_search_does_not_restart_while_explicit_search_is_active(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._root = Mock()
        app._card_search_active = True

        app._runCardSearch()

        app._root.after.assert_not_called()

    def test_card_search_grid_fits_columns_to_available_width(self):
        app = UserInterface.UserInterface.__new__(UserInterface.UserInterface)
        app._card_search_results_canvas = Mock()
        app._card_search_results_window = "results-window"
        app._card_search_results_frame = Mock()
        tiles = [Mock() for _ in range(7)]
        app._card_search_results_frame.winfo_children.return_value = tiles

        app._resizeCardSearchGrid(SimpleNamespace(width=250))

        app._card_search_results_canvas.itemconfigure.assert_called_once_with(
            "results-window",
            width=250
        )
        for index, tile in enumerate(tiles):
            tile.grid_configure.assert_called_once_with(
                row=index // 3,
                column=index % 3
            )

    def test_card_search_matches_name_fragments_across_paginated_sets(self):
        first_card = {
            "name": "Pikachu",
            "number": "25",
            "set": {"id": "sv1"},
            "images": {
                "small": "https://example.test/pikachu-small.png",
                "large": "https://example.test/pikachu-large.png"
            }
        }
        second_card = {
            "name": "Pikachu V",
            "number": "86",
            "set": {"id": "swsh1"},
            "images": {"small": "https://example.test/pikachu-v.png"}
        }
        first_page = [first_card] + [
            {"name": "Different card {}".format(index)}
            for index in range(CardSearch.CARD_SEARCH_PAGE_SIZE - 1)
        ]
        set_records = [
            {
                "limitless_id": "SVI",
                "name": "Scarlet & Violet",
                "api_set_ids": ["sv1"],
                "ptcgo_code_by_api_id": {"sv1": "SVI"}
            },
            {
                "limitless_id": "SSH",
                "name": "Sword & Shield",
                "api_set_ids": ["swsh1"],
                "ptcgo_code_by_api_id": {"swsh1": "SSH"}
            }
        ]
        thumbnail_source = Image.new("RGB", (240, 336), "white")
        with patch.object(
            CardSearch.proxies,
            "fetch_limitless_cards",
            side_effect=[first_page, [second_card]]
        ) as fetch, patch.object(
            CardSearch.proxies,
            "get_image",
            side_effect=[
                thumbnail_source,
                Image.new("RGB", (300, 300), "white")
            ]
        ) as get_image:
            progress = []
            results = CardSearch.search_cards(
                "Pika",
                set_records,
                progress_callback=lambda stage, completed, total: progress.append(
                    (stage, completed, total)
                )
            )

        self.assertEqual(
            [call.args for call in fetch.call_args_list],
            [
                ("name:*Pika*", 1, CardSearch.CARD_SEARCH_PAGE_SIZE),
                ("name:*Pika*", 2, CardSearch.CARD_SEARCH_PAGE_SIZE)
            ]
        )
        self.assertEqual(
            [result["card"] for result in results],
            [first_card, second_card]
        )
        self.assertEqual(
            [result["set_record"]["limitless_id"] for result in results],
            ["SVI", "SSH"]
        )
        self.assertEqual(results[0]["thumbnail"].size, (80, 112))
        self.assertEqual(results[1]["thumbnail"].size, (80, 112))
        self.assertEqual(results[0]["preview_image"].size, (240, 336))
        self.assertEqual(
            [call.args[0] for call in get_image.call_args_list],
            [
                "https://example.test/pikachu-small.png",
                "https://example.test/pikachu-v.png"
            ]
        )
        self.assertTrue(all(
            call.kwargs["target_size"] == (240, 336)
            for call in get_image.call_args_list
        ))
        self.assertIn(("images", 0, 2), progress)
        self.assertIn(("images", 2, 2), progress)

    def test_card_search_sets_keep_ptcgo_codes_by_api_set_id(self):
        sets_by_code = {
            entry["limitless_id"]: entry
            for entry in CardSearch.get_sets()
        }

        self.assertEqual(
            sets_by_code["SVI"]["ptcgo_code_by_api_id"]["sv1"],
            "SVI"
        )

    def test_card_search_includes_ptcgo_sets_without_limitless_ids(self):
        sets_by_api_id = {
            api_set_id: entry
            for entry in CardSearch.get_sets()
            for api_set_id in entry["api_set_ids"]
        }

        self.assertEqual(
            sets_by_api_id["swsh9tg"]["limitless_id"],
            None
        )
        self.assertEqual(
            sets_by_api_id["swsh9tg"]["ptcgo_code_by_api_id"]["swsh9tg"],
            "BRS"
        )

    def test_card_search_requires_a_name_fragment(self):
        with patch.object(CardSearch.proxies, "fetch_limitless_cards") as fetch:
            with self.assertRaisesRegex(ValueError, "card name"):
                CardSearch.search_cards("", [])

        fetch.assert_not_called()

    def test_print_image_applies_rgb_adjustments(self):
        options = PDFOptions(red=2.0, green=1.0, blue=0.5)
        source_image = Image.new("RGB", (1, 1), (50, 100, 200))
        with patch(
            "PDFGenerator.proxies.get_image",
            return_value=source_image
        ) as get_image:
            image = PDFGenerator.get_print_image("https://example.test/card.png", options)

        self.assertEqual(image.getpixel((0, 0)), (100, 100, 100))
        get_image.assert_called_once_with(
            "https://example.test/card.png",
            target_size=(1500, 2100)
        )

    def test_preview_prepared_print_image_is_reused_for_pdf_export(self):
        generator = PDFGenerator()
        options = PDFOptions()
        image_url = "https://example.test/card.png"
        card_image = Image.new("RGB", (63, 88), "white")
        pdf = Mock()

        with patch(
            "PDFGenerator.proxies.get_image",
            return_value=card_image
        ) as get_image, patch(
            "PDFGenerator.proxies.has_square_cropped_corners",
            return_value=False
        ), patch(
            "PDFGenerator.canvas.Canvas",
            return_value=pdf
        ), patch(
            "PDFGenerator.ImageReader",
            side_effect=lambda image: image
        ) as image_reader:
            PDFGenerator.get_preview_image(
                [{"image_url": image_url}],
                0,
                options,
                306,
                396,
                print_image_cache=generator._print_image_cache
            )
            PDFGenerator._create_pdf(
                [image_url],
                "unused.pdf",
                options,
                print_image_cache=generator._print_image_cache
            )

        get_image.assert_called_once_with(image_url, target_size=(1500, 2100))
        image_reader.assert_called_once()
        pdf.drawImage.assert_called_once()

    def test_pdf_reuses_image_reader_for_duplicate_cards_on_a_page(self):
        options = PDFOptions(cards_per_page=2)
        pdf = Mock()
        card_image = Image.new("RGB", (63, 88), "white")
        image_url = "https://example.test/card.png"

        with patch(
            "PDFGenerator.canvas.Canvas",
            return_value=pdf
        ), patch(
            "PDFGenerator.ImageReader",
            side_effect=lambda image: image
        ) as image_reader, patch.object(
            PDFGenerator,
            "get_print_image",
            return_value=card_image
        ) as get_print_image:
            PDFGenerator._create_pdf(
                [image_url, image_url],
                "unused.pdf",
                options
            )

        get_print_image.assert_called_once()
        image_reader.assert_called_once()
        self.assertEqual(pdf.drawImage.call_count, 2)

    def test_pdf_image_streams_skip_ascii85_and_restore_reportlab_config(self):
        options = PDFOptions(cards_per_page=1)
        image_url = "https://example.test/card.png"
        card_image = Image.new("RGB", (63, 88), "white")
        previous_use_a85 = rl_config.useA85

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = os.path.join(temp_dir, "proxies.pdf")
            with patch(
                "PDFGenerator.proxies.get_image",
                return_value=card_image
            ), patch(
                "PDFGenerator.proxies.has_square_cropped_corners",
                return_value=False
            ):
                PDFGenerator._create_pdf([image_url], output_path, options)

            with open(output_path, "rb") as pdf_file:
                pdf_contents = pdf_file.read()

        self.assertIn(b"/FlateDecode", pdf_contents)
        self.assertNotIn(b"/ASCII85Decode", pdf_contents)
        self.assertEqual(rl_config.useA85, previous_use_a85)

    def test_card_backs_are_emitted_on_aligned_pages(self):
        options = PDFOptions(cards_per_page=1, cardBacks=True)
        pdf = Mock()
        with tempfile.TemporaryDirectory() as temp_dir:
            back_path = os.path.join(temp_dir, "back.png")
            Image.new("RGB", (63, 88), "blue").save(back_path)
            options.card_back_file = back_path
            with patch("PDFGenerator.canvas.Canvas", return_value=pdf), patch(
                "PDFGenerator.PDFGenerator.get_print_image",
                return_value=Image.new("RGB", (63, 88), "white")
            ):
                PDFGenerator._create_pdf(["front-1", "front-2"], "unused.pdf", options)

        self.assertEqual(pdf.drawImage.call_count, 4)
        self.assertEqual(pdf.showPage.call_count, 3)
        front_call = pdf.drawImage.call_args_list[0]
        back_call = pdf.drawImage.call_args_list[1]
        self.assertAlmostEqual(
            back_call.args[1],
            options.page_width - front_call.args[1] - options.card_width
        )
        self.assertAlmostEqual(back_call.args[2], front_call.args[2])
        pdf.save.assert_called_once()

    def test_card_back_pages_reuse_and_mirror_each_front_page_layout(self):
        options = PDFOptions(
            cards_per_page=2,
            orientation="landscape",
            cardBacks=True,
            card_back_flip_edge="short"
        )
        pdf = Mock()
        front_images = [
            Image.new("RGB", (63, 88), color)
            for color in ("red", "green", "blue")
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            back_path = os.path.join(temp_dir, "back.png")
            Image.new("RGB", (63, 88), "white").save(back_path)
            options.card_back_file = back_path
            with patch("PDFGenerator.canvas.Canvas", return_value=pdf), patch(
                "PDFGenerator.ImageReader",
                side_effect=lambda image: image
            ), patch(
                "PDFGenerator.PDFGenerator.get_print_image",
                side_effect=front_images
            ):
                PDFGenerator._create_pdf(
                    ["front-1", "front-2", "front-3"],
                    "unused.pdf",
                    options
                )

        draw_calls = pdf.drawImage.call_args_list
        self.assertEqual(len(draw_calls), 6)
        self.assertEqual(pdf.showPage.call_count, 3)
        self.assertIs(draw_calls[0].args[0], front_images[0])
        self.assertIs(draw_calls[1].args[0], front_images[1])
        self.assertIs(draw_calls[4].args[0], front_images[2])
        self.assertIs(draw_calls[2].args[0], draw_calls[3].args[0])
        self.assertIs(draw_calls[2].args[0], draw_calls[5].args[0])
        for front_index, back_index in ((0, 2), (1, 3), (4, 5)):
            front_call = draw_calls[front_index]
            back_call = draw_calls[back_index]
            expected_position = PDFGenerator._get_back_card_position(
                front_call.args[1],
                front_call.args[2],
                options.card_width,
                options.card_height,
                options.page_width,
                options.page_height,
                options.orientation,
                options.card_back_flip_edge
            )
            self.assertEqual(back_call.args[1:3], expected_position)

    def test_default_card_back_uses_en_cardback_file(self):
        options = PDFOptions()

        self.assertEqual(os.path.basename(options.card_back_file), "en_cardback.png")
        self.assertFalse(os.path.isabs(options.card_back_file))
        self.assertEqual(options.card_back_file, "en_cardback.png")

    def test_default_card_back_resolves_from_different_working_directory(self):
        original_directory = os.getcwd()
        try:
            os.chdir(os.path.dirname(GUI_DIR))
            resolved_path = CustomCards.resolve_image_path("en_cardback.png")
        finally:
            os.chdir(original_directory)

        self.assertFalse(os.path.isabs(
            Workspace.resolve_path(resolved_path)
        ))
        self.assertTrue(os.path.isfile(resolved_path))

    def test_bundled_card_back_keeps_relative_workspace_path(self):
        absolute_path = os.path.join(GUI_DIR, "en_cardback.png")

        self.assertEqual(
            Workspace.resolve_path(absolute_path),
            "en_cardback.png"
        )
        self.assertEqual(
            Workspace.serialize_pdf_options(
                PDFOptions(card_back_file=absolute_path)
            )["card_back_file"],
            os.path.relpath(absolute_path)
        )
        self.assertTrue(os.path.isfile(
            CustomCards.resolve_image_path("en_cardback.png")
        ))

    def test_card_back_flip_edge_mirrors_positions_by_page_orientation(self):
        cases = (
            ("portrait", "long", (480, 40)),
            ("portrait", "short", (20, 560)),
            ("landscape", "long", (20, 360)),
            ("landscape", "short", (680, 40))
        )
        for orientation, flip_edge, expected in cases:
            with self.subTest(orientation=orientation, flip_edge=flip_edge):
                position = PDFGenerator._get_back_card_position(
                    20,
                    40,
                    100,
                    200,
                    600 if orientation == "portrait" else 800,
                    800 if orientation == "portrait" else 600,
                    orientation,
                    flip_edge
                )
                self.assertEqual(position, expected)

    def test_pdf_autofit_draws_cards_with_computed_dimensions_and_margins(self):
        options = PDFOptions(autofit=True)
        pdf = Mock()
        card_image = Image.new("RGB", (63, 88), "white")

        with patch("PDFGenerator.canvas.Canvas", return_value=pdf), patch(
            "PDFGenerator.PDFGenerator.get_print_image",
            return_value=card_image
        ):
            PDFGenerator._create_pdf(
                ["https://example.test/card.png"],
                "unused.pdf",
                options
            )

        (
            card_width,
            card_height,
            _,
            _,
            left_margin,
            _,
            top_margin,
            _
        ) = PDFGenerator.get_effective_geometry(options)
        draw_call = pdf.drawImage.call_args
        self.assertAlmostEqual(draw_call.args[1], left_margin)
        self.assertAlmostEqual(
            draw_call.args[2],
            options.page_height - top_margin - card_height
        )
        self.assertAlmostEqual(draw_call.kwargs["width"], card_width)
        self.assertAlmostEqual(draw_call.kwargs["height"], card_height)

    def test_card_back_image_produces_a_valid_pdf(self):
        options = PDFOptions(cards_per_page=1, cardBacks=True)
        with tempfile.TemporaryDirectory() as temp_dir:
            back_path = os.path.join(temp_dir, "back.png")
            output_path = os.path.join(temp_dir, "proxies.pdf")
            Image.new("RGB", (63, 88), "blue").save(back_path)
            options.card_back_file = back_path
            with patch(
                "PDFGenerator.PDFGenerator.get_print_image",
                return_value=Image.new("RGB", (63, 88), "white")
            ):
                PDFGenerator._create_pdf(["front"], output_path, options)

            with open(output_path, "rb") as pdf_file:
                self.assertTrue(pdf_file.read(4).startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
