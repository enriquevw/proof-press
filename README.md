<p align="center"><img src="assets/proof-press-128.png" width="96" alt=""></p>

<h1 align="center">Proof-Press</h1>

<p align="center"><b>Turn old newspaper clippings into clean, searchable text, and proofread it right next to the original.</b></p>

![Proof-Press: the clipping on the left, its text on the right. The line you're editing is highlighted on the image, and doubtful words are marked in the text.](docs/screenshot.png)

If you collect old newspaper clippings for research, family history or a book, you know the routine:
scan, run OCR, then spend ages checking the text against the image, word by word. Proof-Press makes
that part pleasant.

- **Reads the text for you.** Open a folder of clipping images and Proof-Press reads them (OCR),
  newspaper columns included. Spanish, English, or both.
- **Image and text side by side.** As you move through the text, the matching line lights up on the
  image. Click a word in the image to jump to it in the text.
- **Points at the likely mistakes.** Misread words, wrong accents, stray symbols and double spaces are
  highlighted. Press F8 to jump from one to the next, or right-click a word for suggestions.
- **Keeps track of your progress.** Mark each clipping as reviewed and move on; reviewed text is
  protected from accidental changes.
- **Exports with citations.** One text file with every clipping in date order, each under its
  citation (newspaper, place, date, page), plus an index of the names you're following.

Free and open source. Works on Windows, Mac and Linux.


## Download

**[Get the latest version](https://github.com/enriquevw/proof-press/releases/latest)**

| | |
|---|---|
| **Windows 10 / 11** | `Proof-Press-…-Windows.zip`: unzip and double-click `Proof-Press.exe`. Everything is included. |
| **Mac** (macOS 10.13 and newer) | `Proof-Press-…-Mac.zip`: unzip and move to Applications. Needs [Python 3](https://www.python.org/downloads/macos/) (free); the app tells you if it's missing. |
| **Linux** | See [the user guide](USER-GUIDE.md#1-install). |

The first time you open it, Windows or macOS may warn that the app comes from an unknown developer.
The [user guide](USER-GUIDE.md#1-install) shows how to open it anyway.

**New to it?** Start with the five sample clippings (the Titanic, and Porfirio Díaz's resignation
letter): they're on the welcome screen, or under **Help ▸ Open the sample clippings**.


## Learn more

- **[User guide](USER-GUIDE.md):** everything, in plain steps (also in the app: Help ▸ User guide).
- **[What's new](CHANGELOG.txt)** in each version.
- Questions or ideas: hola@enriquewoolfolk.com


---

## For the technically minded

Proof-Press is written in Python with Tk. Text recognition is done by
[Tesseract](https://github.com/tesseract-ocr/tesseract); spell-checking uses Hunspell where it's
installed, or the bundled Spanish and English word lists.

### Running from source

    git clone https://github.com/enriquevw/proof-press.git
    cd proof-press
    python3 review_clippings.py            # Python 3.8+ with Tk, and Pillow

On Linux, `sh install.sh` adds Proof-Press to your app menu (see the guide for the packages to install).

### Command-line tools

    python3 ocr_clean.py [folder]          # OCR a folder: -l spa+eng  --no-columns  --force
                                           #   --only FILE.png  --redetect  --debug  --jobs N  --upscale 2
    python3 export_clippings.py [folders]  # master text + names index:  --out DIR  --reviewed-only
    python3 review_clippings.py [folder]   # open the window on a folder

### File names become citations

    MEXICO_JALISCO_GUADALAJARA_EL-INFORMADOR_1925-MARZO-16_pg1_HEADLINE-WORDS_note.png
    → El Informador (Guadalajara, Jalisco, Mexico), 16 marzo 1925, p. 1. "HEADLINE WORDS" — note

Partial dates (`1925-MARZO`, `1925`) and estimates (`CA-1925…`, shown as "ca.") work too.

### Where things are kept

- **Next to your images:** `clean/` (your text), `raw/` (untouched OCR), `boxes/` and `layouts/`
  (word positions and columns), `exports/`, `reviewed.txt`, `review_flags.txt`. Images are never changed.
- **Your settings**, shared by all folders: `~/.config/clipping-review/` (Windows:
  `%APPDATA%\clipping-review`). There you'll find `custom_words.txt` (your dictionary), `fixes.txt`
  (`wrong => right` corrections applied after OCR), `names.txt` (`Name | variant, variant` for the
  index), `settings.json` and `errors.log`.
- **Safety nets:** replaced text is kept as `.bak`; changes to all clippings at once keep copies in
  `clean/.undo/`; reviewed clippings are never redone by `--force`.

### Code map

| File | What it does |
|---|---|
| `review_clippings.py` | The window: proofreading, OCR runner, welcome screen, menus |
| `cliplib.py` | Shared engine: column detection, Tesseract, dictionary, text clean-up |
| `ocr_clean.py` | Batch OCR (command line, and used by the window) |
| `export_clippings.py` | Master text, citations, names index |
| `textools.py` | Case changes and spacing clean-up |
| `packaging/` | Mac app builder, Windows notes; `.github/workflows/build.yml` builds both downloads |

Each build runs a self-test (`review_clippings.py --selftest report.json`) on real Windows and Mac
machines before the downloads are made.

### License

MIT, see [LICENSE](LICENSE). Included third-party software and data are listed in
[THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
