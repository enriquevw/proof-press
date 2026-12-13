#!/usr/bin/env python3
"""OCR clipping images with Tesseract, unwrap the text, and flag likely trouble spots.

Run from the folder with the images (the tools can live anywhere):

    python3 ocr_clean.py                       # Spanish; newspaper columns detected automatically
    python3 ocr_clean.py -l spa+eng            # mixed Spanish/English
    python3 ocr_clean.py --no-columns          # treat every image as one block of text
    python3 ocr_clean.py --debug               # also save debug/<name>.png showing where it split
    python3 ocr_clean.py --jobs 1              # one at a time (default: all cores but one, low priority)
    python3 ocr_clean.py --force               # redo everything that is not marked reviewed
    python3 ocr_clean.py --only *Carta*.png    # redo just these (put --only last; old text kept as .bak)

Written next to the images:
    raw/<name>.txt      straight OCR (with columns: headline, then column 1, 2, 3...)
    clean/<name>.txt    unwrapped, hyphens joined (dictionary-aware), your fix list applied
    layouts/<name>.json where the columns were split (the review window can move these lines)
    boxes/<name>.json   word positions, for the "image follows text" feature
    review_flags.txt    spots worth checking
Images listed in reviewed.txt are never redone by --force.
"""
import argparse
import concurrent.futures
import os
import shutil
import sys
import time
from pathlib import Path

import cliplib as c


def _init_worker():
    try:
        os.nice(10)             # stay out of the way of whatever else you are running
    except (OSError, AttributeError):
        pass


def work(task):
    path, cfg = task
    layout = c.Layout.from_dict(cfg["layout"]) if cfg.get("layout") else None
    if layout is None:
        layout = c.detect_layout(path) if cfg["columns"] else c.Layout("whole", None, [], True, [])
    res = c.ocr_layout(path, layout, cfg["lang"], cfg["psm"], cfg["upscale"], threads=cfg["threads"])
    layout.size = res["size"]
    res["layout"] = layout.to_dict()
    return res


def save_debug(path, layout, out):
    from PIL import Image, ImageDraw
    im = Image.open(path).convert("RGB")
    d = ImageDraw.Draw(im)
    W, H = im.size
    for x in layout.cuts:
        d.line([(x, 0), (x, H)], fill=(255, 0, 0), width=max(2, W // 400))
    if layout.header_y:
        d.line([(0, layout.header_y), (W, layout.header_y)], fill=(0, 0, 255), width=max(2, W // 400))
    im.save(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=".", help="folder with images (default: current)")
    ap.add_argument("-l", "--lang", default="spa", help="Tesseract language(s), default spa")
    ap.add_argument("--psm", type=int, help="Tesseract page segmentation mode (default: 4 for columns)")
    ap.add_argument("--no-columns", action="store_true", help="do not split into columns")
    ap.add_argument("--redetect", action="store_true", help="ignore saved layouts and detect columns again")
    ap.add_argument("--upscale", default="auto", choices=["auto", "1", "2", "3"], help="enlarge before OCR (default auto: only tiny crops)")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1), help="images processed at once")
    ap.add_argument("--debug", action="store_true", help="save debug/<name>.png showing the split")
    ap.add_argument("--force", action="store_true", help="redo existing outputs (never touches reviewed ones)")
    ap.add_argument("--only", nargs="+", metavar="FILE", help="process just these images (overwrites; old text kept as .bak)")
    args = ap.parse_args()

    if not c.have_tesseract():
        sys.exit("Tesseract not found:  sudo apt install tesseract-ocr tesseract-ocr-spa")

    folder = Path(args.folder).resolve()
    c.ensure_config_files()
    raw_dir, clean_dir = folder / "raw", folder / "clean"
    raw_dir.mkdir(exist_ok=True)
    clean_dir.mkdir(exist_ok=True)
    debug_dir = folder / "debug"
    if args.debug:
        debug_dir.mkdir(exist_ok=True)

    images = c.list_images(folder)
    if args.only:
        wanted = {Path(n).name for n in args.only} | {Path(n).stem for n in args.only}
        images = [p for p in images if p.name in wanted or p.stem in wanted]
    if not images:
        sys.exit("No images found.")

    reviewed = c.read_reviewed(folder)
    tasks = []
    for img in images:
        clean_path = clean_dir / f"{img.stem}.txt"
        if clean_path.exists() and not (args.force or args.only):
            print(f"skip   {img.name} (already done; use --force to redo)")
            continue
        if args.force and not args.only and img.name in reviewed:
            print(f"skip   {img.name} (already reviewed)")
            continue
        saved = None if (args.redetect or args.no_columns) else c.load_layout(folder, img.stem)
        cfg = dict(lang=args.lang, psm=args.psm, upscale=args.upscale, columns=not args.no_columns,
                   layout=saved.to_dict() if saved else None, threads=1)
        tasks.append((str(img), cfg))
    if not tasks:
        print("Nothing to do.")
        return

    dic = c.Dictionary().load()
    if not dic.loaded:
        print("note: no word lists found, so hyphens are always joined (sudo apt install wspanish wamerican)")
    fixes = c.load_fixes()

    processed, new_hits = set(), []
    t0 = time.time()
    jobs = max(1, min(args.jobs, len(tasks)))
    print(f"OCR {len(tasks)} image(s), {jobs} at a time...")

    def finish(path, res):
        img = Path(path)
        layout = c.Layout.from_dict(res["layout"])
        clean_path = clean_dir / f"{img.stem}.txt"
        if clean_path.exists():
            shutil.copy2(clean_path, clean_path.with_name(clean_path.name + ".bak"))
        raw = res["raw"]
        clean = c.postprocess(raw, dic, fixes)
        (raw_dir / f"{img.stem}.txt").write_text(raw, encoding="utf-8")
        clean_path.write_text(clean + "\n", encoding="utf-8")
        c.save_boxes(folder, img.stem, res["words"], res["size"])
        c.save_layout(folder, img.stem, layout, {"lang": args.lang})
        if args.debug:
            save_debug(img, layout, debug_dir / f"{img.stem}.png")
        hits = c.find_flags(img.name, clean)
        processed.add(img.name)
        new_hits.extend(hits)
        note = f"{len(layout.cuts) + 1} columns" if layout.mode == "columns" else "one block"
        extra = f", {len(hits)} to check" if hits else ""
        print(f"done   {img.name}  ({note}{extra})")

    if jobs == 1:
        for t in tasks:
            try:
                finish(t[0], work(t))
            except Exception as e:
                print(f"ERROR  {Path(t[0]).name}: {e}")
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker) as ex:
            futs = {ex.submit(work, t): t[0] for t in tasks}
            for fut in concurrent.futures.as_completed(futs):
                try:
                    finish(futs[fut], fut.result())
                except Exception as e:
                    print(f"ERROR  {Path(futs[fut]).name}: {e}")

    flags_path = folder / "review_flags.txt"
    kept = []
    if flags_path.exists():
        kept = [l for l in flags_path.read_text(encoding="utf-8").splitlines()
                if not any(l.startswith(n + " [") for n in processed)]
    lines = kept + new_hits
    flags_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"\n{len(processed)} done in {time.time() - t0:.0f}s, {len(new_hits)} spots flagged -> review_flags.txt")


if __name__ == "__main__":
    main()
