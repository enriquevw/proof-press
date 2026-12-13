"""Text helpers for Proof-Press: change case and clean up spacing.

Pure functions (no window), used by review_clippings.py.
"""
from __future__ import annotations

import re
import unicodedata

TOKEN = re.compile(
    r"(?P<w>[^\W\d_]+(?:['’][^\W\d_]+)?)|(?P<end>[.!?…]+)|(?P<nl>\n)|(?P<dig>\d+)|(?P<o>.)",
    re.S,
)

# A period after these does not end a sentence.
ABBREVIATIONS = set(
    "sr sra sres sras srta dr dra lic ing arq prof gral gob cnel tte capt cap ud uds art pág págs núm vs "
    "mr mrs ms st jr".split()
)
# These keep their capital letter when written like "Sr." even in the middle of a sentence.
TITLE_ABBREVIATIONS = set("sr sra sres sras srta dr dra lic ing arq prof gral gob cnel tte capt mr mrs ms st jr".split())

EN_SMALL = set(
    "a an the and but or nor for so yet at by in of on to up as per via vs from into onto over with".split()
)
ES_SMALL = set(
    "a al ante bajo con contra de del desde en entre hacia hasta para por según sin sobre tras "
    "el la los las lo un una unos unas y e o u ni que se su sus".split()
)

SPACING_LABELS = {
    "tabs": "tabs",
    "edges": "spaces at line starts/ends",
    "multi": "double spaces",
    "punct": "spaces before , ; : . ) »",
}


def _strip(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def load_proper() -> dict:
    """Words that must keep a capital: capitalised entries of custom_words.txt and the names in names.txt.
    Returns {lowercase: as written}."""
    import cliplib as c
    d = c.ensure_config_files()
    out = {}
    for w in c.read_list_file(d / "custom_words.txt"):
        if w[:1].isupper():
            out[w.lower()] = w
    for line in c.read_list_file(d / "names.txt"):
        for tok in line.partition("|")[0].split():
            if tok[:1].isupper():
                out[tok.lower()] = tok
    return out


def _convert(text: str, proper: dict | None, mode: str) -> str:
    exact = {k.lower(): v for k, v in (proper or {}).items()}
    loose = {_strip(k): v for k, v in exact.items()}
    small = EN_SMALL if mode == "title_en" else ES_SMALL
    title = mode.startswith("title")
    toks = list(TOKEN.finditer(text))
    last_word = max((i for i, m in enumerate(toks) if m.group("w")), default=-1)
    out = []
    cap, prev = True, ""
    for i, m in enumerate(toks):
        s = m.group()
        if m.group("w"):
            lw = s.lower()
            up = s[:1].upper() + s[1:].lower()
            if lw in exact:
                new = exact[lw]
            elif _strip(lw) in loose:
                new = up
            elif lw in TITLE_ABBREVIATIONS and text[m.end():m.end() + 1] == ".":
                new = up
            elif title:
                big = cap or lw not in small or (mode == "title_en" and i == last_word)
                new = up if big else lw
            else:
                new = up if cap else lw
            out.append(new)
            cap, prev = False, lw
        elif m.group("end"):
            out.append(s)
            if "!" in s or "?" in s:
                nxt = re.search(r"[^\W\d_]", text[m.end():])
                # "¡Hola!, dijo él": keep a lowercase continuation when the text is otherwise mixed case
                cap = not (nxt and nxt.group().islower() and any(ch.isupper() for ch in text))
            elif len(s) > 1 or "…" in s:                 # ellipsis: follow what the original did next
                nxt = re.search(r"[^\W\d_]", text[m.end():])
                cap = bool(nxt and nxt.group().isupper())
            elif prev in ABBREVIATIONS or len(prev) == 1:
                pass                                     # "Sr." or an initial: the sentence goes on
            else:
                cap = True
            prev = ""
        elif m.group("nl"):
            out.append(s)
            cap, prev = True, ""
        elif m.group("dig"):
            out.append(s)
            cap, prev = False, ""
        else:
            out.append(s)
            if title and s == ":":
                cap = True
    return "".join(out)


def upper_case(text: str) -> str:
    return text.upper()


def sentence_case(text: str, proper: dict | None = None) -> str:
    return _convert(text, proper, "sentence")


def title_case(text: str, lang: str = "en", proper: dict | None = None) -> str:
    return _convert(text, proper, "title_en" if lang == "en" else "title_es")


def clean_spacing(text: str, tabs=True, edges=True, multi=True, punct=True):
    """Returns (new_text, {rule: number of fixes})."""
    counts = {}
    if tabs:
        text, counts["tabs"] = re.subn(r"\t+", " ", text)
    if edges:
        text, counts["edges"] = re.subn(r"(?m)^ +| +$", "", text)
    if multi:
        text, counts["multi"] = re.subn(r" {2,}", " ", text)
    if punct:
        text, counts["punct"] = re.subn(r"(?<=\S) +(?=[,;:)»]|\.(?!\.))", "", text)
    return text, counts
