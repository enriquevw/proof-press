"""Shared engine for the clipping tools: OCR, column layout, dictionary, text clean-up.

Used by ocr_clean.py (batch), review_clippings.py (window) and export_clippings.py.
Needs: tesseract, Pillow. Optional: word lists (sudo apt install wspanish wamerican).
"""
from __future__ import annotations

import difflib
import json
import os
import re
import hashlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field, asdict
from pathlib import Path

# Internal id (config folder name). The display name can change without moving anything.
APP_ID = "clipping-review"
APP_NAME = "Proof-Press"
APP_VERSION = "0.9"
APP_AUTHOR = "Enrique Woolfolk"
APP_EMAIL = "hola@enriquewoolfolk.com"
APP_TAGLINE = "Proofread OCR'd newspaper clippings next to the image."

EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}

SYMBOL_FLAGS = [
    (r"\(\s*\)", "empty parentheses"),
    (r"[|\\<>{}\[\]~^_]", "odd symbol"),
    (r"[A-Za-zÁ-ú][0-9]|[0-9][A-Za-zÁ-ú]", "letter/digit mix"),
]

WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)


IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")
# Where the program's own files live: next to this file, or inside a bundled app (PyInstaller).
APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
EXE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else APP_DIR


def quiet_kwargs() -> dict:
    """subprocess options so that helper programs don't flash a console window on Windows."""
    if IS_WIN:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


# Apps started from the Dock / Start menu don't see the Terminal's PATH, so look in the usual places too.
EXTRA_BIN_DIRS = [
    "/opt/local/bin", "/usr/local/bin", "/opt/homebrew/bin",                       # MacPorts, Homebrew
    r"C:\Program Files\Tesseract-OCR", r"C:\Program Files (x86)\Tesseract-OCR",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Tesseract-OCR"),
]


def find_program(name: str) -> str | None:
    exe = name + (".exe" if IS_WIN else "")
    for d in (EXE_DIR / name, APP_DIR / name):              # bundled copy (Windows build)
        if (d / exe).is_file():
            return str(d / exe)
    found = shutil.which(name)
    if found:
        return found
    for d in EXTRA_BIN_DIRS:
        if d and Path(d, exe).is_file():
            return str(Path(d, exe))
    return None


# ------------------------------------------------------------------ config
def config_dir() -> Path:
    if os.environ.get("XDG_CONFIG_HOME"):
        base = os.environ["XDG_CONFIG_HOME"]
    elif IS_WIN and os.environ.get("APPDATA"):
        base = os.environ["APPDATA"]
    else:
        base = str(Path.home() / ".config")
    d = Path(base) / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


SEED_CUSTOM_WORDS = """# Words the spell-check should accept (one per line, any case).
# Right-click a word in the review window > "Add to my dictionary" appends here.
# Add the people and places that appear in your own clippings, for example:
Hermosillo
Guaymas
"""

SEED_FIXES = """# Automatic corrections applied after every OCR run and available in Find & Replace.
# Format:  wrong => right      (whole words, case-sensitive)
# Use this only for OCR slips, not for spellings the newspaper really printed,
# so that the transcription stays faithful to the original.
# Example:
# Hermosilo => Hermosillo
"""

SEED_NAMES = """# Names for the index (export_clippings.py). One per line:
#   Canonical name | variant, variant, ...
# Matching ignores case and accents and also catches near-misses caused by OCR
# (those are marked "fuzzy" in the index so you can check them).
# Replace these examples with the names you are researching.
Rodríguez | Rodrigues
Hermosillo
"""


def open_in_system(target) -> bool:
    """Open a file, folder or mailto: link with the system's default app. False if that failed."""
    target = str(target)
    try:
        if IS_MAC:
            subprocess.Popen(["open", target])
        elif IS_WIN:
            os.startfile(target)                 # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", target])
        return True
    except (OSError, AttributeError):
        return False


def ensure_config_files() -> Path:
    d = config_dir()
    for name, seed in (("custom_words.txt", SEED_CUSTOM_WORDS), ("fixes.txt", SEED_FIXES), ("names.txt", SEED_NAMES)):
        p = d / name
        if not p.exists():
            p.write_text(seed, encoding="utf-8")
    (d / "wordlists").mkdir(exist_ok=True)
    return d


DEFAULT_SETTINGS = {
    "preset": "Medium gray",
    "bg": "#a6a6a6",
    "fg": "#262626",
    "font": "Serif",
    "size": 13,
    "lang": "spa",
    "psm": "auto",
    "upscale": "auto",
    "geometry": "1400x880",
}


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    p = config_dir() / "settings.json"
    try:
        s.update(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s: dict) -> None:
    try:
        (config_dir() / "settings.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_list_file(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def load_fixes() -> list[tuple[str, str]]:
    fixes = []
    for line in read_list_file(ensure_config_files() / "fixes.txt"):
        if "=>" in line:
            a, b = line.split("=>", 1)
            if a.strip():
                fixes.append((a.strip(), b.strip()))
    return fixes


def _word_pattern(wrong: str) -> str:
    pre = r"(?<![^\W\d_])" if wrong[:1].isalpha() else ""
    post = r"(?![^\W\d_])" if wrong[-1:].isalpha() else ""
    return pre + re.escape(wrong) + post


def apply_fixes(text: str, fixes: list[tuple[str, str]]) -> tuple[str, int]:
    total = 0
    for wrong, right in fixes:
        text, n = re.subn(_word_pattern(wrong), lambda m, r=right: r, text)
        total += n
    return text, total


def add_fix(wrong: str, right: str) -> None:
    p = ensure_config_files() / "fixes.txt"
    with p.open("a", encoding="utf-8") as f:
        f.write(f"{wrong} => {right}\n")


def add_custom_word(word: str) -> None:
    p = ensure_config_files() / "custom_words.txt"
    with p.open("a", encoding="utf-8") as f:
        f.write(word + "\n")


# --------------------------------------------------------------- dictionary
def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _read_wordlist(path: str | Path) -> list[str]:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return text.splitlines()


# ------------------------------------------------- bundled word lists (Mac / Windows)
BUNDLED_LISTS = [APP_DIR / "dicts" / "es.txt.gz", APP_DIR / "dicts" / "en.txt.gz"]


def _word_db_path() -> Path | None:
    srcs = [p for p in BUNDLED_LISTS if p.exists()]
    if not srcs:
        return None
    sig = hashlib.sha1("|".join(f"{p.name}:{p.stat().st_size}" for p in srcs).encode()).hexdigest()[:10]
    return config_dir() / f"words-{sig}.sqlite"


def build_word_db() -> Path | None:
    """Turn the bundled word lists into a small database (once), so they need almost no memory."""
    import gzip
    dest = _word_db_path()
    if dest is None or dest.exists():
        return dest
    tmp = dest.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(str(tmp))
    con.execute("CREATE TABLE words (w TEXT, s TEXT, PRIMARY KEY (w, s)) WITHOUT ROWID")
    for src in BUNDLED_LISTS:
        if not src.exists():
            continue
        with gzip.open(src, "rt", encoding="utf-8") as f:
            batch = []
            for line in f:
                w = line.strip().lower()
                if w:
                    batch.append((w, strip_accents(w)))
                if len(batch) >= 50000:
                    con.executemany("INSERT OR IGNORE INTO words VALUES (?, ?)", batch)
                    batch.clear()
            con.executemany("INSERT OR IGNORE INTO words VALUES (?, ?)", batch)
    con.execute("CREATE INDEX isx ON words (s)")
    con.commit()
    con.close()
    for old in config_dir().glob("words-*.sqlite"):                 # older versions of the lists
        old.unlink(missing_ok=True)
    tmp.replace(dest)
    return dest


class WordStore:
    """Read-only look-ups in the bundled word database (one connection per thread)."""

    def __init__(self, path: Path):
        self.uri = path.resolve().as_uri() + "?mode=ro"
        self._local = threading.local()

    def _db(self):
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = sqlite3.connect(self.uri, uri=True, check_same_thread=False)
        return con

    def has(self, w: str) -> bool:
        return self._db().execute("SELECT 1 FROM words WHERE w = ? LIMIT 1", (w,)).fetchone() is not None

    def has_stripped(self, s: str) -> bool:
        return self._db().execute("SELECT 1 FROM words WHERE s = ? LIMIT 1", (s,)).fetchone() is not None

    def with_stripped(self, s: str) -> list[str]:
        return list(dict.fromkeys(r[0] for r in self._db().execute("SELECT w FROM words WHERE s = ?", (s,))))


class _WordSet:
    """Behaves like a set for `in`: small in-memory words plus the bundled database."""

    def __init__(self, mem: set, store: WordStore | None, stripped: bool):
        self.mem, self.store, self.stripped = mem, store, stripped

    def __contains__(self, x) -> bool:
        if x in self.mem:
            return True
        if self.store is None:
            return False
        return self.store.has_stripped(x) if self.stripped else self.store.has(x)

    def __bool__(self) -> bool:
        return bool(self.mem) or self.store is not None

    def __iter__(self):
        return iter(self.mem)


class _ByStripped:
    def __init__(self, mem: dict, store: WordStore | None):
        self.mem, self.store = mem, store

    def get(self, s, default=None):
        out = list(self.mem.get(s, []))
        if self.store is not None:
            out += [w for w in self.store.with_stripped(s) if w not in out]
        return out or (default if default is not None else [])


class Dictionary:
    """Spanish + English word lists, plus the user's own words.

    status(word): 0 = known, 1 = known only if accents are ignored, 2 = unknown.
    """
    SYSTEM_LISTS = [
        "/usr/share/dict/spanish",
        "/usr/share/dict/american-english",
        "/usr/share/dict/british-english",
    ]
    ALPHABET = "abcdefghijklmnopqrstuvwxyzáéíóúüñ"

    def __init__(self):
        self.words: set[str] = set()
        self.stripped: set[str] = set()
        self.by_stripped: dict[str, list[str]] = {}
        self.custom: set[str] = set()
        self.custom_stripped: set[str] = set()
        self.ignored: set[str] = set()
        self.loaded = False
        self.sources: list[str] = []
        self.missing: list[str] = []
        self.hs_dicts: list[str] = []
        self.cache: dict[str, int] = {}
        self.building = False                    # True while the bundled word lists are being prepared
        self.bundled = False

    # --- Hunspell (handles conjugations, plurals, etc.; optional but much better)
    def _find_hunspell(self) -> None:
        exe = find_program("hunspell")
        have = set()
        for d in ("/usr/share/hunspell", "/usr/share/myspell", "/usr/share/myspell/dicts", "/opt/local/share/hunspell",
                  "/usr/local/share/hunspell", "/opt/homebrew/share/hunspell", str(Path.home() / "Library" / "Spelling")):
            have |= {p.stem for p in Path(d).glob("*.dic")} if Path(d).is_dir() else set()
        self.hs_dicts = []
        if exe:
            es = [x for x in ("es_ES", "es_MX", "es") if x in have][:1]
            en = [x for x in ("en_US", "en_GB") if x in have]
            self.hs_dicts = es + en
        self.hs_exe = exe

    def _hs_run(self, args: list[str], text: str) -> str:
        r = subprocess.run([self.hs_exe, "-d", ",".join(self.hs_dicts)] + args, input=text,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", **quiet_kwargs())
        return r.stdout

    def _hs_unknown(self, words) -> set[str]:
        words = [w for w in words if w]
        if not words:
            return set()
        return set(self._hs_run(["-l"], "\n".join(words) + "\n").split("\n")) - {""}

    @staticmethod
    def _accent_variants(w: str) -> list[str]:
        swap = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "úü", "n": "ñ"}
        base = strip_accents(w)
        out = set()
        for i, ch in enumerate(base):
            for rep in swap.get(ch.lower(), ""):
                if ch.isupper():
                    rep = rep.upper()
                out.add(base[:i] + rep + base[i + 1:])
        out.discard(w)
        return sorted(out)

    def prepare(self, words) -> None:
        """Look up many words at once (one Hunspell call) and cache the verdicts."""
        todo = []
        for w in dict.fromkeys(words):
            lw = w.lower().replace("’", "'")
            if lw in self.cache:
                continue
            if len(lw) < 2 or lw in self.ignored or lw in self.words or lw in self.custom:
                self.cache[lw] = 0
            elif not self.hs_dicts:
                sw = strip_accents(lw)
                self.cache[lw] = 1 if (sw in self.stripped or sw in self.custom_stripped) else 2
            else:
                todo.append(w)
        if not todo:
            return
        bad = self._hs_unknown(todo)
        unknown = []
        for w in todo:
            lw = w.lower().replace("’", "'")
            if w not in bad:
                self.cache[lw] = 0
            else:
                unknown.append(w)
        variants = {w: self._accent_variants(w) for w in unknown}
        allv = sorted({v for vs in variants.values() for v in vs})
        bad2 = self._hs_unknown(allv) if allv else set()
        good = {v for v in allv if v not in bad2}
        for w in unknown:
            lw = w.lower().replace("’", "'")
            sw = strip_accents(lw)
            ok = (sw in self.stripped or sw in self.custom_stripped
                  or any(v in good for v in variants[w]))
            self.cache[lw] = 1 if ok else 2

    def load(self) -> "Dictionary":
        files = [p for p in self.SYSTEM_LISTS if Path(p).exists()]
        extra = sorted((config_dir() / "wordlists").glob("*.txt"))
        for p in list(files) + [str(e) for e in extra]:
            try:
                for w in _read_wordlist(p):
                    w = w.strip().lower()
                    if w and not w.startswith("#"):
                        self.words.add(w)
                self.sources.append(Path(p).name)
            except OSError:
                pass
        for w in self.words:
            s = strip_accents(w)
            self.stripped.add(s)
            self.by_stripped.setdefault(s, []).append(w)
        self.reload_custom()
        self._find_hunspell()
        hs_es = any(d.startswith("es") for d in self.hs_dicts)
        has_es = hs_es or Path(self.SYSTEM_LISTS[0]).exists()
        if not hs_es and _word_db_path() is not None:           # no Hunspell Spanish (Mac / Windows): bundled lists
            try:
                if not _word_db_path().exists():
                    self.building = True
                store = WordStore(build_word_db())
                self.words = _WordSet(self.words, store, False)
                self.stripped = _WordSet(self.stripped, store, True)
                self.by_stripped = _ByStripped(self.by_stripped, store)
                self.hs_dicts = []                          # one source of truth for verdicts
                self.bundled = True
                self.sources.append("bundled Spanish + English word lists")
                has_es = True
            except (OSError, sqlite3.Error) as e:
                sys.stderr.write(f"bundled word lists unavailable: {e}\n")
            finally:
                self.building = False
        if not has_es:
            self.missing.append("Spanish")
        self.loaded = bool(self.words) or bool(self.hs_dicts)
        return self

    def reload_custom(self) -> None:
        self.custom = {w.lower() for w in read_list_file(ensure_config_files() / "custom_words.txt")}
        self.custom_stripped = {strip_accents(w) for w in self.custom}
        self.cache.clear()                       # earlier verdicts may no longer hold

    def add_custom(self, word: str) -> None:
        w = word.strip()
        if w and w.lower() not in self.custom:
            add_custom_word(w)
            self.custom.add(w.lower())
            self.custom_stripped.add(strip_accents(w.lower()))
            self.cache.clear()

    def status(self, word: str) -> int:
        lw = word.lower().replace("’", "'")
        if lw in self.ignored:
            return 0
        if lw not in self.cache:
            if lw.endswith("'s") and (lw[:-2] in self.words or lw[:-2] in self.custom):
                return 0
            self.prepare([word])
        return self.cache[lw]

    def suggest(self, word: str, limit: int = 6) -> list[str]:
        lw = word.lower()
        out: list[str] = []

        def add(c):
            if c != lw and c not in out:
                out.append(c)

        for c in self.by_stripped.get(strip_accents(lw), []):
            add(c)
        if self.hs_dicts:
            vs = self._accent_variants(word)
            bad = self._hs_unknown(vs)
            for v in vs:
                if v not in bad:
                    add(v.lower())
            for line in self._hs_run(["-a"], word + "\n").splitlines():
                if line.startswith("&"):
                    for sg in line.split(":", 1)[1].split(","):
                        add(sg.strip().lower())
        letters = self.ALPHABET
        splits = [(lw[:i], lw[i:]) for i in range(len(lw) + 1)]
        edits = set()
        edits.update(a + b[1:] for a, b in splits if b)
        edits.update(a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1)
        edits.update(a + c + b[1:] for a, b in splits if b for c in letters)
        edits.update(a + c + b for a, b in splits for c in letters)
        cands = [e for e in edits if e in self.words or e in self.custom]
        for e in sorted(cands, key=lambda c: (abs(len(c) - len(lw)), c)):
            add(e)
        # also edits of the accent-stripped form (e.g. "tambein" -> "también")
        if len(out) < limit:
            sl = strip_accents(lw)
            for e in sorted(e for e in {sl[:i] + c + sl[i + 1:] for i in range(len(sl)) for c in letters}
                            | {sl[:i] + sl[i + 1:] for i in range(len(sl))}
                            if e in self.stripped):
                for c in self.by_stripped.get(e, []):
                    add(c)
        res = out[:limit]
        if word[:1].isupper():
            res = [r.upper() if word.isupper() and len(word) > 1 else r[:1].upper() + r[1:] for r in res]
        return res


_STOP = set("""a al ante bajo cabe con contra de del desde en entre hacia hasta para por según sin so sobre tras
y e o u ni que si no se su sus mi mis tu tus lo la las los le les me te nos os un una uno unos unas el ella ello
es son fue fui ser ha han he hay hoy ya muy mas más mal bien aquí allí así como cual donde cuando pero sino aun aún
este esta esto ese esa eso mil dos tres seis diez cien the of and to in is it on at by an as or be for from that this""".split())


def find_split_words(text: str, dic: "Dictionary", limit: int = 400):
    """Adjacent pieces separated by one space that are not both words, but whose join is a word.
    Returns [(start, end, joined, context)] with offsets into `text`."""
    toks = [(m.start(), m.end(), m.group()) for m in WORD_RE.finditer(text)]
    pairs = []
    for (s1, e1, a), (s2, e2, b) in zip(toks, toks[1:]):
        if text[e1:s2] == " " and len(a) + len(b) >= 5:
            pairs.append((s1, e2, a, b))
    if not pairs:
        return []
    dic.prepare({w for _, _, a, b in pairs for w in (a, b, a + b)})
    out, last_end = [], -1
    for s, e, a, b in pairs:
        if s < last_end or len(out) >= limit:
            continue
        sa, sb = dic.status(a), dic.status(b)
        weak = lambda w: len(w) <= 4 and w.lower() not in _STOP
        if dic.status(a + b) == 0 and (sa == 2 or sb == 2 or (len(a + b) >= 6 and a.lower() not in _STOP and b.lower() not in _STOP and (weak(a) or weak(b)))):
            ctx = text[max(0, s - 18):e + 18].replace("\n", " ")
            out.append((s, e, a + b, ctx))
            last_end = e
    return out


def should_skip_word(w: str) -> bool:
    return len(w) < 2 or (w.isupper() and len(w) <= 3)


# ---------------------------------------------------------------- text tools
HYPH_RE = re.compile(r"([^\W\d_]+)-[ \t]*\n[ \t]*([^\W\d_]+)")


def _join_hyphens(p: str, dic: Dictionary | None) -> str:
    def repl(m):
        a, b = m.group(1), m.group(2)
        joined = a + b
        if dic is None or not dic.loaded:
            return joined
        if dic.status(joined) <= 1:
            return joined                       # "peni-tentiary" -> penitentiary
        if len(a) >= 3 and len(b) >= 3 and dic.status(a) == 0 and dic.status(b) == 0:
            return a + "-" + b                  # real compound, e.g. teniente-coronel
        return joined
    return HYPH_RE.sub(repl, p)


def unwrap(text: str, dic: Dictionary | None = None) -> str:
    paragraphs = re.split(r"\n\s*\n", text.strip())
    out = []
    for p in paragraphs:
        p = _join_hyphens(p, dic)
        p = re.sub(r"\s*\n\s*", " ", p)
        out.append(p.strip())
    return "\n\n".join(c for c in out if c)


def postprocess(raw: str, dic: Dictionary | None = None, fixes=None) -> str:
    text = unwrap(raw, dic)
    if fixes is None:
        fixes = load_fixes()
    text, _ = apply_fixes(text, fixes)
    return text


def find_flags(name: str, text: str) -> list[str]:
    hits = []
    for line in text.splitlines():
        for pattern, label in SYMBOL_FLAGS:
            for m in re.finditer(pattern, line):
                start = max(0, m.start() - 25)
                hits.append(f"{name} [{label}] ...{line[start:m.end() + 25]}...")
    return hits


def join_columns(texts: list[str]) -> str:
    """A column that stops mid-sentence (or on a hyphen) continues into the next one."""
    out = ""
    for t in (t.strip() for t in texts):
        if not t:
            continue
        if not out:
            out = t
        else:
            out += ("\n\n" if out[-1] in ".!?:;»”\"')" else "\n") + t
    return out


# ---------------------------------------------------------- image primitives
def _pil():
    try:
        from PIL import Image, ImageChops, ImageFilter, ImageOps
    except ImportError:
        sys.exit("This needs Pillow:  sudo apt install python3-pil")
    Image.MAX_IMAGE_PIXELS = None
    return Image, ImageChops, ImageFilter, ImageOps


def _transpose(img):
    Image = _pil()[0]
    return img.transpose(getattr(Image, "Transpose", Image).TRANSPOSE)


def load_gray(path):
    Image, _, _, ImageOps = _pil()
    im = Image.open(path)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg
    return ImageOps.autocontrast(im.convert("L"), cutoff=1)


def _otsu(gray) -> int:
    hist = gray.histogram()[:256]
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    wb = sb = 0
    best, thr = -1.0, 127
    for t in range(256):
        wb += hist[t]
        if wb == 0:
            continue
        wf = total - wb
        if wf == 0:
            break
        sb += t * hist[t]
        mb, mf = sb / wb, (sum_all - sb) / wf
        between = wb * wf * (mb - mf) ** 2
        if between > best:
            best, thr = between, t
    return thr


def ink_of(gray, extra=0):
    thr = max(120, min(170, _otsu(gray) + 20)) + extra
    return gray.point(lambda p, t=thr: 255 if p < t else 0)


def _shift(img, dy):
    """Result row y = source row y+dy; zeros fill the gap."""
    Image = _pil()[0]
    W, H = img.size
    out = Image.new("L", img.size, 0)
    if abs(dy) >= H:
        return out
    if dy >= 0:
        out.paste(img.crop((0, dy, W, H)), (0, 0))
    else:
        out.paste(img.crop((0, 0, W, H + dy)), (0, -dy))
    return out


def _spread(img, length, combine, direction):
    """Combine img with copies of itself shifted by 0..length-1 rows, in log(length) steps."""
    cur, have = img, 1
    while have * 2 <= length:
        cur = combine(cur, _shift(cur, direction * have))
        have *= 2
    if have < length:
        cur = combine(cur, _shift(cur, direction * (length - have)))
    return cur


def _dilate_v(img, r):
    if r <= 0:
        return img
    ImageChops = _pil()[1]
    return ImageChops.lighter(_spread(img, r + 1, ImageChops.lighter, +1),
                              _spread(img, r + 1, ImageChops.lighter, -1))


def dilate(img, dx, dy):
    out = _dilate_v(img, dy)
    if dx > 0:
        out = _transpose(_dilate_v(_transpose(out), dx))
    return out


def thin_ink(ink, T):
    """Ink minus anything thicker than T pixels (headline letters, black scan blocks)."""
    ImageChops = _pil()[1]
    t = _transpose(ink)
    opened = _spread(_spread(t, T + 1, ImageChops.darker, +1), T + 1, ImageChops.lighter, -1)
    return _transpose(ImageChops.subtract(t, opened))


def rule_groups(ink, v_len, T):
    """Long thin vertical lines as (x0, x1, top, bottom). Tolerates faint, wobbly or staggered rules."""
    ImageChops = _pil()[1]
    W, H = ink.size
    thick = dilate(thin_ink(ink, T), 3, 1)
    starts = _spread(thick, v_len, ImageChops.darker, +1)
    xproj, _ = starts.getprojection()
    groups: list[list[int]] = []
    for x, on in enumerate(xproj):
        if on:
            if groups and x - groups[-1][1] <= 3:
                groups[-1][1] = x
            else:
                groups.append([x, x])
    out = []
    max_w = max(24, int(W * 0.02))
    for x0, x1 in groups:
        if x1 - x0 + 1 > max_w:
            continue
        bb = starts.crop((x0, 0, x1 + 1, H)).getbbox()
        out.append((x0, x1, bb[1], min(H - 1, bb[3] - 1 + v_len)))
    return out


def find_vertical_rules(ink, v_len, T):
    """[(x_center, y_top)] of the rules that separate columns (page-edge frames are ignored)."""
    W = ink.size[0]
    rules = []
    for x0, x1, top, _bottom in rule_groups(ink, v_len, T):
        cx = (x0 + x1) // 2
        if W * 0.02 <= cx <= W * 0.98:
            rules.append((cx, top))
    return sorted(rules)


def erase_rules(gray, ink, v_len, h_len, T, body_top=0):
    """Paint long vertical and horizontal lines white, following slanted or broken rules.
    Only ink (and its grey halo) right next to a line is touched, so letters stay intact."""
    Image, ImageChops, ImageFilter, _ = _pil()
    loose = ink_of(gray, 45)                           # includes faint parts and anti-aliased halo
    near = dilate(loose, 1, 1)                         # only used inside the narrow strip along a vertical rule
    near_strict = dilate(ink, 1, 1)                    # for horizontal rules: never treat grey paper as ink
    v_thick = dilate(thin_ink(ink, T), 3, 1)           # rules found with strict ink: faint streaks in paper are not rules
    starts = _spread(v_thick, v_len, ImageChops.darker, +1)
    full = _spread(starts, v_len, ImageChops.lighter, -1)
    if body_top > 0:                                   # faint top end of a rule: run it up to the headline cut
        full = _spread(full, int(0.15 * gray.size[1]), ImageChops.lighter, +1)
        full.paste(0, (0, 0, gray.size[0], body_top))
    corridor = dilate(full, 1, 2 * T)                  # bridges blobs and small gaps along the line
    mask = ImageChops.darker(corridor, near)
    h_src = _transpose(near_strict)
    starts = _spread(h_src, h_len, ImageChops.darker, +1)
    full = _spread(starts, h_len, ImageChops.lighter, -1)
    mask = ImageChops.lighter(mask, _transpose(ImageChops.darker(full, h_src)))
    mask = mask.filter(ImageFilter.MaxFilter(3))
    out = gray.copy()
    out.paste(255, mask=mask)
    return out


def _bands(flags):
    out, y, n = [], 0, len(flags)
    while y < n:
        if flags[y]:
            s = y
            while y < n and flags[y]:
                y += 1
            out.append((s, y))
        else:
            y += 1
    return out


def find_header_cut(ink, min_top):
    """Row in the blank band above the first line of body text (None if there is no header)."""
    Image = _pil()[0]
    W, H = ink.size
    rows = list(ink.resize((1, H), Image.BOX).getdata())
    bands = _bands([v <= 3 for v in rows])
    gaps = sorted(e - s for s, e in bands if s >= min_top and e < H and e - s >= 2)
    g = gaps[len(gaps) // 2] if gaps else 6
    need = max(6, int(1.6 * g))
    cands = [(s, e) for s, e in bands if e <= min_top + int(0.02 * H) and e - s >= need]
    if not cands:
        cut = max(0, min_top - 3)
    else:
        s, e = max(cands, key=lambda b: b[1])
        cut = (s + e) // 2
    return cut if cut >= max(30, 0.04 * H) else None


def gutter_near(ink, body_top, x, win):
    """Centre of the widest blank vertical strip near x (the gap between two text columns)."""
    Image = _pil()[0]
    W, H = ink.size
    body = ink.crop((0, body_top, W, H))
    proj = list(body.resize((W, 1), Image.BOX).getdata())
    nz = sorted(v for v in proj if v > 8)
    med = nz[len(nz) // 2] if nz else 0
    limit = max(2.0, 0.12 * med)
    lo, hi = max(0, x - win), min(W - 1, x + win)
    best, runs, s = None, [], None
    for i in range(lo, hi + 2):
        blank = i <= hi and proj[i] <= limit
        if blank and s is None:
            s = i
        elif not blank and s is not None:
            runs.append((s, i - 1))
            s = None
    runs = [r for r in runs if r[1] - r[0] + 1 >= 3]
    if not runs:
        return x
    best = max(runs, key=lambda r: (r[1] - r[0] + 1) - 0.4 * abs((r[0] + r[1]) // 2 - x))
    return (best[0] + best[1]) // 2


# -------------------------------------------------------------------- layout
@dataclass
class Layout:
    mode: str = "whole"                  # "columns" or "whole"
    header_y: int | None = None
    cuts: list = field(default_factory=list)
    auto: bool = True
    size: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d):
        return Layout(mode=d.get("mode", "whole"), header_y=d.get("header_y"),
                      cuts=list(d.get("cuts", [])), auto=d.get("auto", False), size=list(d.get("size", [])))


def rule_params(W, H):
    """(min vertical rule length, min horizontal rule length, max rule thickness)"""
    return max(80, int(H * 0.06)), int(W * 0.6), max(10, int(W * 0.0075))


def detect_layout(path) -> Layout:
    gray = load_gray(path)
    W, H = gray.size
    ink = ink_of(gray)
    v_len, h_len, T = rule_params(W, H)
    rules = find_vertical_rules(ink, v_len, T)
    if not rules:
        return Layout("whole", None, [], True, [W, H])
    erased = erase_rules(gray, ink, v_len, h_len, T)
    ink2 = ink_of(erased)
    header_y = find_header_cut(ink2, min(t for _, t in rules))
    body_top = header_y or 0
    win = max(24, int(W * 0.02))
    cuts = sorted(gutter_near(ink2, body_top, x, win) for x, _ in rules)
    merged: list[int] = []
    for c in cuts:
        if merged and c - merged[-1] < max(30, int(W * 0.04)):
            merged[-1] = (merged[-1] + c) // 2
        else:
            merged.append(c)
    return Layout("columns", header_y, merged, True, [W, H])


def layout_path(folder: Path, stem: str) -> Path:
    return folder / "layouts" / f"{stem}.json"


def boxes_path(folder: Path, stem: str) -> Path:
    return folder / "boxes" / f"{stem}.json"


def load_layout(folder: Path, stem: str) -> Layout | None:
    try:
        return Layout.from_dict(json.loads(layout_path(folder, stem).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def save_layout(folder: Path, stem: str, layout: Layout, extra: dict | None = None) -> None:
    p = layout_path(folder, stem)
    p.parent.mkdir(exist_ok=True)
    d = layout.to_dict()
    if extra:
        d.update(extra)
    p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def load_boxes(folder: Path, stem: str) -> list | None:
    try:
        return json.loads(boxes_path(folder, stem).read_text(encoding="utf-8"))["words"]
    except (OSError, ValueError, KeyError):
        return None


def save_boxes(folder: Path, stem: str, words: list, size) -> None:
    p = boxes_path(folder, stem)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"size": list(size), "words": words}), encoding="utf-8")


def regions_for(layout: Layout, W: int, H: int):
    if layout.mode != "columns":
        return [(0, 0, W, H)]
    hy = layout.header_y or 0
    regs = []
    if hy >= 10:
        regs.append((0, 0, W, hy))
    edges = [0] + sorted(int(c) for c in layout.cuts) + [W]
    for a, b in zip(edges, edges[1:]):
        if b - a >= 12:
            regs.append((a, hy, b, H))
    return regs


def pick_scale(width: int, upscale) -> int:
    if upscale not in (None, "auto"):
        return int(str(upscale).rstrip("×x"))
    return 2 if width < 300 else 1      # tests on real clippings showed no gain from more


# ----------------------------------------------------------------------- OCR
def tesseract_exe() -> str | None:
    return find_program("tesseract")


def tesseract_env() -> dict:
    env = dict(os.environ)
    exe = tesseract_exe()
    if exe:
        data = Path(exe).parent / "tessdata"
        if (EXE_DIR / "tesseract") in Path(exe).parents or (APP_DIR / "tesseract") in Path(exe).parents:
            env["TESSDATA_PREFIX"] = str(data)          # bundled copy brings its own languages
    return env


def have_tesseract() -> bool:
    return tesseract_exe() is not None


def tesseract_langs() -> set[str]:
    """Languages Tesseract can read here (empty if it is missing)."""
    try:
        r = subprocess.run([tesseract_exe() or "tesseract", "--list-langs"], capture_output=True, text=True,
                           timeout=20, env=tesseract_env(), **quiet_kwargs())
    except (OSError, subprocess.SubprocessError):
        return set()
    return {l.strip() for l in (r.stdout + r.stderr).splitlines()[1:] if l.strip() and " " not in l.strip()}


def tesseract_install_hint() -> str:
    if IS_MAC:
        return ("Install it with MacPorts:  sudo port install tesseract tesseract-spa tesseract-eng\n"
                "(or with Homebrew on newer Macs:  brew install tesseract tesseract-lang)")
    if IS_WIN:
        return ("Install it from the UB Mannheim build (github.com/UB-Mannheim/tesseract/wiki), ticking Spanish\n"
                "under \"Additional language data\", and let it add Tesseract to your PATH.")
    return "Install it with:  sudo apt install tesseract-ocr tesseract-ocr-spa tesseract-ocr-eng"


def _tesseract(img, lang, psm, threads=1):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "c.png"
        img.save(p)
        base = Path(tmp) / "out"
        cmd = [tesseract_exe() or "tesseract", str(p), str(base), "-l", lang]
        if psm:
            cmd += ["--psm", str(psm)]
        cmd += ["txt", "tsv"]
        env = tesseract_env()
        if threads:
            env["OMP_THREAD_LIMIT"] = str(threads)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, **quiet_kwargs())
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "tesseract failed")
        text = (Path(tmp) / "out.txt").read_text(encoding="utf-8")
        tsv = (Path(tmp) / "out.tsv").read_text(encoding="utf-8")
    words = []
    for line in tsv.splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        words.append((int(f[6]), int(f[7]), int(f[8]), int(f[9]), f"{f[2]}.{f[3]}.{f[4]}", f[11], float(f[10])))
    return text, words


def _ink_rows(img, pad=12):
    """First and last row that holds text (with a margin), or None for a blank region."""
    Image = _pil()[0]
    w, h = img.size
    m = max(6, int(w * 0.03))                      # ignore the edges: leftovers of rules live there
    core = img.crop((m, 0, max(m + 1, w - m), h))
    rows = list(ink_of(core).resize((1, h), Image.BOX).getdata())
    idx = [i for i, v in enumerate(rows) if v >= 8]
    if not idx:
        return None
    return max(0, idx[0] - pad), min(h, idx[-1] + pad + 1)


def ocr_layout(path, layout: Layout, lang="spa", psm=None, upscale="auto", threads=1) -> dict:
    """OCR one clipping following `layout`. Returns raw text, word boxes (original-image pixels)."""
    Image = _pil()[0]
    gray = load_gray(path)
    W, H = gray.size
    base = gray
    if layout.mode == "columns":
        ink = ink_of(gray)
        v_len, h_len, T = rule_params(W, H)
        base = erase_rules(gray, ink, v_len, h_len, T, layout.header_y or 0)
        psm = psm or 4
    texts, words, scales = [], [], []
    for idx, (x0, y0, x1, y1) in enumerate(regions_for(layout, W, H)):
        scale = pick_scale(x1 - x0, upscale)
        scales.append(scale)
        if layout.mode != "columns" and scale == 1:
            src = Path(path)
            with Image.open(src) as im:
                crop = im.convert("RGB")
        else:
            crop = base.crop((x0, y0, x1, y1))
            if layout.mode == "columns":                # a short column in a tall crop confuses Tesseract
                rows = _ink_rows(crop)
                if rows is None:
                    texts.append("")
                    continue
                crop = crop.crop((0, rows[0], crop.width, rows[1]))
                y0 += rows[0]
            if scale > 1:
                crop = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
        text, ws = _tesseract(crop, lang, psm, threads)
        texts.append(text.replace("\f", "").strip("\n"))
        for (l, t, w, h, key, tok, conf) in ws:
            words.append([x0 + round(l / scale), y0 + round(t / scale), max(1, round(w / scale)),
                          max(1, round(h / scale)), f"{idx}.{key}", tok, conf])
    if layout.mode == "columns" and layout.header_y and layout.header_y >= 10 and len(texts) > 1:
        head = texts[0].strip()
        body = join_columns(texts[1:])
        raw = (head + "\n\n" + body) if head else body
    elif layout.mode == "columns":
        raw = join_columns(texts)
    else:
        raw = texts[0] if texts else ""
    return {"raw": raw, "words": words, "size": [W, H], "scales": scales}


# ----------------------------------------------------------------- alignment
def norm_token(t: str) -> str:
    s = "".join(c for c in strip_accents(t).lower() if c.isalnum())
    return s or t


def tokenise(text: str):
    return [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", text)]


@dataclass
class Alignment:
    starts: list
    cur_to_ocr: list
    ocr_to_cur: list


def align(ocr_words: list, text: str) -> Alignment:
    """Map each token of the (edited) text to the OCR words it came from, and back."""
    cur = tokenise(text)
    a = [norm_token(w[5]) for w in ocr_words]
    b = [norm_token(t) for _, _, t in cur]
    c2o: list[list[int]] = [[] for _ in b]
    o2c: list[int | None] = [None] * len(a)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        n, m = j2 - j1, i2 - i1
        if tag == "equal":
            for k in range(n):
                c2o[j1 + k] = [i1 + k]
                o2c[i1 + k] = j1 + k
        elif tag == "replace":
            for k in range(n):
                lo = i1 + (k * m) // n
                hi = max(i1 + ((k + 1) * m) // n, lo + 1)
                c2o[j1 + k] = list(range(lo, min(hi, i2)))
            for q in range(m):
                o2c[i1 + q] = j1 + min(n - 1, (q * n) // m)
        elif tag == "insert":
            near = max(0, min(i1 - 1, len(a) - 1)) if a else 0
            for k in range(n):
                c2o[j1 + k] = [near] if a else []
        elif tag == "delete":
            for q in range(m):
                o2c[i1 + q] = min(j1, len(b) - 1) if b else None
    return Alignment([s for s, _, _ in cur], c2o, o2c)


def token_at(al: Alignment, offset: int) -> int:
    return max(0, bisect_right(al.starts, offset) - 1)


# --------------------------------------------------------------- folder tools
def list_images(folder: Path) -> list[Path]:
    return sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in EXTS)


def read_reviewed(folder: Path) -> set[str]:
    p = Path(folder) / "reviewed.txt"
    try:
        return {l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}
    except OSError:
        return set()


def write_reviewed(folder: Path, names: set[str]) -> None:
    (Path(folder) / "reviewed.txt").write_text("\n".join(sorted(names)) + ("\n" if names else ""), encoding="utf-8")


def flagged_names(folder: Path) -> set[str]:
    p = Path(folder) / "review_flags.txt"
    out = set()
    try:
        for l in p.read_text(encoding="utf-8").splitlines():
            if " [" in l:
                out.add(l.split(" [", 1)[0])
    except OSError:
        pass
    return out
