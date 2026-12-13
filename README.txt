PROOF-PRESS
OCR newspaper clippings -> clean text -> proofread next to the image.

INSTALL (once)
  sudo apt install tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng \
       hunspell hunspell-es hunspell-en-us \
       python3-pil python3-pil.imagetk python3-tk
  Unzip this folder to ~/proof-press/  (keep everything together), then:
       sh ~/proof-press/install.sh      <- adds Proof-Press + icon to your app menu

USE
  1) OCR a folder of clippings (columns detected automatically, all cores but one, low priority):
       cd /path/to/clippings && python3 ~/proof-press/ocr_clean.py
     Options: -l spa+eng  --no-columns  --force  --only FILE.png  --redetect  --debug  --jobs N  --upscale 2
  2) Proofread: open Proof-Press from the app menu (it asks for the folder, and remembers it),
     or:  cd /path/to/clippings && python3 ~/proof-press/review_clippings.py
  3) Export all text with citations + names index:  Tools > Export... / Fix split words...
     (or: python3 ~/proof-press/export_clippings.py)

KEYS
  Ctrl+Enter  save, mark reviewed, next      Alt+Right  skip (keeps typed edits, marks nothing)
  Alt+Left    previous                        F8 / Shift+F8  next / previous suspicious spot
  Ctrl+H      find/replace                    Ctrl +/-  text size      Ctrl+wheel  zoom image
  Right-click a word: suggestions, add to dictionary.
  Click the image: the cursor jumps to that word. "Image follows text" highlights the line you're on.
  Re-OCR...: drag the red column lines / blue header line, then Run OCR (old text kept as .bak).
  Red = unknown word, orange = accent problem, yellow = odd symbol.

FILE NAMES -> CITATIONS
  MEXICO_SONORA_HERMOSILLO_EL-PUEBLO_1926-MARZO-16_pg1_HEADLINE_extra.png
  becomes: El Pueblo (Hermosillo, Sonora, Mexico), 16 marzo 1926, p. 1. "HEADLINE" - extra

YOUR SETTINGS (shared by all folders): ~/.config/clipping-review/
  custom_words.txt  your dictionary     fixes.txt  "wrong => right" auto-fixes at OCR time
  names.txt  Name | variants        settings.json
Made next to your images: raw/ clean/ boxes/ layouts/ exports/ reviewed.txt review_flags.txt
Safety: reviewed clippings are never redone by --force; replaced text is kept as .bak;
        Find&Replace on all clippings keeps copies in clean/.undo/.
