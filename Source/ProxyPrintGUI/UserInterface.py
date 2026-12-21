'''
UserInterface.py
Created on 2026-08-24 by Kale Stahl
Last Updated on 2026-12-20 by Kale Stahl
'''

import json
import math
import os
import queue
import re
import sys
import threading
import tkinter as tk
from collections import OrderedDict
from tkinter import colorchooser
from tkinter import ttk
from tkinter import filedialog
from tkinter import messagebox

from PIL import ImageTk
from reportlab.lib.units import inch

_module_dir = os.path.dirname(os.path.abspath(__file__))
_source_dir = os.path.dirname(_module_dir)
import ProxyResolver as proxies
import CardSearch
import CustomCards
from PDFGenerator import PDFGenerator
from PDFOptions import DEFAULT_CARD_BACK_FILE, PDFOptions
from paperSize import PaperSizes
import Workspace

class UserInterface:
    """
    Class to create the application GUI.
    """

    def __init__(self, root):
        """
        Initializes the UserInterface class with the given root window.

        Parameters
        ----------
        root : tk.Tk
            The root tkinter window.

        Returns
        -------
        None

        """
        self._root = root
        self._generation_results = queue.Queue()
        self._generation_progress = queue.Queue()
        self._generation_active = False
        self._preview_cards = []
        self._preview_page = 0
        self._preview_photo = None
        self._preview_zoom = 1.0
        self._preview_render_cache = OrderedDict()
        self._fetched_decklist = None
        self._fetched_decklist_format = None
        self._pdf_options = PDFOptions()
        self._pdf_generator = PDFGenerator()
        self._card_search_results = queue.Queue()
        self._card_search_active = False
        self._card_search_sets = None
        self._card_search_photos = []
        self._card_search_popup = None
        self._card_search_all_results = []
        self._card_search_selected_cards = {}
        self._card_search_hover_window = None
        self._card_search_hover_photo = None
        self._card_search_progress = queue.Queue()
        self._border_extension_window = None
        self._api_key_menu = None
        self._workspace_file = None
        self._recent_workspaces = self._loadRecentWorkspaces()
        self._recent_workspace_menu = None
        self._save_before_exit_var = tk.BooleanVar(master=self._root, value=False)
        self._new_workspace_after_pdf = False
        self._close_after_pdf_save = False
        self._last_saved_workspace_state = None
        self._custom_card_popup = None
        self._decklist_collate_after_id = None
        self._collating_decklist = False

    ### EVENT HANDLER FUNCTIONS ###
    def uxReadMe(self):
        """
        Event handler for README menu bar item.

        Returns
        -------
        None.

        """
        if getattr(sys, "frozen", False):
            readme_path = os.path.join(
                getattr(sys, "_MEIPASS", _module_dir),
                "README.txt"
            )
        else:
            readme_path = os.path.join(
                os.path.dirname(_source_dir),
                "README.txt"
            )
        os.startfile(readme_path)
        return None
    
    def uxGithub(self):
        """
        Event handler for GitHub menu bar item.

        Returns
        ------
        None.

        """
        import webbrowser
        webbrowser.open_new("https://github.com/KaleStahl/Pokemon-Proxying")
        return None

    def _updateWindowTitle(self, *_args):
        """
        Updates the window title based on the current workspace state.

        Returns
        -------
        None.

        """
        title = "ProxyPrintGUI"
        workspace_file = getattr(self, "_workspace_file", None)
        if workspace_file:
            workspace_name = os.path.splitext(
                os.path.basename(os.path.normpath(workspace_file))
            )[0]
            if workspace_name:
                title = "{} - {}".format(title, workspace_name)
                if not self._workspaceHasUnsavedChanges():
                    title = "{} - Saved".format(title)
        self._root.title(title)

    def onClose(self, window):
        """
        Event handler for the window close event.

        Parameters
        ----------
        window : tk.Tk
            The root tkinter window to be closed.

        Returns
        -------
        None.

        """
        save_before_exit = getattr(self, "_save_before_exit_var", None)
        if (
            (save_before_exit is None or save_before_exit.get())
            and self._workspaceHasUnsavedChanges()
        ):
            choice = self._promptSaveChoice(
                "Exit",
                "Save changes before exiting?"
            )
            if choice is None:
                return None
            if choice in ("workspace", "both") and not self.uxSaveWorkspace():
                return None
            if choice in ("pdf", "both"):
                self._close_after_pdf_save = True
                self.uxSavePDFAs()
                if not self._generation_active:
                    self._close_after_pdf_save = False
                return None
            if choice != "neither" and choice != "workspace":
                return None
        window.destroy()
        return None

    def _captureWorkspaceState(self):
        """
        Captures the current state of the workspace, including the decklist, decklist format,
        PDF options, and border extension selections.

        Returns
        -------
        tuple
            A tuple containing the captured workspace state.

        """
        options = (
            self._buildPDFOptionsFromControls()
            if hasattr(self, "_paper_var")
            else self._pdf_options
        )
        border_extension_selections = (
            Workspace.serialize_border_extension_selections(
                self._pdf_generator.get_border_extension_selections()
            )
        )
        return (
            self._decklist.get("1.0", "end-1c").strip(),
            self._decklist_format.get(),
            Workspace.serialize_pdf_options(options),
            tuple(sorted(
                border_extension_selections,
                key=lambda selection: (
                    selection["decklist_format"],
                    selection["set_code"],
                    selection["number"]
                )
            ))
        )

    def _workspaceHasUnsavedChanges(self):
        """
        Checks if the current workspace has unsaved changes compared to the last saved state.

        Returns
        -------
        bool
            True if there are unsaved changes, False otherwise.

        """
        saved_state = getattr(self, "_last_saved_workspace_state", None)
        if saved_state is None:
            return True
        try:
            return self._captureWorkspaceState() != saved_state
        except (KeyError, StopIteration, TypeError, ValueError, RuntimeError):
            return True

    def uxFetchImages(self):
        """
        Initiates the process of fetching card images for the current decklist without generating a PDF.

        Returns
        -------
        None

        """ 
        return self._startGeneration(None, fetch_only=True)

    def _startGeneration(self, output_file, fetch_only=False):
        """
        Starts the generation process for the current decklist, either fetching images only or generating a PDF.

        Parameters
        ----------
        output_file : str or None
            The path to the output PDF file. If None, no PDF will be generated.
        fetch_only : bool, optional
            If True, only fetch card images without generating a PDF. Default is False.

        Returns
        -------
        None

        """
        self._collateDecklist()
        decklist = self._decklist.get("1.0", "end-1c").strip()
        decklist_format = self._decklist_format.get()
        if not decklist:
            messagebox.showwarning("Empty decklist", "Paste a decklist before fetching images.")
            return None

        if decklist_format not in (proxies.LIMITLESS_FORMAT, proxies.PTCGO_FORMAT):
            messagebox.showwarning("Unsupported format", "Choose a supported decklist format. If your decklist format is currently unsupported, open a feature request.")
            return None

        if self._generation_active:
            messagebox.showwarning("Generation in progress", "Wait for the current generation to finish. (I'm bad at parallelization...)")
            return None

        if not fetch_only and not self._readPDFOptions():
            return None
        if output_file is not None:
            self._pdf_options.output_file = output_file
            self._updateWindowTitle()

        self._generation_active = True
        self._generation_progress_bar.configure(maximum=1, value=0)
        self._generation_progress_bar.grid()
        self._fetch_images_button.config(state="disabled")
        self._generate_preview_button.config(state="disabled")
        self._export_pdf_button.config(state="disabled")
        self._open_pdf_button.config(state="disabled")
        self._decklist.configure(state="disabled")
        self._decklist_format_combobox.configure(state="disabled")
        self._import_decklist_button.config(state="disabled")
        self._add_card_button.config(state="disabled")
        self._add_custom_cards_button.config(state="disabled")
        if fetch_only:
            self._status.set("Fetching and caching card images for this decklist...")
        else:
            self._status.set("Preparing card images and generating PDF...")
        pdf_options = self._pdf_options

        def generate():
            try:
                image_urls, missing_cards = self._pdf_generator(
                    decklist,
                    pdf_options,
                    output_file,
                    decklist_format,
                    progress_callback=self._reportGenerationProgress
                )
                self._generation_results.put(
                    (
                        decklist,
                        decklist_format,
                        image_urls,
                        missing_cards,
                        None,
                        output_file,
                        fetch_only
                    )
                )
            except Exception as error:
                self._generation_results.put(
                    (
                        decklist,
                        decklist_format,
                        None,
                        None,
                        proxies.exception_message(error),
                        output_file,
                        fetch_only
                    )
                )

        threading.Thread(target=generate, daemon=True).start()
        self._root.after(100, self._pollGenerationResults)
        return None

    def _reportGenerationProgress(self, stage, completed, total):
        """
        Reports the progress of the decklist generation process.

        Parameters
        ----------
        stage : str
            The current stage of the generation process (e.g., "lookup", "images", "pdf").
        completed : int
            The number of completed tasks in the current stage.
        total : int
            The total number of tasks in the current stage.

        Returns
        -------
        None

        """
        self._generation_progress.put((stage, completed, total))

    def _drainGenerationProgress(self):
        """
        Drains the generation progress queue and retrieves the latest progress update.

        Returns
        -------
        tuple or None
            A tuple containing the latest progress update (stage, completed, total),
            or None if no progress updates are available.

        """
        latest_progress = None
        while True:
            try:
                latest_progress = self._generation_progress.get_nowait()
            except queue.Empty:
                return latest_progress

    def _updateGenerationProgress(self, stage, completed, total):
        """
        Updates the generation progress bar and status label based on the current stage and progress.

        Parameters
        ----------
        stage : str
            The current stage of the generation process (e.g., "lookup", "images", "pdf").
        completed : int
            The number of completed tasks in the current stage.
        total : int
            The total number of tasks in the current stage.

        Returns
        -------
        None

        """
        stage_labels = {
            "lookup": "Looking up card batches",
            "fallback": "Checking unmatched cards",
            "images": "Downloading card images",
            "pdf": "Generating PDF"
        }
        label = stage_labels.get(stage, "Preparing decklist")
        self._generation_progress_bar.configure(
            maximum=max(total, 1),
            value=completed
        )
        self._status.set("{} ({}/{})...".format(label, completed, total))

    def _pollGenerationResults(self):
        """
        Polls the generation results queue and handles the completion of the decklist generation process.

        Returns
        -------
        None

        """
        progress = self._drainGenerationProgress()
        if progress is not None:
            self._updateGenerationProgress(*progress)
        try:
            (
                decklist,
                decklist_format,
                image_urls,
                missing_cards,
                error,
                output_file,
                fetch_only
            ) = self._generation_results.get_nowait()
        except queue.Empty:
            self._root.after(100, self._pollGenerationResults)
            return None

        self._drainGenerationProgress()
        self._generation_progress_bar.grid_remove()
        self._generation_active = False
        reset_workspace_after_pdf = self._new_workspace_after_pdf
        self._new_workspace_after_pdf = False
        close_after_pdf_save = getattr(self, "_close_after_pdf_save", False)
        self._close_after_pdf_save = False
        self._fetch_images_button.config(state="normal")
        self._generate_preview_button.config(state="normal")
        self._export_pdf_button.config(state="normal")
        self._open_pdf_button.config(state="normal")
        self._decklist.configure(state="normal")
        self._decklist_format_combobox.configure(state="readonly")
        self._import_decklist_button.config(state="normal")
        self._add_card_button.config(state="normal")
        self._add_custom_cards_button.config(state="normal")
        if error is not None:
            self._status.set(
                "Image fetch failed." if fetch_only else "PDF generation failed."
            )
            messagebox.showerror(
                "Image fetch failed" if fetch_only else "PDF generation failed",
                error
            )
            return None

        self._fetched_decklist = decklist
        self._fetched_decklist_format = decklist_format
        if fetch_only:
            self._status.set(
                "Fetched and cached {} card images. Adjust the layout, then generate a preview."
                .format(len(image_urls))
            )
            if missing_cards:
                self.uxShowMissingCards(missing_cards)
            return None

        self._preview_cards = self._pdf_generator.get_preview_cards(
            decklist,
            decklist_format
        )
        self._preview_page = 0
        if self._preview_cards:
            self._updatePreview()
            self._status.set("PDF saved to {}.".format(output_file))
        else:
            self._status.set("No cards could be previewed.")
        if missing_cards:
            self.uxShowMissingCards(
                missing_cards,
                on_close=self._root.destroy if close_after_pdf_save else None
            )
        elif close_after_pdf_save:
            self._root.destroy()
            return None
        if reset_workspace_after_pdf:
            self._resetWorkspaceToDefaults()
        return None

    def uxShowMissingCards(self, missing_cards, on_close=None):
        """
        Displays a popup window listing the cards that could not be fetched or are unavailable, along with error messages as to why.

        Parameters
        ----------
        missing_cards : list
            A list of dictionaries representing the missing cards, each containing keys like "count", "name", "set_code", "number", and "error".
        on_close : callable or None, optional
            A callback function to be invoked when the popup is closed. Default is None.

        Returns
        -------
        None

        """
        popup = tk.Toplevel(self._root)
        popup.title("Cards not found or unavailable")
        popup.geometry("560x380")
        popup.transient(self._root)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(2, weight=1)
        ttk.Label(
            popup,
            text="Failed to fetch the following:",
            wraplength=520
        ).grid(row=0, column=0, padx=12, pady=10, sticky="w")

        details = tk.Text(popup, wrap="word", width=64, height=16)
        details.grid(row=1, column=0, padx=(12, 0), pady=(0, 10), sticky="nsew")
        scrollbar = ttk.Scrollbar(popup, orient="vertical", command=details.yview)
        scrollbar.grid(row=1, column=1, padx=(0, 12), pady=(0, 10), sticky="ns")
        details.configure(yscrollcommand=scrollbar.set)
        for card in missing_cards:
            details.insert(
                "end",
                "{} {} ({} {})\n\n Error: {}\n\n\n".format(
                    card["count"],
                    card["name"],
                    card.get("display_set_code", card["set_code"]),
                    card.get("display_number", card["number"]),
                    card["error"]
                )
            )
        details.configure(state="disabled")

        def close_popup():
            popup.grab_release()
            popup.destroy()
            if on_close is not None:
                on_close()

        close_button = ttk.Button(popup, text="Close", command=close_popup)
        close_button.grid(
            row=2,
            column=0,
            columnspan=2,
            padx=12,
            pady=(0, 12)
        )
        self._bindEnterToButton(popup, close_button)
        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.grab_set()
        return None

    def uxImportDecklist(self):
        """
        Opens a popup window to import a decklist, allowing the user to either append to or replace the existing decklist.

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)")
            return None

        popup = tk.Toplevel(self._root)
        popup.title("Import decklist")
        popup.transient(self._root)
        popup.geometry("560x440")
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(0, weight=1)
        ttk.Label(
            popup,
            text="Paste a {} decklist below:".format(self._decklist_format.get())
        ).grid(row=0, column=0, padx=12, pady=(12, 4), sticky="nw")
        decklist_input = tk.Text(popup, wrap="word", undo=True)
        decklist_input.grid(row=1, column=0, padx=12, pady=4, sticky="nsew")
        popup.rowconfigure(1, weight=1)
        buttons = ttk.Frame(popup)
        buttons.grid(row=2, column=0, padx=12, pady=(8, 12), sticky="e")

        def import_decklist(replace_existing):
            """
            Imports the decklist from the popup input, either appending to or replacing the existing decklist.

            Parameters
            ----------
            replace_existing : bool
                If True, replaces the existing decklist with the imported one. If False, appends the imported decklist to the existing one.

            Returns
            -------
            None

            """
            if self._generation_active:
                messagebox.showinfo(
                    "Generation in progress",
                    "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)"
                )
                return
            imported = decklist_input.get("1.0", "end-1c").strip()
            if not imported:
                messagebox.showwarning("Empty decklist", "Paste a decklist before importing. I can't read your mind!")
                return

            existing = self._decklist.get("1.0", "end-1c").strip()
            if replace_existing or not existing:
                updated = imported
            else:
                updated = "{}\n{}".format(existing, imported)
            self._decklist.delete("1.0", "end")
            self._decklist.insert("1.0", updated)
            self._collateDecklist()
            popup.destroy()

        ttk.Button(
            buttons,
            text="Append",
            command=lambda: import_decklist(False)
        ).grid(row=0, column=0, padx=4)
        ttk.Button(
            buttons,
            text="Replace",
            command=lambda: import_decklist(True)
        ).grid(row=0, column=1, padx=4)
        ttk.Button(buttons, text="Cancel", command=popup.destroy).grid(
            row=0, column=2, padx=4
        )
        return None

    def _deleteDecklistEntry(self, event):
        """
        Deletes the decklist entry corresponding to the line which is double clicked.

        Parameters
        ----------
        event : tkinter.Event
            The mouse event triggering the deletion.

        Returns
        -------
        str
            Returns "break" to stop further handling of the event.

        """
        line = int(self._decklist.index("@{},{}".format(event.x, event.y)).split(".")[0])
        self._decklist.delete("{}.0".format(line), "{}.0".format(line + 1))
        return "break"

    def _onDecklistModified(self, _event=None):
        """
        Collates cards and sections after the decklist has been modified.

        Parameters
        ----------
        _event : tkinter.Event, optional
            The event triggering the modification, if any.

        Returns
        -------
        None

        """
        
        if self._collating_decklist:
            return None
        if not self._decklist.edit_modified():
            return None
        self._decklist.edit_modified(False)
        decklist = self._decklist.get("1.0", "end-1c").strip()
        if (
            decklist == self._fetched_decklist
            and self._decklist_format.get() == self._fetched_decklist_format
        ):
            return None

        self._markDecklistChanged(
            "Decklist changed. Generate Preview to update it; cached images will be reused."
        )
        self._scheduleDecklistCollation()
        return None

    def _scheduleDecklistCollation(self):
        """
        Schedules the decklist collation to occur after a short delay, cancelling any previously scheduled collation.

        Returns
        -------
        None

        """
        if self._decklist_collate_after_id is not None:
            self._root.after_cancel(self._decklist_collate_after_id)
        self._decklist_collate_after_id = self._root.after(
            600,
            self._runScheduledDecklistCollation
        )
        return None

    def _runScheduledDecklistCollation(self):
        """
        Executes the scheduled decklist collation immediately.

        Returns
        -------
        bool
            Returns True if the decklist was modified during collation, False otherwise.

        """
        self._decklist_collate_after_id = None
        return self._collateDecklist()

    def _cancelDecklistCollation(self):
        """
        Cancels any scheduled decklist collation.

        Returns
        -------
        None

        """
        if self._decklist_collate_after_id is not None:
            self._root.after_cancel(self._decklist_collate_after_id)
            self._decklist_collate_after_id = None
        return None

    def _collateDecklist(self):
        """
        Collates the decklist, normalizing its format and maintaining the cursor position.

        Returns
        -------
        bool
            Returns True if the decklist was modified, False otherwise.

        """
        self._cancelDecklistCollation()
        original = self._decklist.get("1.0", "end-1c")
        collated = CustomCards.collate_decklist(original)
        if collated == original:
            return False

        insert_line, insert_column = (
            int(value) for value in self._decklist.index("insert").split(".")
        )
        text_through_cursor_line = self._decklist.get(
            "1.0",
            "{}.end".format(insert_line)
        )
        normalized_through_cursor_line = CustomCards.collate_decklist(
            text_through_cursor_line
        )
        removed_before_cursor = (
            text_through_cursor_line.count("\n")
            - normalized_through_cursor_line.count("\n")
        )
        insert_line = max(1, insert_line - removed_before_cursor)
        collated_lines = collated.split("\n")
        insert_line = min(insert_line, len(collated_lines))
        insert_column = min(
            insert_column,
            len(collated_lines[insert_line - 1])
        )

        self._collating_decklist = True
        try:
            self._decklist.edit_separator()
            self._decklist.delete("1.0", "end")
            self._decklist.insert("1.0", collated)
            self._decklist.edit_modified(False)
            self._decklist.mark_set(
                "insert",
                "{}.{}".format(insert_line, insert_column)
            )
            self._decklist.see("insert")
            self._decklist.edit_separator()
        finally:
            self._collating_decklist = False
        self._markDecklistChanged(
            "Decklist changed. Generate Preview to update it; cached images will be reused."
        )
        return True

    def _onDecklistFormatChanged(self, _event=None):
        """
        Handles changes to the decklist format, marking the decklist as changed if necessary.

        Parameters
        ----------
        _event : tkinter.Event, optional
            The event triggering the format change, if any.

        Returns
        -------
        None

        """
        if (
            self._decklist.get("1.0", "end-1c").strip() == self._fetched_decklist
            and self._decklist_format.get() == self._fetched_decklist_format
        ):
            return None
        self._markDecklistChanged(
            "Decklist format changed. Generate Preview to update it; cached images will be reused."
        )
        return None

    def _markDecklistChanged(self, status_message):
        """
        Marks the decklist as changed, resetting the fetched decklist and format, and updating the status message.

        Parameters
        ----------
        status_message : str
            The message to display in the status bar.

        Returns
        -------
        None

        """
        self._fetched_decklist = None
        self._fetched_decklist_format = None
        self._status.set(status_message)
        self._updateWindowTitle()
        return None

    def uxAddCustomCards(self):
        """
        Opens a popup window to add custom cards to the decklist.

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)"
            )
            return None

        if self._custom_card_popup is not None:
            if self._custom_card_popup.winfo_exists():
                self._custom_card_popup.lift()
                return None
            self._custom_card_popup = None

        popup = tk.Toplevel(self._root)
        self._custom_card_popup = popup
        popup.title("Add custom cards")
        popup.transient(self._root)
        popup.resizable(False, False)
        popup.columnconfigure(1, weight=1)

        fields = ttk.Frame(popup)
        fields.grid(row=0, column=0, padx=12, pady=12, sticky="ew")
        fields.columnconfigure(1, weight=1)
        name_var = tk.StringVar(master=popup)
        set_var = tk.StringVar(master=popup)
        number_var = tk.StringVar(master=popup)
        image_path_var = tk.StringVar(master=popup)
        for row, label, variable in (
            (0, "Name:", name_var),
            (1, "Set:", set_var),
            (2, "Number:", number_var)
        ):
            ttk.Label(fields, text=label).grid(
                row=row,
                column=0,
                padx=(0, 8),
                pady=4,
                sticky="w"
            )
            ttk.Entry(fields, textvariable=variable).grid(
                row=row,
                column=1,
                pady=4,
                sticky="ew"
            )

        ttk.Label(fields, text="Card image:").grid(
            row=3,
            column=0,
            padx=(0, 8),
            pady=4,
            sticky="w"
        )
        ttk.Entry(fields, textvariable=image_path_var).grid(
            row=3,
            column=1,
            pady=4,
            sticky="ew"
        )

        def browse_image():
            path = filedialog.askopenfilename(
                parent=popup,
                title="Select custom card image",
                filetypes=(
                    ("Image files", "*.png *.jpg *.jpeg *.webp *.bmp"),
                    ("All files", "*.*")
                )
            )
            if path:
                image_path_var.set(Workspace.relative_path(path))

        ttk.Button(fields, text="Browse...", command=browse_image).grid(
            row=3,
            column=2,
            padx=(8, 0)
        )

        def close_popup():
            self._closeCustomCardPopup(popup)

        def add_card():
            if self._generation_active:
                messagebox.showinfo(
                    "Generation in progress",
                    "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)"
                )
                return
            image_path = image_path_var.get().strip()
            if not all((
                image_path
            )):
                messagebox.showwarning(
                    "Custom card",
                    "Enter a card image."
                )
                return
            image_path = Workspace.relative_path(image_path)
            if not os.path.isfile(image_path):
                messagebox.showerror(
                    "Custom card",
                    "The selected card image does not exist."
                )
                return
            try:
                line = CustomCards.format_custom_line(
                    name_var.get(),
                    set_var.get(),
                    number_var.get(),
                    image_path
                )
            except ValueError as error:
                messagebox.showwarning("Custom card", str(error))
                return
            if self._appendCustomCards([line]):
                close_popup()

        def import_png_folder():
            folder = filedialog.askdirectory(
                parent=popup,
                title="Select a folder of PNG card images"
            )
            if not folder:
                return
            try:
                with os.scandir(folder) as entries:
                    image_paths = sorted(
                        (
                            entry.path
                            for entry in entries
                            if entry.is_file()
                            and entry.name.lower().endswith(".png")
                        ),
                        key=str.casefold
                    )
            except OSError as error:
                messagebox.showerror("Import custom cards failed", str(error))
                return
            if not image_paths:
                messagebox.showwarning(
                    "Import custom cards",
                    "The selected folder contains no PNG images."
                )
                return
            lines = [
                CustomCards.format_custom_path_line(image_path)
                for image_path in image_paths
            ]
            if self._appendCustomCards(lines):
                close_popup()

        buttons = ttk.Frame(popup)
        buttons.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="ew")
        ttk.Button(buttons, text="Import PNG Folder...", command=import_png_folder).grid(
            row=0,
            column=0,
            padx=(0, 8)
        )
        ttk.Button(buttons, text="Cancel", command=close_popup).grid(
            row=0,
            column=1,
            padx=(0, 8)
        )
        add_button = ttk.Button(buttons, text="Add Card", command=add_card)
        add_button.grid(
            row=0,
            column=2
        )
        self._bindEnterToButton(popup, add_button)
        popup.protocol("WM_DELETE_WINDOW", close_popup)
        return None

    def _closeCustomCardPopup(self, popup):
        """
        Closes the custom card popup window if it is currently open.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window to close.

        Returns
        -------
        None

        """
        if popup is self._custom_card_popup:
            self._custom_card_popup = None
        popup.destroy()
        return None

    def _appendCustomCards(self, lines):
        """
        Appends custom card lines to the decklist, updating the display and marking the decklist as changed.

        Parameters
        ----------
        lines : list of str
            The custom card lines to append to the decklist.

        Returns
        -------
        bool
            Returns True if the decklist was modified, False otherwise.

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before changing the decklist."
            )
            return False
        if not lines:
            return False
        existing = self._decklist.get("1.0", "end-1c").rstrip()
        updated = "\n".join(
            value for value in (existing, *lines) if value
        )
        self._decklist.delete("1.0", "end")
        self._decklist.insert("1.0", updated)
        self._decklist.edit_modified(False)
        self._markDecklistChanged(
            "Added {} custom card{} to the decklist.".format(
                len(lines),
                "" if len(lines) == 1 else "s"
            )
        )
        self._collateDecklist()
        return True

    def uxAddCard(self):
        """
        Initiates the process to add a new card to the decklist, handling popups and card search.

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)")
            return None

        if self._card_search_popup is not None:
            if self._card_search_popup.winfo_exists():
                self._card_search_popup.lift()
                return None
            self._card_search_popup = None

        if self._card_search_active:
            messagebox.showinfo("Card search", "Wait for the current card search to finish. (I'm bad at parallelization...)")
            return None

        if self._card_search_sets is None:
            try:
                self._card_search_sets = CardSearch.get_sets()
            except Exception as error:
                messagebox.showerror("Could not load sets", proxies.exception_message(error))
                return None
        if not self._card_search_sets:
            messagebox.showerror("Could not load sets", "No searchable sets were found.")
            return None

        popup = tk.Toplevel(self._root)
        self._card_search_popup = popup
        popup.title("Add card")
        popup.transient(self._root)
        popup.geometry("900x680")
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(1, weight=1)
        self._card_search_selected_cards = {}

        search_bar = ttk.Frame(popup)
        search_bar.grid(row=0, column=0, padx=12, pady=12, sticky="ew")
        search_bar.columnconfigure(0, weight=1)
        self._card_search_set_by_label = {}
        set_labels = ["All sets"]
        self._card_search_set_by_label["All sets"] = None
        for set_record in self._card_search_sets:
            if self._decklist_format.get() == proxies.PTCGO_FORMAT:
                ptcgo_codes = sorted(set(set_record["ptcgo_code_by_api_id"].values()))
                set_label_code = ", ".join(ptcgo_codes) if ptcgo_codes else "No PTCGO code"
            else:
                set_label_code = set_record["limitless_id"] or "No Limitless code"
            label = "{} ({})".format(set_record["name"], set_label_code)
            if label in self._card_search_set_by_label:
                label_code = (
                    set_record["limitless_id"]
                    or ", ".join(set_record["api_set_ids"])
                )
                label = "{} [{}]".format(label, label_code)
            self._card_search_set_by_label[label] = set_record
            set_labels.append(label)
        self._card_search_set_var = tk.StringVar(master=popup, value="All sets")
        self._card_search_name_var = tk.StringVar(master=popup)
        name_entry = ttk.Entry(
            search_bar,
            textvariable=self._card_search_name_var
        )
        name_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self._card_search_set_combo = ttk.Combobox(
            search_bar,
            textvariable=self._card_search_set_var,
            values=set_labels,
            state="readonly",
            width=28
        )
        self._card_search_set_combo.grid(row=0, column=1, padx=(0, 8))
        self._card_search_set_combo.bind(
            "<<ComboboxSelected>>",
            self._filterCardSearchResults
        )
        self._card_search_button = ttk.Button(
            search_bar,
            text="Search",
            command=self._runCardSearch
        )
        self._card_search_button.grid(row=0, column=2)
        self._card_search_progress_bar = ttk.Progressbar(
            search_bar,
            mode="indeterminate"
        )
        self._card_search_progress_bar.grid(
            row=1,
            column=0,
            columnspan=3,
            pady=(8, 0),
            sticky="ew"
        )
        self._card_search_progress_bar.grid_remove()
        name_entry.bind("<Return>", lambda _event: self._runCardSearch())

        results_panel = ttk.Frame(popup)
        results_panel.grid(row=2, column=0, padx=12, pady=(0, 8), sticky="nsew")
        results_panel.columnconfigure(0, weight=1)
        results_panel.rowconfigure(0, weight=1)
        results_canvas = tk.Canvas(results_panel, highlightthickness=0)
        results_canvas.grid(row=0, column=0, sticky="nsew")
        results_scrollbar = ttk.Scrollbar(
            results_panel,
            orient="vertical",
            command=self._scrollCardSearchResults
        )
        results_scrollbar.grid(row=0, column=1, sticky="ns")
        results_canvas.configure(yscrollcommand=results_scrollbar.set)
        self._card_search_results_canvas = results_canvas
        self._card_search_results_frame = ttk.Frame(results_canvas)
        self._card_search_results_window = results_canvas.create_window(
            (0, 0),
            window=self._card_search_results_frame,
            anchor="nw"
        )
        self._card_search_results_frame.bind(
            "<Configure>",
            lambda _event: results_canvas.configure(scrollregion=results_canvas.bbox("all"))
        )
        results_canvas.bind("<Configure>", self._resizeCardSearchGrid)

        selected_panel = ttk.LabelFrame(popup, text="Selected cards")
        selected_panel.grid(
            row=3,
            column=0,
            padx=12,
            pady=(0, 8),
            sticky="ew"
        )
        selected_panel.columnconfigure(0, weight=1)
        selected_panel.rowconfigure(0, weight=1)
        self._card_search_selection_text = tk.Text(
            selected_panel,
            height=5,
            wrap="word",
            state="disabled"
        )
        self._card_search_selection_text.grid(
            row=0,
            column=0,
            sticky="nsew"
        )
        selection_scrollbar = ttk.Scrollbar(
            selected_panel,
            orient="vertical",
            command=self._card_search_selection_text.yview
        )
        selection_scrollbar.grid(row=0, column=1, sticky="ns")
        self._card_search_selection_text.configure(
            yscrollcommand=selection_scrollbar.set
        )

        dialog_buttons = ttk.Frame(popup)
        dialog_buttons.grid(row=4, column=0, padx=12, pady=(0, 12), sticky="e")
        ttk.Button(
            dialog_buttons,
            text="Cancel",
            command=lambda: self._closeCardSearch(popup)
        ).grid(row=0, column=0, padx=(0, 8))
        self._card_search_add_button = ttk.Button(
            dialog_buttons,
            text="Add Cards",
            command=lambda: self._commitCardSearchSelection(popup),
            state="disabled"
        )
        self._card_search_add_button.grid(row=0, column=1)
        popup.protocol("WM_DELETE_WINDOW", lambda: self._closeCardSearch(popup))
        self._card_search_all_results = []
        self._refreshCardSearchSelection()
        name_entry.focus_set()
        return None

    def _closeCardSearch(self, popup):
        """
        Closes the card search popup window if it is currently open and clears the selection.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window to close.

        Returns
        -------
        None

        """
        if popup is self._card_search_popup:
            self._card_search_popup = None
        self._hideCardSearchPreview()
        self._card_search_selected_cards = {}
        self._card_search_active = False
        if hasattr(self, "_card_search_progress_bar"):
            self._card_search_progress_bar.stop()
        popup.destroy()
        return None

    def _runCardSearch(self):
        """
        Performs the actual card search based on the current name fragment, updating the search results asynchronously.

        Returns
        -------
        None

        """
        if self._card_search_active:
            return None

        name_fragment = self._card_search_name_var.get().strip()
        if not name_fragment:
            return None

        popup = self._card_search_popup
        self._card_search_all_results = []
        self._renderCardSearchResults([])
        self._card_search_active = True
        self._card_search_button.configure(state="disabled")
        self._card_search_progress_bar.configure(
            mode="indeterminate",
            maximum=1,
            value=0
        )
        self._card_search_progress_bar.grid()
        self._card_search_progress_bar.start(10)

        def search():
            try:
                results = CardSearch.search_cards(
                    name_fragment,
                    self._card_search_sets,
                    progress_callback=lambda stage, completed, total: (
                        self._card_search_progress.put(
                            (stage, completed, total)
                        )
                    )
                )
                self._card_search_results.put(
                    (popup, name_fragment, results, None)
                )
            except Exception as error:
                self._card_search_results.put(
                    (popup, name_fragment, [], proxies.exception_message(error))
                )

        threading.Thread(target=search, daemon=True).start()
        self._root.after(100, self._pollCardSearchResults)
        return None

    def _pollCardSearchResults(self):
        """
        Polls the card search results queue, updating the UI with the latest results or handling errors.

        Returns
        -------
        None

        """
        if self._card_search_popup is None:
            self._card_search_active = False
            return None
        while True:
            try:
                stage, completed, total = (
                    self._card_search_progress.get_nowait()
                )
            except queue.Empty:
                break
            self._card_search_progress_bar.stop()
            if total > 0:
                self._card_search_progress_bar.configure(
                    mode="determinate",
                    maximum=total,
                    value=completed
                )
            else:
                self._card_search_progress_bar.configure(
                    mode="indeterminate",
                    maximum=1,
                    value=0
                )
                self._card_search_progress_bar.start(10)
        try:
            popup, name_fragment, results, error = (
                self._card_search_results.get_nowait()
            )
        except queue.Empty:
            self._root.after(100, self._pollCardSearchResults)
            return None

        self._card_search_active = False
        if popup is not self._card_search_popup:
            return None
        self._card_search_button.configure(state="normal")
        self._card_search_progress_bar.stop()
        self._card_search_progress_bar.grid_remove()
        current_fragment = self._card_search_name_var.get().strip()
        if name_fragment != current_fragment:
            return None
        if error is not None:
            self._card_search_all_results = []
            self._renderCardSearchResults([])
            messagebox.showerror("Card search failed", error)
            return None
        if not results:
            self._card_search_all_results = []
            self._renderCardSearchResults([])
            return None

        self._card_search_all_results = results
        self._renderCardSearchResults(results)
        return None

    def _filterCardSearchResults(self, _event=None):
        """
        Filters the current card search results based on the user's input, updating the displayed results.

        Parameters
        ----------
        _event : tkinter.Event, optional
            The event triggering the filter, if any.

        Returns
        -------
        None

        """
        if self._card_search_all_results:
            self._renderCardSearchResults(
                self._card_search_all_results
            )
        return None

    def _renderCardSearchResults(self, results):
        """
        Renders the card search results in the UI, creating clickable tiles for each visible result.

        Parameters
        ----------
        results : list
            The list of card search results to display.

        Returns
        -------
        None

        """
        self._hideCardSearchPreview()
        for child in self._card_search_results_frame.winfo_children():
            child.destroy()
        self._card_search_photos = []

        selected_set = self._card_search_set_by_label.get(
            self._card_search_set_var.get()
        )
        if selected_set is None:
            visible_results = results
        else:
            selected_api_ids = set(selected_set["api_set_ids"])
            visible_results = [
                result
                for result in results
                if (result["card"].get("set") or {}).get("id") in selected_api_ids
            ]

        for index, result in enumerate(visible_results):
            card = result["card"]
            set_record = result["set_record"]
            photo = ImageTk.PhotoImage(
                result["thumbnail"],
                master=self._card_search_popup
            )
            self._card_search_photos.append(photo)
            tile = tk.Label(
                self._card_search_results_frame,
                image=photo,
                borderwidth=0,
                padx=0,
                pady=0,
                highlightthickness=0,
                cursor="hand2"
            )
            tile.bind(
                "<Button-1>",
                lambda _event, selected=card, record=set_record: self._selectCardForDecklist(
                    selected,
                    record
                )
            )
            if result["preview_image"] is not None:
                tile.bind(
                    "<Enter>",
                    lambda event, item=result: self._showCardSearchPreview(
                        event,
                        item
                    )
                )
                tile.bind("<Leave>", self._hideCardSearchPreview)
            tile.grid(row=index, column=0, padx=0, pady=0, sticky="nw")
        self._resizeCardSearchGrid()
        self._card_search_results_canvas.yview_moveto(0)
        return len(visible_results)

    def _resizeCardSearchGrid(self, event=None):
        """
        Resizes the card search grid based on the current width of the results canvas, adjusting the number of columns and repositioning tiles.

        Parameters
        ----------
        event : tkinter.Event, optional
            The event triggering the resize, if any.

        Returns
        -------
        None

        """
        canvas_width = (
            event.width
            if event is not None
            else self._card_search_results_canvas.winfo_width()
        )
        if event is not None:
            self._card_search_results_canvas.itemconfigure(
                self._card_search_results_window,
                width=canvas_width
            )
        columns = max(1, canvas_width // 80)
        for index, tile in enumerate(
            self._card_search_results_frame.winfo_children()
        ):
            row, column = divmod(index, columns)
            tile.grid_configure(row=row, column=column)
        return None

    def _scrollCardSearchResults(self, *args):
        """
        Scrolls the card search results canvas based on the provided arguments.

        Parameters
        ----------
        *args : tuple
            Arguments to pass to the canvas yview method.

        Returns
        -------
        None

        """
        self._card_search_results_canvas.yview(*args)
        return None

    def _showCardSearchPreview(self, event, result):
        """
        Shows a preview of the specified card in a hover window near the mouse cursor.

        Parameters
        ----------
        event : tkinter.Event
            The event triggering the preview display, typically a mouse hover event.
        result : dict
            The card search result containing the preview image.

        Returns
        -------
        None

        """
        image = result.get("preview_image")
        if image is None:
            return None
        self._hideCardSearchPreview()

        preview = tk.Toplevel(self._card_search_popup)
        preview.overrideredirect(True)
        photo = ImageTk.PhotoImage(image, master=preview)
        ttk.Label(preview, image=photo).pack()
        preview.update_idletasks()
        x = min(
            event.x_root + 20,
            preview.winfo_screenwidth() - preview.winfo_reqwidth() - 8
        )
        y = min(
            event.y_root + 20,
            preview.winfo_screenheight() - preview.winfo_reqheight() - 8
        )
        preview.geometry("+{}+{}".format(max(0, x), max(0, y)))
        self._card_search_hover_window = preview
        self._card_search_hover_photo = photo
        return None

    def _hideCardSearchPreview(self, _event=None):
        """
        Hides the currently displayed card search preview hover window, if any.

        Parameters
        ----------
        _event : tkinter.Event, optional
            The event triggering the hide action, if any.

        Returns
        -------
        None

        """
        preview = self._card_search_hover_window
        if preview is not None and preview.winfo_exists():
            preview.destroy()
        self._card_search_hover_window = None
        self._card_search_hover_photo = None
        return None

    def _decklistSetCode(self, card, set_record):
        """
        Determines the appropriate set code for a card to be used in the decklist.

        Parameters
        ----------
        card : dict
            The card information.
        set_record : dict
            The set record containing set codes and API IDs.

        Returns
        -------
        str or None
            The set code to use for the decklist, or None if it cannot be determined.

        """
        if set_record is None:
            return None
        if self._decklist_format.get() == proxies.LIMITLESS_FORMAT:
            return set_record.get("limitless_id")
        api_set_id = (card.get("set") or {}).get("id")
        return set_record["ptcgo_code_by_api_id"].get(api_set_id)

    def _selectCardForDecklist(self, card, set_record):
        """
        Selects a card for inclusion in the decklist, handling set codes, API IDs, and validation.

        Parameters
        ----------
        card : dict
            The card information.
        set_record : dict
            The set record containing set codes and API IDs.

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)")
            return None

        set_code = self._decklistSetCode(card, set_record)
        name = str(card.get("name", "")).strip()
        number = str(card.get("number", "")).strip()
        api_card_id = str(card.get("id", "")).strip()
        if not name:
            messagebox.showerror("Cannot add card", "The selected card is missing its name.")
            return None
        if (set_code is None or not number) and not api_card_id:
            messagebox.showerror(
                "Cannot add card",
                "This card has no usable set code or API card ID."
            )
            return None

        fallback_to_api_id = set_code is None or not number
        decklist_set_code = "API" if fallback_to_api_id else set_code
        decklist_number = api_card_id if fallback_to_api_id else number
        line = self._formatCardDecklistLine(
            1,
            name,
            decklist_set_code,
            decklist_number
        )
        parsed_line = CustomCards.parse_line(line)
        if parsed_line is None and not fallback_to_api_id and api_card_id:
            fallback_to_api_id = True
            decklist_set_code = "API"
            decklist_number = api_card_id
            line = self._formatCardDecklistLine(
                1,
                name,
                decklist_set_code,
                decklist_number
            )
            parsed_line = CustomCards.parse_line(line)
        if parsed_line is None:
            messagebox.showerror(
                "Cannot add card",
                "This card's name or identifier cannot be represented in the decklist."
            )
            return None
        _, _, decklist_set_code, decklist_number = parsed_line
        card_key = (decklist_set_code.casefold(), decklist_number.casefold())
        selected = self._card_search_selected_cards.get(card_key)
        if selected is None:
            card_set = card.get("set") or {}
            set_name = (
                (set_record or {}).get("name")
                or card_set.get("name")
                or card_set.get("ptcgoCode")
                or card_set.get("id")
                or "Unknown set"
            )
            selected = {
                "name": name,
                "set_code": decklist_set_code,
                "number": decklist_number,
                "collector_number": number or "Unknown number",
                "set_name": set_name,
                "count": 0
            }
            self._card_search_selected_cards[card_key] = selected
        selected["count"] += 1
        self._refreshCardSearchSelection()
        return None

    @staticmethod
    def _formatCardDecklistLine(count, name, set_code, number):
        """
        STATIC METHOD: Formats a card line for the decklist based on the count, name, set code, and number.

        Parameters
        ----------
        count : int
            The number of copies of the card.
        name : str
            The name of the card.
        set_code : str
            The set code of the card.
        number : str
            The card number within the set.

        Returns
        -------
        str
            The formatted decklist line.

        """
        if set_code == "API":
            return "{} {} API:{}".format(count, name, number)
        return "{} {} {} {}".format(count, name, set_code, number)

    def _refreshCardSearchSelection(self):
        """
        Refreshes the card search selection display, updating the list of selected cards and their counts.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        selection_lines = []
        for selected in self._card_search_selected_cards.values():
            set_label = (
                "{} (API ID)".format(selected["set_name"])
                if selected["set_code"] == "API"
                else "{} ({})".format(selected["set_name"], selected["set_code"])
            )
            selection_line = "{}x {} | {} | {}".format(
                selected["count"],
                selected["name"],
                set_label,
                selected["collector_number"]
            )
            if selected["set_code"] == "API":
                selection_line += " [API ID: {}]".format(selected["number"])
            selection_lines.append(selection_line)

        text = "\n".join(selection_lines) if selection_lines else "No cards selected."
        self._card_search_selection_text.configure(state="normal")
        self._card_search_selection_text.delete("1.0", "end")
        self._card_search_selection_text.insert("1.0", text)
        self._card_search_selection_text.configure(state="disabled")
        self._card_search_add_button.config(
            state="normal" if selection_lines else "disabled"
        )

    def _commitCardSearchSelection(self, popup):
        """
        Commits the currently selected cards from the card search to the decklist, updating counts or adding new lines as necessary.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window containing the card search selection.

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before changing the decklist. (I'm bad at parallelization...)"
            )
            return None

        lines = self._decklist.get("1.0", "end-1c").splitlines()
        for selected in self._card_search_selected_cards.values():
            for index, line in enumerate(lines):
                parsed = CustomCards.parse_line(line)
                if parsed is None:
                    continue
                count, current_name, current_set, current_number = parsed
                if (
                    current_name.casefold() == selected["name"].casefold()
                    and current_set.casefold() == selected["set_code"].casefold()
                    and current_number.casefold() == selected["number"].casefold()
                ):
                    lines[index] = self._formatCardDecklistLine(
                        count + selected["count"],
                        current_name,
                        current_set,
                        current_number
                    )
                    break
            else:
                lines.append(self._formatCardDecklistLine(
                    selected["count"],
                    selected["name"],
                    selected["set_code"],
                    selected["number"]
                ))

        if self._card_search_selected_cards:
            self._decklist.delete("1.0", "end")
            self._decklist.insert("1.0", "\n".join(lines))
            self._collateDecklist()
        self._closeCardSearch(popup)
        return None

    def _changePreviewPage(self, offset):
        """
        Changes the current preview page by the specified offset, updating the display accordingly.

        Parameters
        ----------
        offset : int
            The number of pages to move forward (positive) or backward (negative).

        Returns
        -------
        None

        """
        page_count = self._pdf_generator.get_page_count(
            len(self._preview_cards),
            self._pdf_options
        )
        self._preview_page = min(max(self._preview_page + offset, 0), page_count - 1)
        self._updatePreview()
        return None

    def _clearPreview(self):
        """
        Clears the current preview, resetting the display and internal state.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        self._preview_cards = []
        self._preview_page = 0
        self._preview_render_cache.clear()
        self._preview_canvas.delete("all")
        self._page_number_var.set("1")
        self._page_number_spinbox.config(state="disabled")
        self._page_count_label.config(text="No preview")
        self._previous_button.config(state="disabled")
        self._next_button.config(state="disabled")
        return None

    def uxGeneratePreview(self):
        """
        Generates a preview of the decklist, fetching necessary images and updating the display.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Images are being fetched",
                "Wait for image fetching to finish before generating a preview. (I'm bad at parallelization...)"
            )
            return None

        decklist = self._decklist.get("1.0", "end-1c").strip()
        if not decklist:
            messagebox.showwarning("Empty decklist", "There are no cards to preview. It's technically already done!")
            return None
        decklist_format = self._decklist_format.get()
        if not self._readPDFOptions():
            return None

        try:
            self._preview_cards = self._pdf_generator.get_preview_cards(
                decklist,
                decklist_format
            )
        except ValueError as error:
            messagebox.showwarning("Invalid decklist", str(error))
            return None
        self._preview_page = 0
        self._preview_render_cache.clear()
        self._updatePreview()
        self._status.set(
            "Preview generated. Uncached cards are shown as labeled placeholders."
        )
        return None

    def _updatePreview(self, _event=None):
        """
        Updates the preview display based on the current page, zoom level, and canvas size.

        Parameters
        ----------
        _event : tkinter.Event, optional
            The event triggering the update (default is None).

        Returns
        -------
        None

        """
        if not self._preview_cards:
            return None

        page_count = self._pdf_generator.get_page_count(
            len(self._preview_cards),
            self._pdf_options
        )
        self._preview_page = min(self._preview_page, page_count - 1)
        self._page_number_spinbox.config(to=page_count, state="normal")
        self._page_number_var.set(str(self._preview_page + 1))
        self._page_count_label.config(text="of {}".format(page_count))
        self._previous_button.config(state="normal" if self._preview_page > 0 else "disabled")
        self._next_button.config(state="normal" if self._preview_page + 1 < page_count else "disabled")

        canvas_width = self._preview_canvas.winfo_width()
        canvas_height = self._preview_canvas.winfo_height()
        if canvas_width <= 1 or canvas_height <= 1:
            return None

        max_width = max(1, round((canvas_width - 24) * self._preview_zoom))
        max_height = max(1, round((canvas_height - 24) * self._preview_zoom))
        border_extension_overrides = (
            self._pdf_generator.get_border_extension_overrides()
        )
        cards_per_page = self._pdf_generator.get_page_layout(self._pdf_options)[2]
        front_page_index = (
            self._preview_page // 2
            if self._pdf_options.card_backs
            else self._preview_page
        )
        start = front_page_index * cards_per_page
        page_cards = self._preview_cards[start:start + cards_per_page]
        cache_key = (
            self._preview_page,
            canvas_width,
            canvas_height,
            self._preview_zoom,
            tuple(sorted(Workspace.serialize_pdf_options(self._pdf_options).items())),
            tuple(sorted(border_extension_overrides.items())),
            tuple(
                (
                    card.get("name"),
                    card.get("set_code"),
                    card.get("number"),
                    card.get("image_url")
                )
                for card in page_cards
            )
        )
        page_image = self._preview_render_cache.get(cache_key)
        if page_image is None:
            page_image = self._pdf_generator.get_preview_image(
                self._preview_cards,
                self._preview_page,
                self._pdf_options,
                max_width,
                max_height,
                border_extension_overrides,
                self._pdf_generator._print_image_cache
            )
            self._preview_render_cache[cache_key] = page_image
            while len(self._preview_render_cache) > 6:
                self._preview_render_cache.popitem(last=False)
        else:
            self._preview_render_cache.move_to_end(cache_key)

        self._preview_photo = ImageTk.PhotoImage(page_image, master=self._preview_canvas)
        self._preview_canvas.delete("all")
        image_x = max(0, (canvas_width - page_image.width) // 2)
        image_y = max(0, (canvas_height - page_image.height) // 2)
        self._preview_canvas.create_image(
            image_x,
            image_y,
            image=self._preview_photo,
            anchor="nw"
        )
        self._preview_canvas.configure(
            scrollregion=(
                0,
                0,
                max(canvas_width, image_x + page_image.width),
                max(canvas_height, image_y + page_image.height)
            )
        )
        return None

    def _changePreviewZoom(self, offset):
        """
        Changes the preview zoom level by the specified offset, updating the display accordingly.

        Parameters
        ----------
        offset : float
            The amount to change the zoom level by.

        Returns
        -------
        None

        """
        self._preview_zoom = min(3.0, max(0.5, self._preview_zoom + offset))
        self._preview_zoom_label_var.set(
            "Fit" if self._preview_zoom == 1.0 else "{}%".format(
                round(self._preview_zoom * 100)
            )
        )
        self._updatePreview()
        return None

    def _resetPreviewZoom(self):
        """
        Resets the preview zoom level to the default (fit) and updates the display accordingly.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        self._preview_zoom = 1.0
        self._preview_zoom_label_var.set("Fit")
        self._updatePreview()
        return None

    def uxSelectBorderExtensions(self):
        """
        Opens a popup window allowing the user to select cards for corner extension.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before changing card corner extensions."
            )
            return None

        decklist = self._decklist.get("1.0", "end-1c").strip()
        decklist_format = self._decklist_format.get()

        if (
            self._border_extension_window is not None
            and self._border_extension_window.winfo_exists()
        ):
            self._border_extension_window.lift()
            return None

        items = self._pdf_generator.get_border_extension_items(
            decklist,
            decklist_format
        )
        if not items:
            messagebox.showinfo(
                "No cards in decklist",
                "No valid card lines were found in the current decklist."
            )
            return None

        popup = tk.Toplevel(self._root)
        self._border_extension_window = popup
        popup.title("Select Cards for Corner Extension")
        popup.geometry("560x440")
        popup.transient(self._root)
        popup.resizable(False, False)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(2, weight=1)

        ttk.Label(
            popup,
            text=(
                "{} unique cards. Auto-detected square-corner cards are checked. "
                "Check or uncheck any card; the choice applies to every copy."
            ).format(len(items)),
            wraplength=520
        ).grid(row=0, column=0, padx=12, pady=10, sticky="w")

        auto_flagged_only_var = tk.BooleanVar(master=popup, value=False)
        ttk.Checkbutton(
            popup,
            text="Show only auto-flagged cards",
            variable=auto_flagged_only_var,
            command=lambda: render_card_list()
        ).grid(row=1, column=0, padx=12, pady=(0, 8), sticky="w")

        list_panel = ttk.Frame(popup)
        list_panel.grid(row=2, column=0, padx=12, pady=(0, 8), sticky="nsew")
        list_panel.columnconfigure(0, weight=1)
        list_panel.rowconfigure(0, weight=1)
        card_canvas = tk.Canvas(list_panel, highlightthickness=0)
        card_canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            list_panel,
            orient="vertical",
            command=card_canvas.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        card_canvas.configure(yscrollcommand=scrollbar.set)
        card_list = ttk.Frame(card_canvas)
        list_window = card_canvas.create_window(
            (0, 0),
            window=card_list,
            anchor="nw"
        )

        def update_card_list_scroll_region(_event=None):
            """
            Updates the scroll region of the card list canvas to encompass all its contents.

            Parameters
            ----------
            _event : tkinter.Event, optional
                The event triggering the update (default is None).

            Returns
            -------
            None

            """
            card_canvas.configure(scrollregion=card_canvas.bbox("all"))

        def resize_card_list(event):
            """
            Resizes the card list canvas to match the width of the event and updates the scroll region.

            Parameters
            ----------
            event : tkinter.Event
                The event triggering the resize.

            Returns
            -------
            None

            """
            card_canvas.itemconfigure(list_window, width=event.width)
            update_card_list_scroll_region()

        card_canvas.bind("<Configure>", resize_card_list)
        card_list.bind("<Configure>", update_card_list_scroll_region)

        selection_vars = {
            item["card_key"]: tk.BooleanVar(
                master=popup,
                value=item["enabled"]
            )
            for item in items
        }
        card_checkbuttons = []

        def render_card_list():
            for checkbutton in card_checkbuttons:
                checkbutton.destroy()
            card_checkbuttons.clear()
            visible_items = [
                item for item in items
                if not auto_flagged_only_var.get() or item["detected"]
            ]
            for index, item in enumerate(visible_items):
                detection_label = (
                    " (selection saved until image fetch)"
                    if not item["image_url"]
                    else " (auto-detected)" if item["detected"]
                    else ""
                )
                checkbutton = ttk.Checkbutton(
                    card_list,
                    text="{}x {} ({} {}){}".format(
                        item["count"],
                        item["name"],
                        item["set_code"],
                        item["number"],
                        detection_label
                    ),
                    variable=selection_vars[item["card_key"]],
                    state="normal"
                )
                checkbutton.grid(
                    row=index,
                    column=0,
                    padx=8,
                    pady=2,
                    sticky="w"
                )
                card_checkbuttons.append(checkbutton)
            update_card_list_scroll_region()

        render_card_list()

        popup.update_idletasks()
        card_canvas.itemconfigure(list_window, width=card_canvas.winfo_width())
        update_card_list_scroll_region()

        def close_popup():
            """
            Closes the border extension selection popup, releasing its grab and destroying it.

            Parameters
            ----------
            None

            Returns
            -------
            None

            """ 
            self._border_extension_window = None
            popup.grab_release()
            popup.destroy()

        def apply_selections():
            """
            Applies the selected border extension overrides to the PDF generator and updates the preview if available.

            Parameters
            ----------
            None

            Returns
            -------
            None

            """
            self._pdf_generator.set_border_extension_overrides({
                card_key: variable.get()
                for card_key, variable in selection_vars.items()
            })
            self._updateWindowTitle()
            if self._preview_cards:
                self._updatePreview()
                self._status.set("Card corner extension selections updated.")
            else:
                self._status.set(
                    "Card corner selections saved; fetch images or generate a preview to apply them."
                )
            close_popup()

        buttons = ttk.Frame(popup)
        buttons.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="e")
        apply_button = ttk.Button(buttons, text="Apply", command=apply_selections)
        apply_button.grid(
            row=0, column=0, padx=(0, 6)
        )
        self._bindEnterToButton(popup, apply_button)
        ttk.Button(buttons, text="Cancel", command=close_popup).grid(
            row=0, column=1
        )
        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.grab_set()
        return None

    def _selectPreviewPage(self):
        """
        Selects the preview page based on the current page number input and updates the preview display.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if not self._preview_cards:
            return None
        try:
            page_number = int(self._page_number_var.get())
        except ValueError:
            return None
        page_count = self._pdf_generator.get_page_count(
            len(self._preview_cards),
            self._pdf_options
        )
        self._preview_page = min(max(page_number - 1, 0), page_count - 1)
        self._updatePreview()
        return None

    def _refreshApiKeyMenu(self):
        """
        Refreshes the API key menu to reflect the current API key status.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        has_api_key = proxies.has_api_key()
        if self._api_key_menu is not None:
            self._api_key_menu.entryconfigure(
                0,
                label="API key is entered." if has_api_key else "No API key entered."
            )
            self._api_key_menu.entryconfigure(
                2,
                label="Change API Key..." if has_api_key else "Enter API Key..."
            )
        return None

    @staticmethod
    def _recentWorkspacesFile():
        """
        Returns the local persistence path for recent workspaces.

        Returns
        -------
        str
            The path to the recent-workspaces JSON file.
        """
        return os.path.join(
            os.path.dirname(proxies.CARD_LOOKUP_CACHE_PATH),
            "recent_workspaces.json"
        )

    def _loadRecentWorkspaces(self):
        """
        Loads and normalizes up to three recent workspace paths.

        Returns
        -------
        list of str
            Recent workspace paths, newest first.
        """
        try:
            with open(self._recentWorkspacesFile(), "r", encoding="utf-8") as file:
                workspaces = json.load(file)
        except FileNotFoundError:
            return []
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            messagebox.showwarning(
                "Recent workspaces unavailable",
                "Could not read recent workspaces: {}".format(error)
            )
            return []

        if not isinstance(workspaces, list) or any(
            not isinstance(path, str) or not path.strip()
            for path in workspaces
        ):
            messagebox.showwarning(
                "Recent workspaces unavailable",
                "The saved recent-workspaces list is invalid."
            )
            return []

        recent_workspaces = []
        seen_paths = set()
        for path in workspaces:
            absolute_path = os.path.abspath(os.path.expanduser(path))
            relative_path = Workspace.relative_path(absolute_path)
            normalized_path = os.path.normcase(absolute_path)
            if normalized_path in seen_paths:
                continue
            seen_paths.add(normalized_path)
            recent_workspaces.append(relative_path)
        return recent_workspaces[:3]

    def _saveRecentWorkspaces(self):
        """
        Persists the current recent-workspace list.

        Returns
        -------
        None
        """
        recent_workspaces_file = self._recentWorkspacesFile()
        try:
            os.makedirs(os.path.dirname(recent_workspaces_file), exist_ok=True)
            with open(recent_workspaces_file, "w", encoding="utf-8") as file:
                json.dump(self._recent_workspaces, file, indent=2)
        except (OSError, UnicodeError) as error:
            messagebox.showwarning(
                "Recent workspaces unavailable",
                "Could not save recent workspaces: {}".format(error)
            )
        return None

    def _recordRecentWorkspace(self, path):
        """
        Adds a workspace to the front of the persisted recent-workspace list.

        Parameters
        ----------
        path : str
            The workspace path to record.

        Returns
        -------
        None
        """
        absolute_path = os.path.abspath(os.path.expanduser(path))
        relative_path = Workspace.relative_path(absolute_path)
        normalized_path = os.path.normcase(absolute_path)
        recent_workspaces = [
            recent_path
            for recent_path in getattr(self, "_recent_workspaces", [])
            if os.path.normcase(os.path.abspath(recent_path)) != normalized_path
        ]
        self._recent_workspaces = [relative_path] + recent_workspaces[:2]
        self._saveRecentWorkspaces()
        self._refreshRecentWorkspaceMenu()
        return None

    def _refreshRecentWorkspaceMenu(self):
        """
        Rebuilds the recent-workspace submenu from the current path list.

        Returns
        -------
        None
        """
        menu = getattr(self, "_recent_workspace_menu", None)
        if menu is None:
            return None
        last_index = menu.index("end")
        if last_index is not None:
            menu.delete(0, last_index)
        if not self._recent_workspaces:
            menu.add_command(label="No recent workspaces", state="disabled")
            return None
        for path in self._recent_workspaces:
            menu.add_command(
                label=os.path.basename(path),
                command=lambda workspace_path=path: self._loadWorkspace(
                    workspace_path
                )
            )
        return None

    def uxSaveWorkspace(self):
        """
        Saves the current workspace to the existing workspace file, or prompts for a new file if none exists.

        Parameters
        ----------
        None

        Returns
        -------
        bool or None
            True if the workspace was successfully saved, False if the save failed, or None if generation is in progress.

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before saving the workspace."
            )
            return None
        if self._workspace_file is None:
            return self.uxSaveWorkspaceAs()
        return self._writeWorkspace(self._workspace_file)

    def uxSaveWorkspaceAs(self):
        """
        Prompts the user to select a file location and saves the current workspace to that file.

        Parameters
        ----------
        None

        Returns
        -------
        bool or None
            True if the workspace was successfully saved, False if the save failed, or None if generation is in progress.

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before saving the workspace."
            )
            return None
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=(("ProxyPrintGUI workspaces", "*.txt"), ("All files", "*.*"))
        )
        if not path:
            return False
        path = Workspace.relative_path(path)
        if self._writeWorkspace(path):
            self._workspace_file = path
            self._updateWindowTitle()
            return True
        return False

    def _writeWorkspace(self, path):
        """
        Writes the current workspace state to the specified file path.

        Parameters
        ----------
        path : str
            The file path where the workspace should be saved.

        Returns
        -------
        bool
            True if the workspace was successfully written, False otherwise.

        """
        self._collateDecklist()
        decklist = self._decklist.get("1.0", "end-1c").strip()
        decklist_format = self._decklist_format.get()
        if decklist_format not in (proxies.LIMITLESS_FORMAT, proxies.PTCGO_FORMAT):
            messagebox.showwarning("Unsupported format", "Choose a supported decklist format. If you need another format, open a feature request.")
            return False
        if not self._readPDFOptions():
            return False

        try:
            manifest = {
                "version": Workspace.WORKSPACE_VERSION,
                "decklist": decklist,
                "decklist_format": decklist_format,
                "pdf_options": Workspace.serialize_pdf_options(self._pdf_options),
                "border_extension_selections": (
                    Workspace.serialize_border_extension_selections(
                        self._pdf_generator.get_border_extension_selections()
                    )
                )
            }
            Workspace.write_workspace(path, manifest)
        except (OSError, TypeError, ValueError, RuntimeError) as error:
            messagebox.showerror("Save workspace failed", str(error))
            return False
        self._recordRecentWorkspace(path)
        self._last_saved_workspace_state = self._captureWorkspaceState()
        self._updateWindowTitle()
        self._status.set("Workspace saved to {}.".format(path))
        return True

    def uxLoadWorkspace(self):
        """
        Prompts the user to select a workspace file and loads its state into the application.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before loading a workspace."
            )
            return None
        path = filedialog.askopenfilename(
            filetypes=(("ProxyPrintGUI workspaces", "*.txt"), ("All files", "*.*"))
        )
        if not path:
            return None

        path = Workspace.relative_path(path)
        return self._loadWorkspace(path)

    def _loadWorkspace(self, path):
        """
        Loads a workspace file after validating its stored options and data.

        Parameters
        ----------
        path : str
            The workspace file to load.

        Returns
        -------
        None
            Returns ``None`` after loading or reporting a load failure.
        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before loading a workspace."
            )
            return None

        path = Workspace.relative_path(path)
        try:
            manifest = Workspace.read_workspace(path)
            decklist_format = manifest["decklist_format"]
            if decklist_format not in (proxies.LIMITLESS_FORMAT, proxies.PTCGO_FORMAT):
                raise ValueError("Workspace uses an unsupported decklist format.")
            options = Workspace.deserialize_pdf_options(manifest["pdf_options"])
            workspace_directory = os.path.dirname(os.path.abspath(path))
            options.card_back_file = Workspace.resolve_path(
                options.card_back_file,
                workspace_directory
            )
            border_extension_selections = (
                Workspace.deserialize_border_extension_selections(
                    manifest.get("border_extension_selections", [])
                )
            )
            self._pdf_generator.get_page_layout(options)
            if options.card_backs and (
                not options.card_back_file
                or not os.path.isfile(
                    CustomCards.resolve_image_path(options.card_back_file)
                )
            ):
                raise ValueError(
                    "The workspace card-back image cannot be found: {}".format(
                        options.card_back_file or ""
                    )
                )
        except (OSError, TypeError, ValueError, RuntimeError, KeyError) as error:
            messagebox.showerror("Load workspace failed", str(error))
            return None

        self._decklist.configure(state="normal")
        self._decklist.delete("1.0", "end")
        self._decklist.insert("1.0", manifest["decklist"])
        self._decklist.edit_modified(False)
        self._collateDecklist()
        self._decklist_format.set(decklist_format)
        self._pdf_options = options
        self._setPDFOptionVariables()
        self._pdf_generator.clear_border_extension_overrides()
        self._pdf_generator.set_border_extension_overrides(
            border_extension_selections
        )
        self._workspace_file = path
        self._recordRecentWorkspace(path)
        self._fetched_decklist = None
        self._fetched_decklist_format = None
        self._clearPreview()
        self._last_saved_workspace_state = self._captureWorkspaceState()
        self._updateWindowTitle()
        self._status.set("Workspace loaded. Fetch images to prepare this decklist.")
        return None

    def uxNewWorkspace(self):
        """
        Initiates the creation of a new workspace, prompting the user to save changes if necessary.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo(
                "Generation in progress",
                "Wait for generation to finish before starting a new workspace."
            )
            return None

        if not self._workspaceIsModifiedFromDefaults():
            return self._resetWorkspaceToDefaults()

        choice = self._promptNewWorkspaceSaveChoice()
        if choice is None:
            return None
        return self._handleNewWorkspaceSaveChoice(choice)

    def _workspaceIsModifiedFromDefaults(self):
        """
        Checks if the current workspace has been modified from its default state.

        Parameters
        ----------
        None

        Returns
        -------
        bool
            True if the workspace has been modified, False otherwise.

        """
        if self._decklist.get("1.0", "end-1c").strip():
            return True
        if self._decklist_format.get() != proxies.LIMITLESS_FORMAT:
            return True

        try:
            options = (
                self._buildPDFOptionsFromControls()
                if hasattr(self, "_paper_var")
                else self._pdf_options
            )
            if Workspace.serialize_pdf_options(options) != (
                Workspace.serialize_pdf_options(PDFOptions())
            ):
                return True
        except (KeyError, StopIteration, TypeError, ValueError):
            return True

        if any(
            item["enabled"] != item["detected"]
            for item in self._pdf_generator.get_border_extension_items(
                self._decklist.get("1.0", "end-1c").strip(),
                self._decklist_format.get()
            )
        ):
            return True
        return False

    def _promptNewWorkspaceSaveChoice(self):
        """
        Prompts the user to choose whether to save changes before starting a new workspace.

        Parameters
        ----------
        None

        Returns
        -------
        str or None
            The user's choice: "workspace", "pdf", "both", "neither", or None if the dialog was closed.

        """
        return self._promptSaveChoice(
            "New Workspace",
            "Save changes before starting a new workspace?"
        )

    def _promptSaveChoice(self, title, prompt_text):
        """
        Displays a dialog prompting the user to choose how to save changes.

        Parameters
        ----------
        title : str
            The title of the dialog window.
        prompt_text : str
            The message displayed to the user.

        Returns
        -------
        str or None
            The user's choice: "workspace", "pdf", "both", "neither", or None if the dialog was closed.

        """
        popup = tk.Toplevel(self._root)
        popup.title(title)
        popup.transient(self._root)
        popup.resizable(False, False)
        popup.columnconfigure(0, weight=1)
        popup.columnconfigure(1, weight=1)
        choice = {"value": None}

        ttk.Label(
            popup,
            text=prompt_text
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(16, 12))

        buttons = (
            ("Save Workspace", "workspace", 1, 0),
            ("Save PDF", "pdf", 1, 1),
            ("Save Both", "both", 2, 0),
            ("Neither", "neither", 2, 1)
        )

        def select_choice(value):
            """
            Sets the user's choice and closes the popup.

            Parameters
            ----------
            value : str
                The choice selected by the user.

            Returns
            -------
            None

            """
            choice["value"] = value
            popup.destroy()

        for label, value, row, column in buttons:
            ttk.Button(
                popup,
                text=label,
                command=lambda selected=value: select_choice(selected)
            ).grid(row=row, column=column, padx=8, pady=5, sticky="ew")
        ttk.Button(
            popup,
            text="Cancel",
            command=popup.destroy
        ).grid(row=3, column=0, columnspan=2, padx=8, pady=(5, 12))
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)
        popup.grab_set()
        self._root.wait_window(popup)
        return choice["value"]

    def _handleNewWorkspaceSaveChoice(self, choice):
        """
        Handles the user's choice for saving changes before starting a new workspace.

        Parameters
        ----------
        choice : str or None
            The user's choice: "workspace", "pdf", "both", "neither", or None if the dialog was closed.

        Returns
        -------
        bool or None
            True if the workspace was successfully reset, False if the operation was canceled, or None if further actions are required.

        """
        if choice in ("workspace", "both") and not self.uxSaveWorkspace():
            return None
        if choice in ("pdf", "both"):
            self._new_workspace_after_pdf = True
            self.uxSavePDFAs()
            if not self._generation_active:
                self._new_workspace_after_pdf = False
            return None
        if choice == "neither" or choice == "workspace":
            return self._resetWorkspaceToDefaults()
        return None

    def _resetWorkspaceToDefaults(self):
        """
        Resets the workspace to its default state.

        Parameters
        ----------
        None

        Returns
        -------
        bool
            True if the workspace was successfully reset, False if the operation was canceled.

        """
        if self._generation_active:
            return False

        self._cancelDecklistCollation()
        if self._card_search_popup is not None:
            if self._card_search_popup.winfo_exists():
                self._closeCardSearch(self._card_search_popup)
            else:
                self._card_search_popup = None
        if self._custom_card_popup is not None:
            if self._custom_card_popup.winfo_exists():
                self._closeCustomCardPopup(self._custom_card_popup)
            else:
                self._custom_card_popup = None
        if (
            self._border_extension_window is not None
            and self._border_extension_window.winfo_exists()
        ):
            self._border_extension_window.grab_release()
            self._border_extension_window.destroy()
        self._border_extension_window = None
        advanced_window = getattr(self, "_advanced_options_window", None)
        if advanced_window is not None and advanced_window.winfo_exists():
            self._closeAdvancedPDFOptions(advanced_window)

        self._decklist.configure(state="normal")
        self._decklist.delete("1.0", "end")
        self._decklist.insert("1.0", "")
        self._decklist.edit_modified(False)
        self._decklist_format.set(proxies.LIMITLESS_FORMAT)
        self._pdf_options = PDFOptions()
        self._setPDFOptionVariables()
        self._pdf_generator.clear_border_extension_overrides()
        self._workspace_file = None
        self._new_workspace_after_pdf = False
        self._fetched_decklist = None
        self._fetched_decklist_format = None
        self._preview_zoom = 1.0
        self._preview_render_cache.clear()
        self._preview_cards = []
        self._preview_page = 0
        if hasattr(self, "_preview_zoom_label_var"):
            self._preview_zoom_label_var.set("Fit")
        self._clearPreview()
        self._last_saved_workspace_state = self._captureWorkspaceState()
        self._updateWindowTitle()
        self._status.set("New workspace created.")
        return True

    def uxSetApiKey(self):
        """
        Opens a dialog to set an API key for the current session.

        Parameters
        ----------
        None

        Returns
        -------
        None

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing API settings.")
            return None

        popup = tk.Toplevel(self._root)
        popup.title("Set Pokémon TCG API key")
        popup.transient(self._root)
        popup.resizable(False, False)
        ttk.Label(
            popup,
            text="Enter an API key for this session:"
        ).grid(row=0, column=0, padx=12, pady=(12, 4), sticky="w")
        api_key = tk.StringVar(master=popup)
        entry = ttk.Entry(popup, textvariable=api_key, show="*", width=42)
        entry.grid(row=1, column=0, padx=12, pady=4, sticky="ew")

        def save_key():
            """
            Saves the API key entered by the user and closes the popup.

            Parameters
            ----------
            None

            Returns
            -------
            None

            """
            value = api_key.get().strip()
            if not value:
                messagebox.showwarning("API key", "Enter an API key before applying it.")
                return
            proxies.configure_api_key(value)
            popup.destroy()
            self._refreshApiKeyMenu()
            messagebox.showinfo(
                "API key",
                "The API key is active for this session and was not saved to disk."
            )

        apply_button = ttk.Button(popup, text="Apply", command=save_key)
        apply_button.grid(
            row=2, column=0, padx=12, pady=(8, 12), sticky="e"
        )
        self._bindEnterToButton(popup, apply_button)
        entry.focus_set()
        return None

    def uxSavePDF(self):
        """
        Event handler for Save PDF menu bar item.

        Returns
        -------
        None.

        """
        output_file = self._getPDFOutputPath()
        if self._workspace_file:
            self._pdf_options.output_file = output_file
        return self._startGeneration(output_file)

    def _getPDFOutputPath(self):
        """
        Determines the output path for the PDF file.

        Returns
        -------
        str
            The path to the PDF file.

        """
        if self._workspace_file:
            return os.path.splitext(self._workspace_file)[0] + ".pdf"
        return self._pdf_options.output_file

    def uxOpenPDF(self):
        """
        Event handler for Open PDF menu bar item.

        Returns
        -------
        None.

        """
        output_file = self._getPDFOutputPath()
        if not output_file or not os.path.isfile(output_file):
            messagebox.showwarning(
                "PDF not found",
                "Export the PDF before opening it."
            )
            return None
        try:
            os.startfile(os.path.abspath(output_file))
        except OSError as error:
            messagebox.showerror("Could not open PDF", str(error))
        return None

    def uxSavePDFAs(self):
        """
        Event handler for Save PDF As menu bar item.

        Returns
        -------
        None.

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for the current PDF to finish saving. Apologies for it being slow...")
            return None
        output_file = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=(("PDF files", "*.pdf"), ("All files", "*.*"))
        )
        if not output_file:
            return None
        output_file = Workspace.relative_path(output_file)
        self._pdf_options.output_file = output_file
        return self._startGeneration(output_file)

    def uxResetPDFOptions(self):
        """
        Event handler for resetting PDF options to their default values.

        Returns
        -------
        None.

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing PDF options.")
            return None

        self._pdf_options = PDFOptions()
        if hasattr(self, "_paper_var"):
            self._setPDFOptionVariables()
        advanced_window = getattr(self, "_advanced_options_window", None)
        if advanced_window is not None and advanced_window.winfo_exists():
            self._closeAdvancedPDFOptions(advanced_window)
        messagebox.showinfo("PDF options", "PDF options have been reset to their defaults.")
        return None

    ### GUI INITIALIZATION FUNCTIONS ###
    def uxInitialize(self):
        """
        Initialize the application by calling the menu bar, layout, and mainloop functions.

        Returns
        -------
        None.

        """
        ### ADD MENU BAR AND PANELS FOR INITiALIZATION ###
        self.uxFileMenu()
        self.uxLayout()
        self._root.state("zoomed")
        self._root.mainloop()
        return None

    def _createPDFOptionVariables(self):
        """
        Create Tkinter variables for all PDF options.

        Returns
        -------
        None.

        """
        self._margin_var = tk.StringVar(master=self._root)
        self._left_margin_var = tk.StringVar(master=self._root)
        self._right_margin_var = tk.StringVar(master=self._root)
        self._top_margin_var = tk.StringVar(master=self._root)
        self._bottom_margin_var = tk.StringVar(master=self._root)
        self._horizontal_spacing_var = tk.StringVar(master=self._root)
        self._vertical_spacing_var = tk.StringVar(master=self._root)
        self._orientation_var = tk.StringVar(master=self._root)
        self._paper_var = tk.StringVar(master=self._root)
        self._card_width_var = tk.StringVar(master=self._root)
        self._card_height_var = tk.StringVar(master=self._root)
        self._cards_per_page_var = tk.StringVar(master=self._root)
        self._autofit_var = tk.BooleanVar(master=self._root)
        self._print_proxy_text_var = tk.BooleanVar(master=self._root)
        self._proxy_text_var = tk.StringVar(master=self._root)
        self._proxy_text_bold_var = tk.BooleanVar(master=self._root)
        self._proxy_text_italic_var = tk.BooleanVar(master=self._root)
        self._proxy_text_color_var = tk.StringVar(master=self._root)
        self._proxy_text_font_size_var = tk.StringVar(master=self._root)
        self._proxy_text_justification_var = tk.StringVar(master=self._root)
        self._saturation_var = tk.StringVar(master=self._root)
        self._brightness_var = tk.StringVar(master=self._root)
        self._contrast_var = tk.StringVar(master=self._root)
        self._red_var = tk.StringVar(master=self._root)
        self._green_var = tk.StringVar(master=self._root)
        self._blue_var = tk.StringVar(master=self._root)
        self._card_backs_var = tk.BooleanVar(master=self._root)
        self._card_back_file_var = tk.StringVar(master=self._root)
        self._card_back_flip_edge_var = tk.StringVar(master=self._root)
        self._card_back_text_var = tk.StringVar(master=self._root)
        self._card_back_text_bold_var = tk.BooleanVar(master=self._root)
        self._card_back_text_italic_var = tk.BooleanVar(master=self._root)
        self._card_back_text_color_var = tk.StringVar(master=self._root)
        self._card_back_text_font_size_var = tk.StringVar(master=self._root)
        self._card_back_text_justification_var = tk.StringVar(master=self._root)
        self._setPDFOptionVariables()
        self._page_capacity_status = tk.StringVar(master=self._root)
        for variable in (
            self._left_margin_var,
            self._right_margin_var,
            self._top_margin_var,
            self._bottom_margin_var,
            self._horizontal_spacing_var,
            self._vertical_spacing_var,
            self._orientation_var,
            self._paper_var,
            self._card_width_var,
            self._card_height_var,
            self._cards_per_page_var,
            self._autofit_var
        ):
            variable.trace_add("write", self._refreshPageCapacity)
        self._margin_var.trace_add("write", self._applyUniformMargin)
        for variable in (
            self._margin_var,
            self._left_margin_var,
            self._right_margin_var,
            self._top_margin_var,
            self._bottom_margin_var,
            self._horizontal_spacing_var,
            self._vertical_spacing_var,
            self._orientation_var,
            self._paper_var,
            self._card_width_var,
            self._card_height_var,
            self._cards_per_page_var,
            self._autofit_var,
            self._print_proxy_text_var,
            self._proxy_text_var,
            self._proxy_text_bold_var,
            self._proxy_text_italic_var,
            self._proxy_text_color_var,
            self._proxy_text_font_size_var,
            self._proxy_text_justification_var,
            self._saturation_var,
            self._brightness_var,
            self._contrast_var,
            self._red_var,
            self._green_var,
            self._blue_var,
            self._card_backs_var,
            self._card_back_file_var,
            self._card_back_flip_edge_var,
            self._card_back_text_var,
            self._card_back_text_bold_var,
            self._card_back_text_italic_var,
            self._card_back_text_color_var,
            self._card_back_text_font_size_var,
            self._card_back_text_justification_var
        ):
            variable.trace_add("write", self._updateWindowTitle)
        self._advanced_options_window = None
        self._refreshing_page_capacity = False
        self._syncing_autofit_values = False
        self._main_autofit_controls = []
        self._advanced_autofit_controls = []
        self._refreshPageCapacity()

    def _setPDFOptionVariables(self):
        """
        Set the Tkinter variables to reflect the current PDF options.

        Returns
        -------
        None.

        """
        options = self._pdf_options
        self._syncing_margin_vars = True
        self._left_margin_var.set("{:.2f}".format(options.left_margin / inch))
        self._right_margin_var.set("{:.2f}".format(options.right_margin / inch))
        self._top_margin_var.set("{:.2f}".format(options.top_margin / inch))
        self._bottom_margin_var.set("{:.2f}".format(options.bottom_margin / inch))
        self._margin_var.set("{:.2f}".format(
            (
                options.left_margin + options.right_margin
                + options.top_margin + options.bottom_margin
            ) / (4 * inch)
        ))
        self._syncing_margin_vars = False
        self._horizontal_spacing_var.set("{:.2f}".format(options.horizontal_spacing / inch))
        self._vertical_spacing_var.set("{:.2f}".format(options.vertical_spacing / inch))
        self._orientation_var.set(options.orientation)
        self._paper_var.set(options.paper.name)
        self._card_width_var.set("{:.2f}".format(options.card_width / inch))
        self._card_height_var.set("{:.2f}".format(options.card_height / inch))
        self._cards_per_page_var.set(str(options.cards_per_page))
        self._autofit_var.set(options.autofit)
        self._print_proxy_text_var.set(options.print_proxy_text)
        self._proxy_text_var.set(options.proxy_text)
        self._proxy_text_bold_var.set(options.proxy_text_bold)
        self._proxy_text_italic_var.set(options.proxy_text_italic)
        self._proxy_text_color_var.set(options.proxy_text_color)
        self._proxy_text_font_size_var.set(str(options.proxy_text_font_size))
        self._proxy_text_justification_var.set(
            options.proxy_text_justification.title()
        )
        self._saturation_var.set(str(options.saturation))
        self._brightness_var.set(str(options.brightness))
        self._contrast_var.set(str(options.contrast))
        self._red_var.set(str(options.red))
        self._green_var.set(str(options.green))
        self._blue_var.set(str(options.blue))
        self._card_backs_var.set(options.card_backs)
        self._card_back_file_var.set(
            options.card_back_file or DEFAULT_CARD_BACK_FILE
        )
        self._card_back_flip_edge_var.set(options.card_back_flip_edge.title())
        self._card_back_text_var.set(options.card_back_text)
        self._card_back_text_bold_var.set(options.card_back_text_bold)
        self._card_back_text_italic_var.set(options.card_back_text_italic)
        self._card_back_text_color_var.set(options.card_back_text_color)
        self._card_back_text_font_size_var.set(
            str(options.card_back_text_font_size)
        )
        self._card_back_text_justification_var.set(
            options.card_back_text_justification.title()
        )

    def _applyUniformMargin(self, *_args):
        """
        Apply the uniform margin value to all individual margin variables.

        Parameters
        ----------
        *_args : tuple
            Additional arguments passed by Tkinter event bindings (ignored).

        Returns
        -------
        None.

        """
        if (
            getattr(self, "_syncing_margin_vars", False)
            or getattr(self, "_syncing_autofit_values", False)
        ):
            return None
        margin = self._margin_var.get()
        for variable in (
            self._left_margin_var,
            self._right_margin_var,
            self._top_margin_var,
            self._bottom_margin_var
        ):
            variable.set(margin)
        return None

    def _refreshPageCapacity(self, *_args):
        """
        Refresh the page capacity based on the current PDF options and update
        the relevant Tkinter controls.

        Parameters
        ----------
        *_args : tuple
            Additional arguments passed by Tkinter event bindings (ignored).

        Returns
        -------
        None.

        """
        if getattr(self, "_refreshing_page_capacity", False):
            return None
        self._refreshing_page_capacity = True
        try:
            autofit = self._autofit_var.get()
            self._setAutofitControlStates(autofit)
            options = self._buildPDFOptionsFromControls()
            columns, rows, capacity, _ = self._pdf_generator.get_page_layout(
                options
            )
            cards_per_page_spinbox = getattr(
                self,
                "_cards_per_page_spinbox",
                None
            )
            if cards_per_page_spinbox is not None:
                cards_per_page_spinbox.configure(to=max(1, capacity))
            if options.autofit:
                (
                    _,
                    _,
                    horizontal_spacing,
                    vertical_spacing,
                    left_margin,
                    right_margin,
                    top_margin,
                    bottom_margin
                ) = self._pdf_generator.get_effective_geometry(options)
                self._syncing_autofit_values = True
                for variable, value in (
                    (self._cards_per_page_var, capacity),
                    (self._horizontal_spacing_var, horizontal_spacing / inch),
                    (self._vertical_spacing_var, vertical_spacing / inch),
                    (self._left_margin_var, left_margin / inch),
                    (self._right_margin_var, right_margin / inch),
                    (self._top_margin_var, top_margin / inch),
                    (self._bottom_margin_var, bottom_margin / inch)
                ):
                    formatted_value = (
                        str(value)
                        if variable is self._cards_per_page_var
                        else "{:.3f}".format(value)
                    )
                    if variable.get() != formatted_value:
                        variable.set(formatted_value)
                uniform_margin = (
                    left_margin + right_margin + top_margin + bottom_margin
                ) / (4 * inch)
                formatted_uniform_margin = "{:.3f}".format(uniform_margin)
                if self._margin_var.get() != formatted_uniform_margin:
                    self._margin_var.set(formatted_uniform_margin)
                self._syncing_autofit_values = False
            elif options.cards_per_page > capacity:
                self._cards_per_page_var.set(str(capacity))
            if options.autofit:
                self._page_capacity_status.set(
                    "Autofit: {} cards per page; {} x {} layout; "
                    "card {:.2f} x {:.2f} in; margins {:.2f} x {:.2f} in; "
                    "spacing {:.3f} x {:.3f} in.".format(
                        capacity,
                        columns,
                        rows,
                        options.card_width / inch,
                        options.card_height / inch,
                        left_margin / inch,
                        top_margin / inch,
                        horizontal_spacing / inch,
                        vertical_spacing / inch
                    )
                )
            else:
                self._page_capacity_status.set(
                    "Up to {} cards fit with these settings.".format(capacity)
                )
        except (ValueError, StopIteration) as error:
            self._page_capacity_status.set(
                "Unable to calculate page capacity: {}".format(error)
            )
        finally:
            self._syncing_autofit_values = False
            self._refreshing_page_capacity = False
        return None

    def _setAutofitControlStates(self, autofit):
        """
        Enable or disable the autofit-related controls based on the current
        autofit state.

        Parameters
        ----------
        autofit : bool
            Whether autofit is enabled.

        Returns
        -------
        None.

        """
        state = "disabled" if autofit else "normal"
        for control in (
            getattr(self, "_main_autofit_controls", [])
            + getattr(self, "_advanced_autofit_controls", [])
        ):
            control.configure(state=state)
        return None

    def _registerAutofitControl(self, control, advanced=False):
        """
        Register a control as being related to autofit and set its initial state.

        Parameters
        ----------
        control : tkinter.Widget
            The control to register.
        advanced : bool, optional
            Whether the control is an advanced autofit control (default is False).

        Returns
        -------
        tkinter.Widget
            The registered control.

        """
        controls = (
            self._advanced_autofit_controls
            if advanced
            else self._main_autofit_controls
        )
        controls.append(control)
        control.configure(
            state="disabled" if self._autofit_var.get() else "normal"
        )
        return control

    def _buildPDFOptionsFromControls(self):
        """
        Build a dictionary of PDF options based on the current state of the Tkinter controls.

        Returns
        -------
        dict
            A dictionary containing the current PDF options.

        """
        paper = next(
            size.value for size in PaperSizes
            if size.name == self._paper_var.get()
        )
        left_margin = float(self._left_margin_var.get()) * inch
        right_margin = float(self._right_margin_var.get()) * inch
        top_margin = float(self._top_margin_var.get()) * inch
        bottom_margin = float(self._bottom_margin_var.get()) * inch
        horizontal_spacing = float(self._horizontal_spacing_var.get()) * inch
        vertical_spacing = float(self._vertical_spacing_var.get()) * inch
        card_width = float(self._card_width_var.get()) * inch
        card_height = float(self._card_height_var.get()) * inch
        cards_per_page = int(self._cards_per_page_var.get())
        autofit = self._autofit_var.get()
        saturation = float(self._saturation_var.get())
        brightness = float(self._brightness_var.get())
        contrast = float(self._contrast_var.get())
        red = float(self._red_var.get())
        green = float(self._green_var.get())
        blue = float(self._blue_var.get())
        proxy_text_font_size = float(self._proxy_text_font_size_var.get())
        card_back_text_font_size = float(
            self._card_back_text_font_size_var.get()
        )
        proxy_text_color = self._proxy_text_color_var.get().strip()
        card_back_text_color = self._card_back_text_color_var.get().strip()
        proxy_text_justification = (
            self._proxy_text_justification_var.get().lower()
        )
        card_back_text_justification = (
            self._card_back_text_justification_var.get().lower()
        )
        card_back_flip_edge = self._card_back_flip_edge_var.get().lower()
        card_back_file = self._card_back_file_var.get().strip() or None
        if card_back_file:
            card_back_file = Workspace.relative_path(card_back_file)
            card_back_file = Workspace.resolve_path(
                card_back_file,
                (
                    os.path.dirname(os.path.abspath(self._workspace_file))
                    if self._workspace_file
                    else None
                )
            )

        numeric_values = (
            left_margin,
            right_margin,
            top_margin,
            bottom_margin,
            horizontal_spacing,
            vertical_spacing,
            card_width,
            card_height,
            saturation,
            brightness,
            contrast,
            red,
            green,
            blue,
            proxy_text_font_size,
            card_back_text_font_size
        )
        if not all(math.isfinite(value) for value in numeric_values):
            raise ValueError("PDF option values must be finite numbers.")
        if not autofit:
            if any(value < 0 for value in (
                left_margin,
                right_margin,
                top_margin,
                bottom_margin
            )):
                raise ValueError("Page margins cannot be negative.")
            if horizontal_spacing < 0 or vertical_spacing < 0:
                raise ValueError("Card spacing cannot be negative.")
        if card_width <= 0 or card_height <= 0:
            raise ValueError("Card width and height must be greater than zero.")
        if cards_per_page < 1:
            raise ValueError("Cards per page must be at least one.")
        if any(value < 0 or value > 3 for value in (saturation, brightness, contrast)):
            raise ValueError("Saturation, brightness, and contrast must be between 0 and 3.")
        if any(value < 0 or value > 3 for value in (red, green, blue)):
            raise ValueError("Red, green, and blue values must be between 0 and 3.")
        if any(
            not 1 <= value <= 72
            for value in (proxy_text_font_size, card_back_text_font_size)
        ):
            raise ValueError("Identifier font sizes must be between 1 and 72 points.")
        if any(
            not re.fullmatch(r"#[0-9A-Fa-f]{6}", color)
            for color in (proxy_text_color, card_back_text_color)
        ):
            raise ValueError("Identifier colors must use #RRGGBB format.")
        if any(
            alignment not in ("left", "center", "right")
            for alignment in (
                proxy_text_justification,
                card_back_text_justification
            )
        ):
            raise ValueError("Identifier justification must be left, center, or right.")
        if card_back_flip_edge not in ("long", "short"):
            raise ValueError("Card backs must flip on the long or short edge.")
        if self._card_backs_var.get() and (
            not card_back_file
            or not os.path.isfile(
                CustomCards.resolve_image_path(card_back_file)
            )
        ):
            raise ValueError(
                "Choose an existing card-back image or turn off card backs."
            )

        return PDFOptions(
            output_file=self._pdf_options.output_file,
            cards_per_page=cards_per_page,
            paper=paper,
            left_margin=left_margin,
            right_margin=right_margin,
            top_margin=top_margin,
            bottom_margin=bottom_margin,
            horizontal_spacing=horizontal_spacing,
            vertical_spacing=vertical_spacing,
            card_width=card_width,
            card_height=card_height,
            orientation=self._orientation_var.get(),
            saturation=saturation,
            brightness=brightness,
            contrast=contrast,
            red=red,
            green=green,
            blue=blue,
            cardBacks=self._card_backs_var.get(),
            cardBackText=self._card_back_text_var.get().strip(),
            card_back_text_bold=self._card_back_text_bold_var.get(),
            card_back_text_italic=self._card_back_text_italic_var.get(),
            card_back_text_color=card_back_text_color,
            card_back_text_font_size=card_back_text_font_size,
            card_back_text_justification=card_back_text_justification,
            proxyText=self._proxy_text_var.get().strip(),
            proxy_text_bold=self._proxy_text_bold_var.get(),
            proxy_text_italic=self._proxy_text_italic_var.get(),
            proxy_text_color=proxy_text_color,
            proxy_text_font_size=proxy_text_font_size,
            proxy_text_justification=proxy_text_justification,
            TargetDPI=self._pdf_options.target_dpi,
            print_proxy_text=self._print_proxy_text_var.get(),
            card_back_file=card_back_file,
            card_back_flip_edge=card_back_flip_edge,
            autofit=autofit
        )

    def _readPDFOptions(self):
        """
        Read the current PDF options from the Tkinter controls and update the internal state.

        Returns
        -------
        bool
            True if the PDF options were successfully read and updated, False otherwise.

        """
        try:
            options = self._buildPDFOptionsFromControls()
            _, _, cards_per_page, _ = self._pdf_generator.get_page_layout(options)
            if cards_per_page != options.cards_per_page:
                options.cards_per_page = cards_per_page
                self._cards_per_page_var.set(str(cards_per_page))
            self._pdf_options = options
            return True
        except (ValueError, StopIteration) as error:
            messagebox.showerror("Invalid PDF options", str(error))
            return False

    def uxAdvancedPDFOptions(self):
        """
        Display the advanced PDF options window, allowing the user to modify
        advanced PDF settings.

        Returns
        -------
        None.

        """
        if self._generation_active:
            messagebox.showinfo("Generation in progress", "Wait for generation to finish before changing PDF options.")
            return None

        if self._advanced_options_window is not None:
            if self._advanced_options_window.winfo_exists():
                self._advanced_options_window.lift()
                return None
            self._advanced_options_window = None

        popup = tk.Toplevel(self._root)
        self._advanced_options_window = popup
        self._advanced_autofit_controls = []
        popup.title("Advanced PDF Options")
        popup.transient(self._root)
        popup.resizable(False, False)
        popup.columnconfigure(1, weight=1)

        proxy_identifier_toggle = ttk.Checkbutton(
            popup,
            text="Print proxy identifier",
            variable=self._print_proxy_text_var,
            command=lambda: self._setIdentifierControlsVisible(
                self._print_proxy_text_var.get(),
                self._proxy_text_entry,
                self._proxy_text_style_panel
            )
        )
        self._proxy_identifier_toggle = proxy_identifier_toggle
        proxy_identifier_toggle.grid(
            row=0, column=0, padx=12, pady=(12, 4), sticky="w"
        )
        self._proxy_text_entry = ttk.Entry(
            popup,
            textvariable=self._proxy_text_var,
            width=36
        )
        self._proxy_text_entry.grid(
            row=0, column=1, padx=12, pady=(12, 4), sticky="ew"
        )
        self._proxy_text_style_panel = self._createIdentifierStyleControls(
            popup,
            1,
            "Proxy identifier style",
            self._proxy_text_bold_var,
            self._proxy_text_italic_var,
            self._proxy_text_font_size_var,
            self._proxy_text_color_var,
            self._proxy_text_justification_var
        )

        ttk.Label(popup, text="Card width (in):").grid(
            row=2, column=0, padx=12, pady=4, sticky="w"
        )
        self._card_width_spinbox = ttk.Spinbox(
            popup, from_=0.25, to=5, increment=0.05, textvariable=self._card_width_var, width=10
        )
        self._card_width_spinbox.grid(
            row=2, column=1, padx=12, pady=4, sticky="w"
        )
        ttk.Label(popup, text="Card height (in):").grid(
            row=3, column=0, padx=12, pady=4, sticky="w"
        )
        self._card_height_spinbox = ttk.Spinbox(
            popup, from_=0.25, to=7, increment=0.05, textvariable=self._card_height_var, width=10
        )
        self._card_height_spinbox.grid(
            row=3, column=1, padx=12, pady=4, sticky="w"
        )
        ttk.Label(popup, text="Cards per page:").grid(
            row=4, column=0, padx=12, pady=4, sticky="w"
        )
        self._cards_per_page_spinbox = self._registerAutofitControl(
            ttk.Spinbox(
            popup,
            from_=1,
            to=36,
            increment=1,
            textvariable=self._cards_per_page_var,
            width=10
            ),
            advanced=True
        )
        self._cards_per_page_spinbox.grid(
            row=4, column=1, padx=12, pady=4, sticky="w"
        )

        margin_panel = ttk.LabelFrame(popup, text="Individual margins (in)")
        margin_panel.grid(row=5, column=0, columnspan=2, padx=12, pady=8, sticky="ew")
        for index, (label, variable) in enumerate((
            ("Left", self._left_margin_var),
            ("Right", self._right_margin_var),
            ("Top", self._top_margin_var),
            ("Bottom", self._bottom_margin_var)
        )):
            row, column = divmod(index, 2)
            ttk.Label(margin_panel, text="{}:".format(label)).grid(
                row=row, column=column * 2, padx=8, pady=4, sticky="w"
            )
            margin_spinbox = self._registerAutofitControl(ttk.Spinbox(
                margin_panel,
                from_=0,
                to=3,
                increment=0.05,
                textvariable=variable,
                width=8
            ), advanced=True)
            margin_spinbox.grid(
                row=row,
                column=column * 2 + 1,
                padx=8,
                pady=4,
                sticky="w"
            )

        color_panel = ttk.LabelFrame(popup, text="Color correction")
        color_panel.grid(row=6, column=0, columnspan=2, padx=12, pady=8, sticky="ew")
        color_fields = (
            ("Saturation", self._saturation_var),
            ("Brightness", self._brightness_var),
            ("Contrast", self._contrast_var),
            ("Red", self._red_var),
            ("Green", self._green_var),
            ("Blue", self._blue_var)
        )
        for index, (label, variable) in enumerate(color_fields):
            row, column = divmod(index, 2)
            ttk.Label(color_panel, text="{}:".format(label)).grid(
                row=row, column=column * 2, padx=8, pady=4, sticky="w"
            )
            ttk.Spinbox(
                color_panel,
                from_=0,
                to=3,
                increment=0.05,
                textvariable=variable,
                width=8
            ).grid(row=row, column=column * 2 + 1, padx=8, pady=4, sticky="w")

        card_backs_toggle = ttk.Checkbutton(
            popup,
            text="Print card backs",
            variable=self._card_backs_var,
            command=lambda: self._setIdentifierControlsVisible(
                self._card_backs_var.get(),
                self._card_back_file_bar,
                self._card_back_flip_label,
                self._card_back_flip_combobox,
                self._card_back_text_label,
                self._card_back_text_entry,
                self._card_back_text_style_panel
            )
        )
        self._card_backs_toggle = card_backs_toggle
        card_backs_toggle.grid(row=7, column=0, padx=12, pady=4, sticky="w")
        self._card_back_file_bar = ttk.Frame(popup)
        self._card_back_file_bar.grid(row=7, column=1, padx=12, pady=4, sticky="ew")
        ttk.Entry(
            self._card_back_file_bar,
            textvariable=self._card_back_file_var
        ).grid(
            row=0, column=0, sticky="ew"
        )
        self._card_back_file_bar.columnconfigure(0, weight=1)
        ttk.Button(
            self._card_back_file_bar,
            text="Browse...",
            command=self.uxSelectCardBack
        ).grid(row=0, column=1, padx=(6, 0))
        self._card_back_flip_label = ttk.Label(
            popup,
            text="Flip edge:"
        )
        self._card_back_flip_label.grid(
            row=8, column=0, padx=12, pady=4, sticky="w"
        )
        self._card_back_flip_combobox = ttk.Combobox(
            popup,
            textvariable=self._card_back_flip_edge_var,
            values=("Long edge", "Short edge"),
            state="readonly",
            width=14
        )
        self._card_back_flip_combobox.grid(
            row=8, column=1, padx=12, pady=4, sticky="w"
        )
        self._card_back_text_label = ttk.Label(
            popup,
            text="Card-back identifier:"
        )
        self._card_back_text_label.grid(
            row=9, column=0, padx=12, pady=4, sticky="w"
        )
        self._card_back_text_entry = ttk.Entry(
            popup,
            textvariable=self._card_back_text_var,
            width=36
        )
        self._card_back_text_entry.grid(
            row=9, column=1, padx=12, pady=4, sticky="ew"
        )
        self._card_back_text_style_panel = self._createIdentifierStyleControls(
            popup,
            10,
            "Card-back identifier style",
            self._card_back_text_bold_var,
            self._card_back_text_italic_var,
            self._card_back_text_font_size_var,
            self._card_back_text_color_var,
            self._card_back_text_justification_var
        )
        self._setIdentifierControlsVisible(
            self._print_proxy_text_var.get(),
            self._proxy_text_entry,
            self._proxy_text_style_panel
        )
        self._setIdentifierControlsVisible(
            self._card_backs_var.get(),
            self._card_back_file_bar,
            self._card_back_flip_label,
            self._card_back_flip_combobox,
            self._card_back_text_label,
            self._card_back_text_entry,
            self._card_back_text_style_panel
        )

        buttons = ttk.Frame(popup)
        buttons.grid(row=11, column=0, columnspan=2, padx=12, pady=(8, 12), sticky="e")
        apply_button = ttk.Button(
            buttons,
            text="Apply",
            command=lambda: self._applyAdvancedPDFOptions(popup)
        )
        apply_button.grid(row=0, column=0, padx=4)
        self._bindEnterToButton(popup, apply_button)
        ttk.Button(
            buttons,
            text="Cancel",
            command=lambda: self._closeAdvancedPDFOptions(popup)
        ).grid(row=0, column=1, padx=4)
        popup.protocol("WM_DELETE_WINDOW", lambda: self._closeAdvancedPDFOptions(popup))
        self._refreshPageCapacity()
        return None

    def _createIdentifierStyleControls(
        self,
        parent,
        row,
        title,
        bold_variable,
        italic_variable,
        font_size_variable,
        color_variable,
        justification_variable
    ):
        """
        Create a set of controls for configuring the style of an identifier (e.g., text on a card).

        Parameters
        ----------
        parent : tkinter.Widget
            The parent widget for the style controls.
        row : int
            The row in the parent grid where the controls should be placed.
        title : str
            The title for the style controls panel.
        bold_variable : tkinter.BooleanVar
            Variable controlling the bold state.
        italic_variable : tkinter.BooleanVar
            Variable controlling the italic state.
        font_size_variable : tkinter.IntVar
            Variable controlling the font size.
        color_variable : tkinter.StringVar
            Variable controlling the text color.
        justification_variable : tkinter.StringVar
            Variable controlling the text justification.

        Returns
        -------
        ttk.LabelFrame
            The panel containing the style controls.

        """
        panel = ttk.LabelFrame(parent, text=title)
        panel.grid(
            row=row,
            column=0,
            columnspan=2,
            padx=12,
            pady=4,
            sticky="ew"
        )
        ttk.Checkbutton(
            panel,
            text="Bold",
            variable=bold_variable
        ).grid(row=0, column=0, padx=6, pady=3, sticky="w")
        ttk.Checkbutton(
            panel,
            text="Italic",
            variable=italic_variable
        ).grid(row=0, column=1, padx=6, pady=3, sticky="w")
        ttk.Label(panel, text="Max size (pt):").grid(
            row=0, column=2, padx=(8, 2), pady=3, sticky="e"
        )
        ttk.Spinbox(
            panel,
            from_=1,
            to=72,
            increment=1,
            textvariable=font_size_variable,
            width=5
        ).grid(row=0, column=3, padx=4, pady=3, sticky="w")
        ttk.Label(panel, text="Align:").grid(
            row=0, column=4, padx=(8, 2), pady=3, sticky="e"
        )
        ttk.Combobox(
            panel,
            textvariable=justification_variable,
            values=("Left", "Center", "Right"),
            state="readonly",
            width=8
        ).grid(row=0, column=5, padx=4, pady=3, sticky="w")
        ttk.Label(panel, text="Color:").grid(
            row=1, column=0, padx=6, pady=3, sticky="w"
        )
        ttk.Entry(
            panel,
            textvariable=color_variable,
            width=10
        ).grid(row=1, column=1, padx=6, pady=3, sticky="w")
        ttk.Button(
            panel,
            text="Choose...",
            command=lambda: self._chooseIdentifierColor(color_variable)
        ).grid(row=1, column=2, columnspan=2, padx=4, pady=3, sticky="w")
        return panel

    @staticmethod
    def _setIdentifierControlsVisible(visible, *widgets):
        """
        STATIC METHOD: Show or hide a set of identifier-related controls.

        Parameters
        ----------
        visible : bool
            Whether the controls should be visible.
        *widgets : tkinter.Widget
            The controls to show or hide.

        Returns
        -------
        None.

        """
        for widget in widgets:
            if visible:
                widget.grid()
            else:
                widget.grid_remove()
        return None

    def _chooseIdentifierColor(self, variable):
        """
        Open a color chooser dialog to select a color for an identifier.

        Parameters
        ----------
        variable : tkinter.StringVar
            The variable to store the selected color.

        Returns
        -------
        None.

        """
        initial_color = variable.get().strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", initial_color):
            initial_color = "#000000"
        _, selected_color = colorchooser.askcolor(
            color=initial_color,
            parent=self._advanced_options_window
        )
        if selected_color:
            variable.set(selected_color.upper())
        return None

    def _applyAdvancedPDFOptions(self, popup):
        """
        Apply the advanced PDF options by reading the current settings and updating the internal state.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window containing the advanced PDF options.

        Returns
        -------
        None.

        """
        if self._readPDFOptions():
            self._closeAdvancedPDFOptions(popup)
            self._updatePreview()
        return None

    def _closeAdvancedPDFOptions(self, popup):
        """
        Close the advanced PDF options window and clean up related controls.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window containing the advanced PDF options.

        Returns
        -------
        None.

        """
        if popup is self._advanced_options_window:
            self._advanced_options_window = None
        popup.destroy()
        self._advanced_autofit_controls = []
        return None

    def uxSelectCardBack(self):
        """
        Open a file dialog to select a card-back image.

        Returns
        -------
        None.

        """
        path = filedialog.askopenfilename(
            title="Select card-back image",
            filetypes=(("Image files", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*"))
        )
        if path:
            self._card_back_file_var.set(Workspace.relative_path(path))
        return None

    def uxLayout(self):
        """
        Sets the layout for the application body.

        Returns
        -------
        None.

        """
        self._root.geometry("1180x820")
        self._root.minsize(1040, 720)
        self._updateWindowTitle()
        self._root.update()
        self._root.protocol("WM_DELETE_WINDOW",lambda: self.onClose(self._root))
        self._root.columnconfigure(0, weight=1, minsize=460)
        self._root.columnconfigure(1, weight=2, minsize=520)
        self._root.rowconfigure(0, weight=2)
        self._root.rowconfigure(1, weight=3)
        self._createPDFOptionVariables()

        decklist_panel = ttk.LabelFrame(
            self._root,
            text="Decklist (double-click a line to delete it)"
        )
        decklist_panel.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="nsew")
        decklist_panel.columnconfigure(0, weight=1)
        decklist_panel.rowconfigure(0, weight=0)
        decklist_panel.rowconfigure(1, weight=1)

        format_bar = ttk.Frame(decklist_panel)
        format_bar.grid(row=0, column=0, columnspan=2, padx=8, pady=(8, 0), sticky="ew")
        format_bar.columnconfigure(0, weight=1)
        format_bar.columnconfigure(1, weight=1)
        format_bar.columnconfigure(2, weight=1)
        format_selector = ttk.Frame(format_bar)
        format_selector.grid(row=0, column=0, columnspan=3, sticky="ew")
        format_selector.columnconfigure(1, weight=1)
        ttk.Label(format_selector, text="Format:").grid(
            row=0,
            column=0,
            padx=(0, 5)
        )
        self._decklist_format = tk.StringVar(value=proxies.LIMITLESS_FORMAT)
        self._decklist_format.trace_add("write", self._updateWindowTitle)
        self._decklist_format_combobox = ttk.Combobox(
            format_selector,
            textvariable=self._decklist_format,
            values=(proxies.LIMITLESS_FORMAT, proxies.PTCGO_FORMAT),
            state="readonly",
            width=16
        )
        self._decklist_format_combobox.grid(
            row=0,
            column=1,
            padx=(0, 0),
            sticky="ew"
        )
        self._decklist_format_combobox.bind(
            "<<ComboboxSelected>>",
            self._onDecklistFormatChanged
        )
        self._import_decklist_button = ttk.Button(
            format_bar,
            text="Import Decklist",
            command=self.uxImportDecklist
        )
        self._import_decklist_button.grid(
            row=1,
            column=0,
            padx=(0, 3),
            pady=(4, 0),
            sticky="ew"
        )
        self._add_card_button = ttk.Button(
            format_bar,
            text="Add Card",
            command=self.uxAddCard
        )
        self._add_card_button.grid(
            row=1,
            column=1,
            padx=(3, 0),
            pady=(4, 0),
            sticky="ew"
        )
        self._add_custom_cards_button = ttk.Button(
            format_bar,
            text="Add Custom Cards",
            command=self.uxAddCustomCards
        )
        self._add_custom_cards_button.grid(
            row=1,
            column=2,
            padx=(3, 0),
            pady=(4, 0),
            sticky="ew"
        )

        self._decklist = tk.Text(decklist_panel, wrap="word", undo=True, height=10)
        self._decklist.grid(row=1, column=0, padx=(8, 0), pady=8, sticky="nsew")
        self._decklist.bind("<Double-Button-1>", self._deleteDecklistEntry)
        self._decklist.bind("<<Modified>>", self._onDecklistModified)
        self._decklist.edit_modified(False)
        decklist_scrollbar = ttk.Scrollbar(
            decklist_panel,
            orient="vertical",
            command=self._decklist.yview
        )
        decklist_scrollbar.grid(row=1, column=1, padx=(0, 8), pady=8, sticky="ns")
        self._decklist.configure(yscrollcommand=decklist_scrollbar.set)

        self._fetch_images_button = ttk.Button(
            decklist_panel,
            text="Fetch Images",
            command=self.uxFetchImages
        )
        self._fetch_images_button.grid(
            row=2,
            column=0,
            columnspan=2,
            padx=8,
            pady=(0, 8),
            sticky="ew"
        )
        self._status = tk.StringVar(value="Paste a decklist to get started.")
        self._generation_progress_bar = ttk.Progressbar(
            decklist_panel,
            mode="determinate",
            maximum=1
        )
        self._generation_progress_bar.grid(
            row=3,
            column=0,
            columnspan=2,
            padx=8,
            pady=(0, 4),
            sticky="ew"
        )
        self._generation_progress_bar.grid_remove()
        ttk.Label(
            decklist_panel,
            textvariable=self._status,
            wraplength=420,
            justify="left"
        ).grid(row=4, column=0, columnspan=2, padx=8, pady=(0, 8), sticky="w")

        options_panel = ttk.LabelFrame(self._root, text="PDF Options")
        options_panel.grid(row=1, column=0, padx=10, pady=(5, 10), sticky="nsew")
        options_panel.columnconfigure(1, weight=1)

        ttk.Checkbutton(
            options_panel,
            text="Autofit",
            variable=self._autofit_var
        ).grid(row=0, column=0, padx=8, pady=(8, 4), sticky="w")
        ttk.Button(
            options_panel,
            text="Advanced Options...",
            command=self.uxAdvancedPDFOptions,
            width=20
        ).grid(
            row=0,
            column=1,
            padx=8,
            pady=(8, 4),
            sticky="e"
        )

        ttk.Label(options_panel, text="Set all margins to (in):").grid(
            row=1, column=0, padx=8, pady=4, sticky="w"
        )
        self._margin_entry = self._registerAutofitControl(ttk.Spinbox(
            options_panel,
            from_=0,
            to=3,
            increment=0.05,
            textvariable=self._margin_var,
            width=8
        ))
        self._margin_entry.grid(row=1, column=1, padx=8, pady=4, sticky="w")

        ttk.Label(options_panel, text="Horizontal spacing (in):").grid(
            row=2, column=0, padx=8, pady=4, sticky="w"
        )
        self._horizontal_spacing_spinbox = self._registerAutofitControl(ttk.Spinbox(
            options_panel,
            from_=0,
            to=2,
            increment=0.05,
            textvariable=self._horizontal_spacing_var,
            width=8
        ))
        self._horizontal_spacing_spinbox.grid(
            row=2, column=1, padx=8, pady=4, sticky="w"
        )

        ttk.Label(options_panel, text="Vertical spacing (in):").grid(
            row=3, column=0, padx=8, pady=4, sticky="w"
        )
        self._vertical_spacing_spinbox = self._registerAutofitControl(ttk.Spinbox(
            options_panel,
            from_=0,
            to=2,
            increment=0.05,
            textvariable=self._vertical_spacing_var,
            width=8
        ))
        self._vertical_spacing_spinbox.grid(
            row=3, column=1, padx=8, pady=4, sticky="w"
        )

        orientation_bar = ttk.Frame(options_panel)
        orientation_bar.grid(row=4, column=0, columnspan=2, padx=8, pady=4, sticky="w")
        ttk.Label(orientation_bar, text="Orientation:").grid(row=0, column=0, padx=(0, 8))
        for column, orientation in enumerate(("Portrait", "Landscape"), start=1):
            ttk.Radiobutton(
                orientation_bar,
                text=orientation,
                value=orientation.lower(),
                variable=self._orientation_var
            ).grid(row=0, column=column, padx=(0, 8))

        ttk.Label(options_panel, text="Paper size:").grid(
            row=5, column=0, padx=8, pady=4, sticky="w"
        )
        ttk.Combobox(
            options_panel,
            textvariable=self._paper_var,
            values=tuple(size.name for size in PaperSizes),
            state="readonly",
            width=16
        ).grid(row=5, column=1, padx=8, pady=4, sticky="w")
        ttk.Label(
            options_panel,
            textvariable=self._page_capacity_status,
            wraplength=420
        ).grid(row=6, column=0, columnspan=2, padx=8, pady=(4, 0), sticky="w")

        preview_panel = ttk.LabelFrame(self._root, text="Proxy preview")
        preview_panel.grid(
            row=0,
            column=1,
            rowspan=2,
            padx=(0, 10),
            pady=10,
            sticky="nsew"
        )
        preview_panel.columnconfigure(0, weight=1)
        preview_panel.rowconfigure(1, weight=1)
        pdf_button_panel = ttk.Frame(preview_panel)
        pdf_button_panel.grid(row=0, column=0, padx=8, pady=(8, 0), sticky="ew")
        pdf_button_panel.columnconfigure(0, weight=1)
        pdf_button_panel.columnconfigure(1, weight=1)
        self._generate_preview_button = ttk.Button(
            pdf_button_panel,
            text="Generate Preview",
            command=self.uxGeneratePreview
        )
        self._generate_preview_button.grid(
            row=0,
            column=0,
            padx=(0, 4),
            sticky="ew"
        )
        self._export_pdf_button = ttk.Button(
            pdf_button_panel,
            text="Export PDF",
            command=self.uxSavePDF
        )
        self._export_pdf_button.grid(
            row=0,
            column=1,
            padx=4,
            sticky="ew"
        )
        pdf_button_panel.columnconfigure(2, weight=1)
        self._open_pdf_button = ttk.Button(
            pdf_button_panel,
            text="Open PDF",
            command=self.uxOpenPDF
        )
        self._open_pdf_button.grid(
            row=0,
            column=2,
            padx=(4, 0),
            sticky="ew"
        )
        preview_view = ttk.Frame(preview_panel)
        preview_view.grid(row=1, column=0, padx=8, pady=8, sticky="nsew")
        preview_view.columnconfigure(0, weight=1)
        preview_view.rowconfigure(0, weight=1)
        self._preview_canvas = tk.Canvas(
            preview_view,
            background="#dddddd",
            highlightthickness=0
        )
        vertical_scrollbar = ttk.Scrollbar(
            preview_view,
            orient="vertical",
            command=self._preview_canvas.yview
        )
        horizontal_scrollbar = ttk.Scrollbar(
            preview_view,
            orient="horizontal",
            command=self._preview_canvas.xview
        )
        self._preview_canvas.configure(
            xscrollcommand=horizontal_scrollbar.set,
            yscrollcommand=vertical_scrollbar.set
        )
        self._preview_canvas.grid(row=0, column=0, sticky="nsew")
        vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        self._preview_canvas.bind("<Configure>", self._updatePreview)

        navigation = ttk.Frame(preview_panel)
        navigation.grid(row=2, column=0, pady=(0, 8))
        self._previous_button = ttk.Button(
            navigation,
            text="Previous",
            command=lambda: self._changePreviewPage(-1),
            state="disabled"
        )
        self._previous_button.grid(row=0, column=0, padx=5)
        ttk.Label(navigation, text="Page").grid(row=0, column=1, padx=(5, 2))
        self._page_number_var = tk.StringVar(master=self._root, value="1")
        self._page_number_spinbox = ttk.Spinbox(
            navigation,
            from_=1,
            to=1,
            textvariable=self._page_number_var,
            command=self._selectPreviewPage,
            width=5,
            state="disabled"
        )
        self._page_number_spinbox.grid(row=0, column=2, padx=2)
        self._page_number_spinbox.bind("<Return>", lambda _event: self._selectPreviewPage())
        self._page_number_spinbox.bind("<FocusOut>", lambda _event: self._selectPreviewPage())
        self._page_count_label = ttk.Label(navigation, text="No preview")
        self._page_count_label.grid(row=0, column=3, padx=2)
        self._next_button = ttk.Button(
            navigation,
            text="Next",
            command=lambda: self._changePreviewPage(1),
            state="disabled"
        )
        self._next_button.grid(row=0, column=4, padx=5)

        zoom_controls = ttk.Frame(preview_panel)
        zoom_controls.grid(row=3, column=0, pady=(0, 8))
        self._preview_zoom_label_var = tk.StringVar(master=self._root, value="Fit")
        ttk.Button(
            zoom_controls,
            text="-",
            command=lambda: self._changePreviewZoom(-0.25)
        ).grid(row=0, column=0, padx=3)
        ttk.Label(
            zoom_controls,
            textvariable=self._preview_zoom_label_var,
            width=6,
            anchor="center"
        ).grid(row=0, column=1, padx=3)
        ttk.Button(
            zoom_controls,
            text="+",
            command=lambda: self._changePreviewZoom(0.25)
        ).grid(row=0, column=2, padx=3)
        ttk.Button(
            zoom_controls,
            text="Fit",
            command=self._resetPreviewZoom
        ).grid(row=0, column=3, padx=3)

        self._refreshPageCapacity()
        self._last_saved_workspace_state = self._captureWorkspaceState()
        self._updateWindowTitle()
        return None

    def uxFileMenu(self):
        """

        Generate the file menu at the top of the application.

        Returns
        -------
        None.

        """

        self._menuBar = tk.Menu(self._root)

        # Create file menu bar
        self._fileMenu = tk.Menu(self._menuBar, tearoff=0)
        self._fileMenu.add_command(
            label="New Workspace",
            command=self.uxNewWorkspace,
            accelerator="Ctrl+N"
        )
        self._fileMenu.add_separator()
        self._fileMenu.add_command(
            label="Load Workspace...",
            command=self.uxLoadWorkspace
        )
        self._recent_workspace_menu = tk.Menu(self._fileMenu, tearoff=0)
        self._refreshRecentWorkspaceMenu()
        self._fileMenu.add_cascade(
            label="Load Recent Workspace",
            menu=self._recent_workspace_menu
        )
        self._fileMenu.add_command(
            label="Save Workspace",
            command=self.uxSaveWorkspace,
            accelerator="Ctrl+S"
        )
        self._fileMenu.add_command(
            label="Save Workspace As...",
            command=self.uxSaveWorkspaceAs,
            accelerator="Ctrl+Shift+S"
        )
        self._fileMenu.add_separator()
        self._fileMenu.add_command(label="Save PDF", command=self.uxSavePDF)
        self._fileMenu.add_command(label="Save PDF As", command=self.uxSavePDFAs)
        self._fileMenu.add_separator()
        self._fileMenu.add_checkbutton(
            label="Save Before Exit",
            variable=self._save_before_exit_var
        )
        self._fileMenu.add_command(label="Exit", command=lambda: self.onClose(self._root))
        self._menuBar.add_cascade(label="File", menu=self._fileMenu)

        self._optionsMenu = tk.Menu(self._menuBar, tearoff=0)
        self._optionsMenu.add_command(
            label="Advanced PDF Options",
            command=self.uxAdvancedPDFOptions
        )
        self._optionsMenu.add_command(
            label="Reset PDF Options",
            command=self.uxResetPDFOptions
        )
        self._optionsMenu.add_separator()
        self._optionsMenu.add_command(
            label="Select Cards for Corner Extension...",
            command=self.uxSelectBorderExtensions
        )
        self._menuBar.add_cascade(label="Options", menu=self._optionsMenu)

        self._api_key_menu = tk.Menu(self._menuBar, tearoff=0)
        self._api_key_menu.add_command(
            label="",
            state="disabled"
        )
        self._api_key_menu.add_separator()
        self._api_key_menu.add_command(command=self.uxSetApiKey)
        self._optionsMenu.add_separator()
        self._optionsMenu.add_cascade(label="API Key", menu=self._api_key_menu)
        self._refreshApiKeyMenu()
        
        # Initializes help menu bar
        self._helpMenu = tk.Menu(self._menuBar, tearoff=0)
        self._helpMenu.add_command(label="README", command=self.uxReadMe)
        self._helpMenu.add_command(label="GitHub", command=self.uxGithub)
        self._menuBar.add_cascade(label="Help", menu=self._helpMenu)

        self._root.config(menu=self._menuBar)
        self._root.bind_all(
            "<Control-n>",
            lambda _event: self._invokeKeyboardCommand(self.uxNewWorkspace),
            add="+"
        )
        self._root.bind_all(
            "<Control-s>",
            lambda _event: self._invokeKeyboardCommand(self.uxSaveWorkspace),
            add="+"
        )
        self._root.bind_all(
            "<Control-Shift-S>",
            lambda _event: self._invokeKeyboardCommand(self.uxSaveWorkspaceAs),
            add="+"
        )
        self._root.bind_all("<Return>", self._handleReturnKey, add="+")

        return None

    def _invokeKeyboardCommand(self, command):
        """
        Invoke a keyboard command and return "break" to prevent further handling.

        Parameters
        ----------
        command : callable
            The command to invoke.

        Returns
        -------
        str
            Always returns "break" to indicate the event has been handled.

        """
        command()
        return "break"

    def _handleReturnKey(self, event):
        """
        Handle the Return key press event and invoke the appropriate command based on the focused widget.

        Parameters
        ----------
        event : tkinter.Event
            The event object containing information about the key press.

        Returns
        -------
        str or None
            Returns "break" if the command was invoked, otherwise None.

        """
        widget = event.widget
        if (
            widget is getattr(self, "_decklist", None)
            or widget is getattr(self, "_page_number_spinbox", None)
            or isinstance(widget, (tk.Text, tk.Menu, tk.Button, ttk.Button))
        ):
            return None
        if widget.winfo_toplevel() is not self._root:
            return None
        return self._invokeKeyboardCommand(self.uxGeneratePreview)

    def _bindEnterToButton(self, popup, button):
        """
        Bind the Enter key to invoke a specific button within a popup window.

        Parameters
        ----------
        popup : tkinter.Toplevel
            The popup window to bind the Enter key to.
        button : tkinter.Button or ttk.Button
            The button to invoke when the Enter key is pressed.

        Returns
        -------
        None.

        """
        def invoke_default(event):
            widget = event.widget
            if isinstance(widget, (tk.Button, ttk.Button)):
                return None
            if isinstance(widget, tk.Text) and widget.cget("state") != "disabled":
                return None
            button.invoke()
            return "break"

        popup.bind("<Return>", invoke_default, add="+")