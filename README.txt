PROOF-PRESS  (what changed in each version: CHANGELOG.txt)
OCR newspaper clippings -> clean text -> proofread next to the image.
New here? Read USER-GUIDE.md (also in the app: Help > User guide). This file is the quick reference.

INSTALL (once)
  sudo apt install tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng \
       hunspell hunspell-es hunspell-en-us \
       python3-pil python3-pil.imagetk python3-tk
  Unzip this folder to ~/proof-press/  (keep everything together), then:
       sh ~/proof-press/install.sh      <- adds Proof-Press + icon to your app menu

USE
  1) OCR: open a folder in Proof-Press and it offers to read the images. Or, from the Terminal,
     OCR a folder of clippings (columns detected automatically, all cores but one, low priority):
       cd /path/to/clippings && python3 ~/proof-press/ocr_clean.py
     Options: -l spa+eng  --no-columns  --force  --only FILE.png  --redetect  --debug  --jobs N  --upscale 2
  2) Proofread: open Proof-Press from the app menu (it asks for the folder, and remembers it),
     or:  cd /path/to/clippings && python3 ~/proof-press/review_clippings.py
  3) Export all text with citations + names index:  Tools > Export... / Fix split words...
     (or: python3 ~/proof-press/export_clippings.py)

KEYS
  Ctrl+Enter  save, mark reviewed, next      Alt+Right  skip (keeps typed edits, marks nothing)
  Alt+Left    previous                        F8 / Shift+F8  next / previous suspicious spot
  Ctrl+C / X / V   copy / cut / paste (paste replaces the selection)
  Ctrl+A  select all      Ctrl+Z / Ctrl+Y  undo / redo      Ctrl+S  save (does not mark reviewed)
  Ctrl+F or Ctrl+H  find / replace      F3 / Shift+F3  find next / previous (matches are highlighted green)
  Ctrl +/-  text size       Ctrl+wheel  zoom image       Double-click the image  open it in your image viewer
  Go to #/name box: type a number or part of a file name, then Enter (or the Go button).
  Right-click a word: suggestions, add to dictionary.  Select text, right-click: Change case.
  Click the image: the cursor jumps to that word. "Image follows text" highlights the line you're on.
  Ctrl+O      open another folder            Ctrl+Q  quit      Help > Keyboard shortcuts lists them all.
  Re-OCR...: drag the red column lines / blue header line, then Run OCR (old text kept as .bak).
  Red = unknown word, orange = accent problem, yellow = odd symbol, blue = extra space or tab.

CASE (toolbar "Case" menu, or right-click on selected text; does nothing if nothing is selected)
  ALL CAPS | Sentence case | Title Caps (English small words) | Title Caps (Spanish small words)
  Sentence case handles Spanish openers (¿ ¡ « “), keeps "Sr." / "Gral." style abbreviations, and keeps
  names capitalized: any word you wrote with a capital in your dictionary (custom_words.txt) or in names.txt.

TOOLS MENU
  Clean spacing...        counts, then fixes double spaces, spaces at line starts/ends, tabs, and space before
                          , ; : . ) »   (each can be switched off; "All clippings" keeps copies in clean/.undo/)
  Special characters...   palette: º ª ° № § ¶ † ‡ • ·  ½ ¼ ¾ ⅓ ⅔  æ Æ œ Œ ﬁ ﬂ ﬀ ﬃ ﬄ ß  (also the "More..." button
                          under the text). Select a typed "o" first and click º to replace it.
                          To add characters, edit SPECIAL_SETS near the top of review_clippings.py.
  Open image in system viewer

FILE NAMES -> CITATIONS
  MEXICO_JALISCO_GUADALAJARA_EL-INFORMADOR_1925-MARZO-16_pg1_HEADLINE_extra.png
  becomes: El Informador (Guadalajara, Jalisco, Mexico), 16 marzo 1925, p. 1. "HEADLINE" - extra

YOUR SETTINGS (shared by all folders): ~/.config/clipping-review/
  custom_words.txt  your dictionary     fixes.txt  "wrong => right" auto-fixes at OCR time
  names.txt  Name | variants        settings.json
  errors.log  written if something goes wrong inside the window (send it along if you report a problem)
Made next to your images: raw/ clean/ boxes/ layouts/ exports/ reviewed.txt review_flags.txt
Safety: reviewed clippings are never redone by --force; replaced text is kept as .bak;
        Find&Replace / Clean spacing on all clippings keep copies in clean/.undo/.
Reviewed clippings: edits are not autosaved. Leaving the clipping asks Keep / Discard / Cancel
        (Save & Next and Ctrl+S keep). Tools > Discard changes goes back to the text as you opened it.

License: MIT (see LICENSE). Included third-party software and data: THIRD-PARTY-NOTICES.txt
