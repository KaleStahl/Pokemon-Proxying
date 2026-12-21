# Pokemon Proxying

This is a script I made which uses the [Pokemon TCG API](https://pokemontcg.io/) to grab high quality card scans and arranges them in the correct size to print.

## Legacy Usage (Version 0.1.2 and below)
- **(Step 0)** Get a free API key by verifying your email at [https://pokemontcg.io/](https://pokemontcg.io/) and copy it into a .env file. An example file is included in this repo, just rename it to ".env" after pasting the key. This is not strictly required, but reduces rate limiting and speeds up API calls.
- **(Step 1)** For the legacy terminal app, copy and paste your Limitless-format decklist into `decklist.txt`.
- **(Step 2)** Run the ProxiesFromDeck.exe. A python terminal will open. It will show the current settings and give you an option to edit them. Target DPI is the max DPI the code attempts to scale the images to. The output file and decklists paths are just there if you want to make separate files instead of overwriting the same one each time. Drawing grid lines draws lines to help you cut out the proxies. If no edits are needed, you can press enter.
- **(Step 3)** The program will read the decklist and collect the image URLs from the API. It will then tell you if it was unable to find any cards and give you the number of cards found. If it is missing cards, you can exit here without generating a PDF. Otherwise, you can press enter and it will generate a PDF at the desired path which will try to automatically open in the default program (if your system allows it).

## GUI Usage (Version 1.0.0 and above)
- **(Step 0)** Get a free API key by verifying your email at [https://pokemontcg.io/](https://pokemontcg.io/) and copy it into a .env file. An example file is included in this repo, just rename it to ".env" after pasting the key. This is not strictly required, but reduces rate limiting and speeds up API calls.
- **(Step 1)** Run ProxyPrintGUI.exe. In the GUI, choose Limitless or PTCGO/PTCGLive to match the set codes in your decklist, then paste it into the decklist panel. In the GUI, duplicates combine after a brief pause (standard cards by set and number, custom cards by image path). You can also add individual cards using Add Cards without needing to change your decklist in an external editor.
- **(Step 2)** Once you have pasted your decklist, click Fetch Images. This will download and cache the images from your decklist. Depending on the length and image quality, this can take some time.
- **(Step 3)** Once the images are fetched, click Generate Preview to preview your PDF in the right pane. Here you can edit the PDF settings and generate again to see your changes. Once the PDF is to your liking, you can export it with the Export PDF button. The Open PDF button then opens it in your system's default viewer.

### GUI Functionality
- In the GUI, square-corner card images are automatically extended by insetting the card image and sampling its edges into a uniform border. The existing border is measured so the complete border is 2.4 mm; card print dimensions stay unchanged. Use **Options > Select Cards for Corner Extension...** to review the detected cards, filter the list to auto-flagged cards, disable false positives, or select cards the detector missed.
- In the GUI, use **Add Card** to enter a card-name fragment, then click **Search** or press Enter. The progress bar tracks the API search and image preparation while card images load in parallel. Filter the results by set, preview card images on hover, and click cards to stage them in the selection list. Click **Add Cards** to commit the selection to the decklist; closing or canceling the dialog discards it. If a card has no set code for the selected format, it is staged using the `API:<card-id>` identifier, which the app resolves directly.
- In the GUI, use **Add Custom Cards** to add a local image. If a name, set, and number are entered, custom entries use `CUSTOM: [count] name set number "image path"` and the same print sizing as API cards. The count is omitted for one copy. If the set or number is empty, the entry is saved using only the image path and the filename is used as its display name. **Import PNG Folder...** adds each PNG in a selected folder without requiring card metadata.
- In the GUI, use **File > New Workspace** to reset to defaults. If the current decklist or PDF settings have changed, choose to save the workspace, the PDF, both, or neither first. Exiting with unsaved workspace changes prompts for the same choices; the application stays open if saving is canceled or fails. Use **File > Save Workspace** or **File > Load Workspace...** to save or restore the decklist and PDF settings in a readable `.txt` workspace file, separately from the generated PDF. Recent workspaces are listed under **File > Load Recent Workspace**. Workspace, PDF, card-back, and custom-card paths are stored as relative paths when possible so the project can be moved without editing them; Windows paths on another drive remain absolute because a relative path cannot span drives. Images are fetched again when needed. Workspaces do not contain the Pokémon TCG API key. The key can be entered from **Options > API Key**.
- Use **Advanced Options...** in the PDF options panel to customize proxy and card-back identifier text, including bold, italic, color, size, and left/center/right alignment. Card backs default to `Source/ProxyPrintGUI/en_cardback.png`; choose another image with **Browse...**. Select the long or short flip edge to mirror card positions for duplex printing.
- Successfully resolved cards are cached locally by API set and collector number across app runs. Failed lookups are not cached, so a temporary API error does not become a permanent missing-card result. On Windows, remove `%LOCALAPPDATA%\Pokemon-Proxying\card_lookup_cache.sqlite3` to force a refresh.

## Known Issues
- Sometimes promo cards aren't found correctly. This is mainly an API issue exacerbated by my crappy code, so check their documentation for how to find that specific card by editing your decklist.
- Finding images and generating the PDF are slow. Don't worry, it's not your computer. The API is not super fast and my code is not at all optimized to reduce API calls because I'm lazy. Reportlab is also not very fast, so if you are generating 30+ proxies it can take up to a minute to make the PDF.
- The API doesn't always have the highest quality scans, especially for older cards. As such, not all images can be properly scaled to the target DPI.

## History
Version 1.0.0 (2026-12-21) Added the full GUI with image fetching, in-window previews, PDF export, card search, custom-card support, workspace files, recent workspaces, card-back options, and automatic corner extension.

Version 0.1.2 (2026- 5-17) Sped up runtime and fixed querying so cards are almost always found. Expected to be the final terminal application release. Next release should have a functional GUI.

Version 0.1.1 (2026- 5-16) Added ability to change image data for printing.

Version 0.1.0 (2026-5-7) Initial Release with barebones functionality.

## License
The MIT License (MIT)

Copyright (c) 2026 Kale Stahl

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
