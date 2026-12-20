'''
UserInterface.py
Created on 2026-08-24 by Kale Stahl
Last Updated on 2026-08-24 by Kale Stahl
'''

import os
import json
import queue
import sys
import threading
from logging import root
import tkinter as tk
from tkinter import ttk
from tkinter.filedialog import asksaveasfile, askopenfilename
from tkinter import messagebox
import math
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image, ImageTk

_source_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _source_dir not in sys.path:
    sys.path.insert(0, _source_dir)
import ProxiesFromDeck as proxies

class UserInterface:
    """Class to create the application GUI."""

    _root = None # Stores the tkinter root object for use in the class methods.
    _menuBar = None # Stores the menu bar object for use in the class methods.
    _fileMenu = None # Stores the file menu object for use in the class methods.
    _helpMenu = None # Stores the help menu object for use in the class methods.

    def __init__(self, root):
        self._root = root
        self._generation_results = queue.Queue()
        self._preview_urls = []
        self._preview_page = 0
        self._preview_photo = None

    ### EVENT HANDLER FUNCTIONS ###
    def uxReadMe(self):
        """
        Event handler for README menu bar item.

        Returns
        -------
        None.

        """
        from os import startfile
        startfile("README.txt")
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

    def onClose(self, window):
        window.destroy()
        return None

    def uxGenerateProxies(self):
        decklist = self._decklist.get("1.0", "end-1c").strip()
        if not decklist:
            messagebox.showwarning("Empty decklist", "Paste a decklist before generating proxies.")
            return None

        if self._decklist_format.get() != "Limitless":
            messagebox.showwarning("Unsupported format", "Only Limitless decklists are currently supported.")
            return None

        self._generate_button.config(state="disabled")
        self._preview_urls = []
        self._preview_page = 0
        self._preview_canvas.delete("all")
        self._page_label.config(text="No preview")
        self._previous_button.config(state="disabled")
        self._next_button.config(state="disabled")
        self._status.set("Looking up exact Limitless cards and preparing preview...")

        def generate():
            try:
                deck_lines = decklist.splitlines()
                set_data_path = os.path.join(os.path.dirname(__file__), "en_sets.json")
                with open(set_data_path, "r", encoding="utf-8") as set_data_file:
                    set_records = json.load(set_data_file)
                image_urls, missing_cards, image_records = proxies.build_limitless_image_list(
                    deck_lines,
                    set_records
                )

                image_errors = {}
                with ThreadPoolExecutor(max_workers=12) as executor:
                    futures = {
                        executor.submit(proxies.get_image, image_url): image_url
                        for image_url in {url for _, _, url in image_records}
                    }
                    for future in as_completed(futures):
                        try:
                            future.result()
                        except Exception as error:
                            image_errors[futures[future]] = proxies.exception_message(error)

                image_urls = []
                for item, count, image_url in image_records:
                    if image_url in image_errors:
                        missing_cards.append({
                            "name": item["name"],
                            "set_code": item["set_code"],
                            "number": item["number"],
                            "count": count,
                            "error": "Card image download failed: {}".format(image_errors[image_url])
                        })
                    else:
                        image_urls.extend([image_url] * count)

                self._generation_results.put((image_urls, missing_cards, None))
            except Exception as error:
                self._generation_results.put((None, None, proxies.exception_message(error)))

        threading.Thread(target=generate, daemon=True).start()
        self._root.after(100, self._pollGenerationResults)
        return None

    def _pollGenerationResults(self):
        try:
            image_urls, missing_cards, error = self._generation_results.get_nowait()
        except queue.Empty:
            self._root.after(100, self._pollGenerationResults)
            return None

        self._generate_button.config(state="normal")
        if error is not None:
            self._status.set("Proxy generation failed.")
            messagebox.showerror("Proxy generation failed", error)
            return None

        self._preview_urls = image_urls
        self._preview_page = 0
        if image_urls:
            self._updatePreview()
            self._status.set("Preview ready for {} proxies.".format(len(image_urls)))
        else:
            self._status.set("No cards could be previewed.")
        if missing_cards:
            self.uxShowMissingCards(missing_cards)
        return None

    def uxShowMissingCards(self, missing_cards):
        popup = tk.Toplevel(self._root)
        popup.title("Cards not found or unavailable")
        popup.geometry("560x380")
        popup.transient(self._root)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(1, weight=1)
        ttk.Label(
            popup,
            text="These deck entries could not be included in the preview:",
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
                "{}x {} ({} {})\nError: {}\n\n".format(
                    card["count"],
                    card["name"],
                    card["set_code"],
                    card["number"],
                    card["error"]
                )
            )
        details.configure(state="disabled")

        def close_popup():
            popup.grab_release()
            popup.destroy()

        ttk.Button(popup, text="Close", command=close_popup).grid(
            row=2,
            column=0,
            columnspan=2,
            padx=12,
            pady=(0, 12)
        )
        popup.protocol("WM_DELETE_WINDOW", close_popup)
        popup.grab_set()
        return None

    def _changePreviewPage(self, offset):
        cols, rows = proxies.get_layout_config(proxies.LANDSCAPE_LAYOUT)
        page_count = (len(self._preview_urls) + cols * rows - 1) // (cols * rows)
        self._preview_page = min(max(self._preview_page + offset, 0), page_count - 1)
        self._updatePreview()
        return None

    def _updatePreview(self, _event=None):
        if not self._preview_urls:
            return None

        cols, rows = proxies.get_layout_config(proxies.LANDSCAPE_LAYOUT)
        cards_per_page = cols * rows
        page_count = (len(self._preview_urls) + cards_per_page - 1) // cards_per_page
        self._page_label.config(text="Page {} of {}".format(self._preview_page + 1, page_count))
        self._previous_button.config(state="normal" if self._preview_page > 0 else "disabled")
        self._next_button.config(state="normal" if self._preview_page + 1 < page_count else "disabled")

        canvas_width = self._preview_canvas.winfo_width()
        canvas_height = self._preview_canvas.winfo_height()
        if canvas_width <= 1 or canvas_height <= 1:
            return None

        gap = 8
        max_card_width = min(
            130,
            (canvas_width - 20 - gap * (cols - 1)) // cols,
            ((canvas_height - 20 - gap * (rows - 1)) // rows) * 63 // 88
        )
        card_width = max(1, max_card_width)
        card_height = card_width * 88 // 63
        page_image = Image.new(
            "RGB",
            (cols * card_width + (cols - 1) * gap, rows * card_height + (rows - 1) * gap),
            "white"
        )

        start = self._preview_page * cards_per_page
        page_urls = self._preview_urls[start:start + cards_per_page]
        for index, image_url in enumerate(page_urls):
            image = proxies.get_image(image_url).copy()
            image = image.resize((card_width, card_height), Image.LANCZOS)
            column = index % cols
            row = index // cols
            page_image.paste(
                image,
                (column * (card_width + gap), row * (card_height + gap))
            )

        self._preview_photo = ImageTk.PhotoImage(page_image, master=self._preview_canvas)
        self._preview_canvas.delete("all")
        self._preview_canvas.create_image(
            canvas_width // 2,
            canvas_height // 2,
            image=self._preview_photo,
            anchor="center"
        )
        return None

    def uxSetApiKey(self):
        """
        Event handler for Set API Key menu bar item.

        Returns
        -------
        None.

        """
        return None

    def uxSavePDF(self):
        """
        Event handler for Save PDF menu bar item.

        Returns
        -------
        None.

        """
        return None

    def uxSavePDFAs(self):    
        """
        Event handler for Save PDF As menu bar item.

        Returns
        -------
        None.

        """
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
        self._root.mainloop()
        return None

    def uxLayout(self):
        """
        Sets the layout for the application body.

        Returns
        -------
        None.

        """
        ## Configures column setup
        self._root.geometry("1040x760")
        self._root.minsize(860, 620)
        self._root.title("ProxyPrintGUI")
        self._root.update()
        self._root.protocol("WM_DELETE_WINDOW",lambda: self.onClose(self._root))
        self._root.columnconfigure(0, weight=1, minsize=350)
        self._root.columnconfigure(1, weight=2, minsize=450)
        self._root.rowconfigure(0, weight=1)

        decklist_panel = ttk.LabelFrame(self._root, text="Decklist")
        decklist_panel.grid(row=0, column=0, padx=10, pady=10, sticky="nsew")
        decklist_panel.columnconfigure(0, weight=1)
        decklist_panel.rowconfigure(0, weight=1)

        self._decklist = tk.Text(decklist_panel, wrap="word", undo=True)
        decklist_panel.rowconfigure(1, weight=1)

        format_bar = ttk.Frame(decklist_panel)
        format_bar.grid(row=0, column=0, columnspan=2, padx=8, pady=(8, 0), sticky="ew")
        ttk.Label(format_bar, text="Decklist format:").grid(row=0, column=0, padx=(0, 8))
        self._decklist_format = tk.StringVar(value="Limitless")
        ttk.Combobox(
            format_bar,
            textvariable=self._decklist_format,
            values=("Limitless",),
            state="readonly",
            width=16
        ).grid(row=0, column=1, sticky="w")

        self._decklist.grid(row=1, column=0, padx=(8, 0), pady=8, sticky="nsew")
        decklist_scrollbar = ttk.Scrollbar(
            decklist_panel,
            orient="vertical",
            command=self._decklist.yview
        )
        decklist_scrollbar.grid(row=1, column=1, padx=(0, 8), pady=8, sticky="ns")
        self._decklist.configure(yscrollcommand=decklist_scrollbar.set)

        self._generate_button = ttk.Button(
            decklist_panel,
            text="Generate Proxies",
            command=self.uxGenerateProxies
        )
        self._generate_button.grid(row=2, column=0, columnspan=2, padx=8, pady=(0, 8), sticky="ew")
        self._status = tk.StringVar(value="Paste a decklist to get started.")
        ttk.Label(
            decklist_panel,
            textvariable=self._status,
            wraplength=320,
            justify="left"
        ).grid(row=3, column=0, columnspan=2, padx=8, pady=(0, 8), sticky="w")

        preview_panel = ttk.LabelFrame(self._root, text="Proxy preview")
        preview_panel.grid(row=0, column=1, padx=(0, 10), pady=10, sticky="nsew")
        preview_panel.columnconfigure(0, weight=1)
        preview_panel.rowconfigure(0, weight=1)
        self._preview_canvas = tk.Canvas(preview_panel, background="#dddddd", highlightthickness=0)
        self._preview_canvas.grid(row=0, column=0, padx=8, pady=8, sticky="nsew")
        self._preview_canvas.bind("<Configure>", self._updatePreview)

        navigation = ttk.Frame(preview_panel)
        navigation.grid(row=1, column=0, pady=(0, 8))
        self._previous_button = ttk.Button(
            navigation,
            text="Previous",
            command=lambda: self._changePreviewPage(-1),
            state="disabled"
        )
        self._previous_button.grid(row=0, column=0, padx=5)
        self._page_label = ttk.Label(navigation, text="No preview")
        self._page_label.grid(row=0, column=1, padx=5)
        self._next_button = ttk.Button(
            navigation,
            text="Next",
            command=lambda: self._changePreviewPage(1),
            state="disabled"
        )
        self._next_button.grid(row=0, column=2, padx=5)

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
        self._fileMenu.add_command(label="Save PDF", command=self.uxSavePDF)
        self._fileMenu.add_command(label="Save PDF As", command=self.uxSavePDFAs)
        self._fileMenu.add_separator()
        self._fileMenu.add_command(label="Exit", command=lambda: self.onClose(self._root))
        self._menuBar.add_cascade(label="File", menu=self._fileMenu)

        # Initializes API Keysmenu bar
        self._helpMenu = tk.Menu(self._menuBar, tearoff=0)
        self._helpMenu.add_command(label="Set API Key", command=self.uxSetApiKey)
        self._menuBar.add_cascade(label="API Keys", menu=self._helpMenu)
        
        # Initializes help menu bar
        self._helpMenu = tk.Menu(self._menuBar, tearoff=0)
        self._helpMenu.add_command(label="README", command=self.uxReadMe)
        self._helpMenu.add_command(label="GitHub", command=self.uxGithub)
        self._menuBar.add_cascade(label="Help", menu=self._helpMenu)

        self._root.config(menu=self._menuBar)

        return None