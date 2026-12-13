# Proof-Press user guide

Proof-Press helps you turn scans or photos of old newspaper clippings into clean, searchable text.
It reads the text from each image (OCR), then shows the image and the text side by side so you can
proofread them against each other. When you're done, it exports everything as one text file with a
citation for every clipping, plus an index of the names you are researching.

It was made for Spanish and English newspapers, but works with any clippings Tesseract can read.


## 1. Install

**Windows 10 or 11:** download `Proof-Press-…-Windows.zip`, unzip it somewhere permanent (for
example Documents), and double-click `Proof-Press.exe`. Everything is included, OCR too. If Windows
says "Windows protected your PC", click **More info** then **Run anyway** (this happens because the
app isn't from a registered publisher).

**Mac (macOS 10.13 High Sierra or newer):** download `Proof-Press-…-Mac.zip`, unzip it and move
**Proof-Press** to Applications.

- It needs **Python 3** from python.org (free; version 3.13 works on 10.13 and newer). If it's
  missing, Proof-Press offers to open the download page.
- The first time, macOS warns that it's from an unidentified developer. On macOS 10.13 to 14,
  right-click Proof-Press, choose **Open**, then **Open** again. On macOS 15 and newer, try to open
  it once, then go to **System Settings ▸ Privacy & Security** and click **Open Anyway**.
- The first start sets up an image library (needs the internet once).
- To read text from new images (OCR), install Tesseract. On older Macs use MacPorts
  (macports.org), then in Terminal: `sudo port install tesseract tesseract-spa tesseract-eng`.
  With Homebrew: `brew install tesseract tesseract-lang`.

**Linux (Ubuntu, Zorin, Mint…)**

    sudo apt install tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng \
         hunspell hunspell-es hunspell-en-us \
         python3-pil python3-pil.imagetk python3-tk

Put the `proof-press` folder somewhere permanent, for example in your home folder, then run once:

    sh ~/proof-press/install.sh

Proof-Press now appears in your app menu.

Tesseract (the OCR engine) is only needed to read text from new images. Proofreading clippings
that already have text, like the samples, works without it.

On the Mac, the shortcuts in this guide use **Cmd** instead of Ctrl, and right-click also works as
Ctrl+click.

The very first start on Windows and Mac prepares the spell-check dictionaries, which can take up
to a minute.


## 2. First start

The first time, a welcome window offers two choices:

- **Open a folder…** Pick a folder with your clipping images (PNG, JPG or TIFF).
- **Try the sample clippings:** five historical clippings (the Titanic, and Porfirio Díaz's resignation) to practise on. They are copied to a
  folder called *Proof-Press samples* in your home folder, so you can't break anything.

After that, Proof-Press reopens the last folder you used. Use **File ▸ Open folder…** (Ctrl+O) or
**File ▸ Recent folders** to switch.


## 3. Reading the text (OCR)

When you open a folder whose images have no text yet, Proof-Press offers to read them. Choose:

- **Language:** Spanish, Spanish + English, or English.
- **Layout:** *Newspaper columns* finds the columns by itself (best for most clippings). *One block
  of text* is better for typed documents, letters or single-column pieces.

A progress window shows how far it has got. **Cancel** stops after the images being read at that
moment; the rest can be done later.

Added more images to the folder later? Use **File ▸ Run OCR on new images…**. Only images without
text are read; clippings you have already reviewed are never touched.

**Columns came out wrong on one clipping?** Click **Re-OCR…** in the toolbar. Drag the red lines
onto the gaps between columns and the blue line under the headline, then **Run OCR**. Your previous
text is kept as a `.bak` file.


## 4. Proofreading

The image is on the left, the text on the right. Work through the text, comparing it with the image.

**Highlights in the text**

| Colour | Means |
|---|---|
| Red, underlined | Not a Spanish or English word (often an OCR slip, or a name) |
| Orange, underlined | A real word, but with the wrong accents |
| Yellow | An odd symbol, like `|` or a letter mixed with digits |
| Blue | Double spaces or tabs |

Press **F8** to jump to the next highlight and **Shift+F8** to go back.

**Right-click a word** for spelling suggestions, to add it to your dictionary (names, old spellings),
or to change its case.

**Image follows text:** the line you are on is highlighted in yellow on the image. Click a word in
the image to put the cursor on it in the text. Double-click the image to open it in your image
viewer. (If a clipping says it has no image-follow map, use **Tools ▸ Build image-follow map**.)

**When a clipping is done,** press **Ctrl+Enter** (or **Save & Next**). It's saved, marked
*reviewed*, and the next one opens. **Alt+Right** skips ahead without marking anything.

**Show:** the menu at the top right filters the list: all, unreviewed, reviewed, or flagged.


## 5. Saving, and changing your mind

- Text is saved automatically: when you move to another clipping, and every minute.
- **Reviewed clippings are protected.** If you change one, the status bar says *edited, not saved
  yet*, and when you leave it Proof-Press asks: **Keep changes**, **Discard changes**, or **Cancel**.
  Ctrl+S and Save & Next keep the changes without asking.
- **Tools ▸ Discard changes since opening this clipping** goes back to the text as it was when you
  opened it. Changed your mind again? Ctrl+Z brings your edits back.
- Find & Replace across all clippings keeps copies of the old files in `clean/.undo/`.


## 6. Handy tools

- **Find / Replace** (Ctrl+F): this clipping or the whole folder. *Also fix it automatically in
  future OCR runs* remembers the correction for next time.
- **Case ▾:** ALL CAPS, Sentence case or Title Caps for the selected text.
- **Tools ▸ Clean spacing:** removes double spaces, tabs and spaces before punctuation.
- **Tools ▸ Fix split words:** joins words the OCR broke apart (*liber tad* → *libertad*).
- **Insert bar** under the text: — ¿ ¡ « » accented vowels and more. **More…** (or **Tools ▸ Special
  characters…**) has º ª ° № § ½ and others.
- **Help ▸ Keyboard shortcuts** lists every key.


## 7. Exporting

**File ▸ Export master text + names index…** writes three files to an `exports` folder:

- `master_text.txt`: every clipping, oldest first, each under its citation.
- `names_index.md`: where each name on your names list appears, with a snippet for every mention.
- `names_index.csv`: the same as a table, for LibreOffice or Excel.

**Name your image files like this** and the citations write themselves:

    COUNTRY_STATE_CITY_NEWSPAPER-NAME_YEAR-MONTH-DAY_pgN_HEADLINE-WORDS_note.png

    MEXICO_JALISCO_GUADALAJARA_EL-INFORMADOR_1925-MARZO-16_pg1_GRAN-INCENDIO.png
    → El Informador (Guadalajara, Jalisco, Mexico), 16 marzo 1925, p. 1. "GRAN INCENDIO"

Months can be numbers or names in Spanish or English. Other file names still work; they are just
used as they are.

**Don't know the exact date?** Leave out what you don't know, and add `CA-` in front if it's an estimate:

    THE-SUN_1912-APRIL_HEADLINE.png              → The Sun, abril 1912.
    UNIDENTIFIED-NEWSPAPER_CA-1912_HEADLINE.png  → Unidentified Newspaper, ca. 1912.

The sample clippings use this, since we don't know exactly where they came from (see
`samples/SOURCES.txt`).


## 8. Your own lists

**Help ▸ Open settings folder** opens the folder with your personal files. They are shared by all
your clippings folders:

| File | What it's for |
|---|---|
| `custom_words.txt` | Your dictionary: one word per line. Right-click ▸ Add does this for you. |
| `fixes.txt` | Automatic corrections after OCR, one per line: `wrong => right` |
| `names.txt` | Names for the index: `Canonical name | variant, variant` |
| `wordlists/` | Drop extra word lists here (one word per line, `.txt`) |

Edit them in any text editor (or with **Tools ▸ Edit my dictionary…** and its neighbours); Proof-Press notices the changes when you come back to its window.

Use `fixes.txt` only for OCR slips, not for spellings the newspaper really printed, so your
transcription stays faithful to the original.


## 9. What Proof-Press writes in your folder

Next to your images it creates `clean/` (your text), `raw/` (the untouched OCR), `boxes/` and
`layouts/` (word positions and columns), `exports/`, `reviewed.txt` and `review_flags.txt`.
Your images are never changed. To start over on a clipping, use
**Tools ▸ Revert this clipping to fresh OCR text**.


## 10. Something went wrong?

- **Help ▸ Open error log** shows what happened behind the scenes. Send it along with a description.
- **Mac app doesn't start:** see `~/Library/Logs/Proof-Press.log`.
- **Lots of red words in Spanish:** the Spanish dictionary is missing. On Linux:
  `sudo apt install hunspell hunspell-es`, then reopen Proof-Press.
- **OCR says Tesseract is missing,** or can't read Spanish: follow the instructions in the message.
- Questions or ideas: **Help ▸ About** has the contact address.
