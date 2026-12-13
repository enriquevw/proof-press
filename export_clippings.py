#!/usr/bin/env python3
"""Export your reviewed clippings as one master text file with citations, plus a names index.

    python3 export_clippings.py                      # the current folder -> ./exports/
    python3 export_clippings.py 1928 1929 --out ~/research/exports
    python3 export_clippings.py --reviewed-only      # leave out clippings you have not reviewed yet

Writes:
    master_text.txt     every clipping, oldest first, each under a citation line built from its file name
    names_index.md      who/what is mentioned where, with a snippet for every hit (fuzzy hits are marked)
    names_index.csv     the same as a table (opens in LibreOffice / Excel)

Names come from names.txt in your config folder (~/.config/clipping-review/). Format, one per line:
    Rodríguez | Rodrigues, Rodriguez        (canonical name | optional variants)
Matching ignores case and accents and also catches near-misses caused by OCR; those are marked
"fuzzy" so you can check them against the image.

Citations: file names written like
    MÉXICO_JALISCO_GUADALAJARA_EL-INFORMADOR_1925-MARZO-16_pg1_HEADLINE-WORDS_extra.png
become  El Informador (Guadalajara, Jalisco, México), 16 marzo 1925, p. 1. "HEADLINE WORDS"
Other file names are used as they are.
"""
import argparse
import csv
import re
import sys
import time
from pathlib import Path

import cliplib as c

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
    "oct": 10, "nov": 11, "dec": 12, "ene": 1, "abr": 4, "ago": 8, "dic": 12,
}
SPANISH_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                  "septiembre", "octubre", "noviembre", "diciembre"]
# 1912-ABRIL-16, 1912-04, 1912, and CA-1912... for estimated dates ("circa")
DATE_PART = re.compile(r"(?:(ca)-)?(\d{4})(?:-(\d{1,2}|[^\W\d_]+)(?:-(\d{1,2}))?)?", re.I)
DATE_LOOSE = re.compile(r"(\d{4})\s*[-_ ]\s*(\d{1,2}|[^\W\d_]+)\s*[-_ ]\s*(\d{1,2})")


def _title(s):
    s = s.replace("-", " ").strip()
    return s.title() if s.isupper() else s


def _month(m):
    if m.isdigit():
        n = int(m)
        return n if 1 <= n <= 12 else None
    return MONTHS.get(c.strip_accents(m.lower()))


def parse_citation(stem):
    """Best-effort citation from a file name. Returns dict(citation, sort, date)."""
    parts = stem.split("_")
    di, m = None, None
    for i, p in enumerate(parts):
        mm = DATE_PART.fullmatch(p)
        if mm and 1400 <= int(mm.group(2)) <= time.localtime().tm_year + 1 and (mm.group(3) is None or _month(mm.group(3))):
            di, m = i, mm
            break
    if m is None:
        mm = DATE_LOOSE.search(stem)
        if mm and _month(mm.group(2)):
            y, mo, d = int(mm.group(1)), _month(mm.group(2)), int(mm.group(3))
            date_txt = f"{d} {SPANISH_MONTHS[mo - 1]} {y}"
            return {"citation": f"{stem} ({date_txt})", "sort": (y, mo, d, stem), "date": f"{y:04d}-{mo:02d}-{d:02d}"}
        return {"citation": stem, "sort": (9999, 0, 0, stem), "date": ""}
    ca, y = bool(m.group(1)), int(m.group(2))
    mo = _month(m.group(3)) if m.group(3) else 0
    d = int(m.group(4)) if m.group(4) else 0
    date_txt = " ".join(x for x in (str(d) if d else "", SPANISH_MONTHS[mo - 1] if mo else "", str(y)) if x)
    iso = f"{y:04d}" + (f"-{mo:02d}" if mo else "") + (f"-{d:02d}" if d else "")
    if ca:
        date_txt, iso = "ca. " + date_txt, "ca. " + iso
    before, after = parts[:di], parts[di + 1:]
    paper = _title(before[-1]) if before else ""
    place = ", ".join(_title(p) for p in reversed(before[:-1])) if len(before) > 1 else ""
    page = ""
    if after and re.fullmatch(r"p(?:g|age)?\.?(\d+)", after[0], re.I):
        page = re.sub(r"\D", "", after[0])
        after = after[1:]
    headline = after[0].replace("-", " ").strip() if after else ""
    extra = " · ".join(a.replace("-", " ").strip() for a in after[1:])
    cite = paper or stem
    if place:
        cite += f" ({place})"
    cite += f", {date_txt}"
    if page:
        cite += f", p. {page}"
    cite += "."
    if headline:
        cite += f" “{headline}”"
    if extra:
        cite += f" — {extra}"
    return {"citation": cite, "sort": (y, mo, d, stem), "date": iso}


# --------------------------------------------------------------------- names
def load_names(path=None):
    path = Path(path) if path else c.ensure_config_files() / "names.txt"
    out = []
    for line in c.read_list_file(path):
        canon, _, rest = line.partition("|")
        variants = [v.strip() for v in rest.split(",") if v.strip()]
        if canon.strip():
            out.append((canon.strip(), variants))
    return out


def norm_tokens(text):
    return [(c.strip_accents(m.group().lower()), m.start(), m.end()) for m in re.finditer(r"[^\W_]+", text)]


def lev_le(a, b, k):
    if abs(len(a) - len(b)) > k:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            best = min(best, cur[j])
        if best > k:
            return False
        prev = cur
    return prev[-1] <= k


def token_match(a, b):
    """'exact', 'fuzzy' or None for a text token a against a name token b."""
    if a == b:
        return "exact"
    if len(b) >= 9 and lev_le(a, b, 2):
        return "fuzzy"
    if len(b) >= 5 and lev_le(a, b, 1):
        return "fuzzy"
    return None


def find_name(tokens, name):
    """[(first_token_index, kind)] for a (possibly multi-word) name."""
    nt = [t for t, _, _ in norm_tokens(name)]
    if not nt:
        return []
    hits = []
    n = len(nt)
    for i in range(len(tokens) - n + 1):
        kinds = []
        for k in range(n):
            r = token_match(tokens[i + k][0], nt[k])
            if r is None:
                break
            kinds.append(r)
        else:
            hits.append((i, "fuzzy" if "fuzzy" in kinds else "exact"))
    return hits


def snippet(text, start, end, pad=70):
    a, b = max(0, start - pad), min(len(text), end + pad)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")


# -------------------------------------------------------------------- export
def collect(folders, reviewed_only=False):
    items = []
    for folder in folders:
        folder = Path(folder)
        clean = folder / "clean"
        if not clean.is_dir():
            continue
        reviewed = c.read_reviewed(folder)
        images = {p.stem: p for p in c.list_images(folder)}
        for t in sorted(clean.glob("*.txt")):
            img = images.get(t.stem)
            fname = img.name if img else t.name
            is_rev = fname in reviewed
            if reviewed_only and not is_rev:
                continue
            info = parse_citation(t.stem)
            items.append({"file": fname, "folder": folder.name, "text": t.read_text(encoding="utf-8").strip(),
                          "reviewed": is_rev, **info})
    items.sort(key=lambda it: it["sort"])
    return items


def export_all(folders, out_dir, reviewed_only=False, names_file=None):
    items = collect(folders, reviewed_only)
    if not items:
        raise SystemExit("No clean/*.txt files found in " + ", ".join(str(f) for f in folders))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M")

    # master text -------------------------------------------------------------
    lines = [f"MASTER TEXT — {len(items)} clippings — exported {stamp}",
             "Oldest first. Clippings marked [not reviewed] have not been proofread against the image yet.", ""]
    for it in items:
        lines += ["=" * 78, it["citation"],
                  f"File: {it['file']}   [{'reviewed' if it['reviewed'] else 'not reviewed'}]", "-" * 78,
                  it["text"], ""]
    master = out / "master_text.txt"
    master.write_text("\n".join(lines), encoding="utf-8")

    # names index ---------------------------------------------------------------
    names = load_names(names_file)
    for it in items:
        it["tokens"] = norm_tokens(it["text"])
    md = [f"# Names index", f"{len(items)} clippings · exported {stamp}", ""]
    rows = []
    silent = []
    for canon, variants in names:
        per_clip = []
        total_exact = total_fuzzy = 0
        for it in items:
            seen = {}
            for form in [canon] + variants:
                for idx, kind in find_name(it["tokens"], form):
                    if idx not in seen or kind == "exact":
                        seen[idx] = kind
            if not seen:
                continue
            nform = max(len(norm_tokens(f)) for f in [canon] + variants)
            hits = []
            for idx in sorted(seen):
                s = it["tokens"][idx][1]
                e = it["tokens"][min(idx + nform, len(it["tokens"])) - 1][2]
                hits.append((seen[idx], snippet(it["text"], s, e), it["text"][s:e]))
            ex = sum(1 for h in hits if h[0] == "exact")
            fz = len(hits) - ex
            total_exact += ex
            total_fuzzy += fz
            per_clip.append((it, hits, ex, fz))
            rows.append([canon, it["date"], it["citation"], it["file"], "reviewed" if it["reviewed"] else "not reviewed",
                         ex, fz, hits[0][1]])
        if not per_clip:
            silent.append(canon)
            continue
        md.append(f"## {canon} — {total_exact + total_fuzzy} mentions in {len(per_clip)} clippings"
                  + (f" ({total_fuzzy} fuzzy, please check)" if total_fuzzy else ""))
        for it, hits, ex, fz in per_clip:
            flag = "" if it["reviewed"] else " *(not reviewed)*"
            md.append(f"- **{it['citation']}**  \n  `{it['file']}`{flag} — {ex} exact" + (f", {fz} fuzzy" if fz else ""))
            for kind, snip, found in hits[:6]:
                mark = f"~ fuzzy “{found}”: " if kind == "fuzzy" else ""
                md.append(f"    - {mark}{snip}")
            if len(hits) > 6:
                md.append(f"    - … and {len(hits) - 6} more")
        md.append("")
    if silent:
        md += ["## Not found in any clipping", ", ".join(silent), ""]
    names_md = out / "names_index.md"
    names_md.write_text("\n".join(md), encoding="utf-8")
    names_csv = out / "names_index.csv"
    with names_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["name", "date", "citation", "file", "status", "exact_hits", "fuzzy_hits", "first_snippet"])
        w.writerows(rows)
    return {"master": master, "names_md": names_md, "names_csv": names_csv,
            "clippings": len(items), "names": len(names), "silent": silent}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*", default=["."], help="clippings folders (each with a clean/ folder)")
    ap.add_argument("--out", help="where to write (default: exports/ inside the first folder)")
    ap.add_argument("--reviewed-only", action="store_true", help="skip clippings you have not reviewed")
    ap.add_argument("--names", help="names file (default: names.txt in the config folder)")
    args = ap.parse_args()
    folders = [Path(f).resolve() for f in args.folders]
    out = Path(args.out).expanduser() if args.out else folders[0] / "exports"
    r = export_all(folders, out, args.reviewed_only, args.names)
    print(f"{r['clippings']} clippings, {r['names']} names")
    for k in ("master", "names_md", "names_csv"):
        print("  ", r[k])
    if r["silent"]:
        print("   not found anywhere:", ", ".join(r["silent"]))


if __name__ == "__main__":
    main()
