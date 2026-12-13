#!/usr/bin/env python3
"""Review window for OCR'd clippings: the image on the left, your editable text on the right.

Run it from the folder with the clippings (after ocr_clean.py):

    python3 review_clippings.py                 # current folder
    python3 review_clippings.py /path/to/folder

Highlights in the text:  red = word not in Spanish or English, orange = valid only if accents are ignored,
yellow = odd symbol, blue = extra space or tab.  F8 / Shift+F8 jump to the next / previous one.
Right-click a word for suggestions or to add it to your dictionary.

Keys:  Ctrl+Enter  save, mark reviewed, next        Alt+Right  skip ahead (nothing marked)
       Alt+Left    previous                          F8 / Shift+F8  next / previous suspicious spot
       Ctrl+F / Ctrl+H  find / replace               F3 / Shift+F3  find next / previous
       Ctrl+C / X / V / A / Z / Y  copy, cut, paste, select all, undo, redo     Ctrl+S  save
       Ctrl +/-  text size       Ctrl+wheel  zoom image       Double-click image  open it in your image viewer
"""
from __future__ import annotations

import contextlib
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
from bisect import bisect_right
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

try:
    from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageTk
except ImportError:
    sys.exit("This needs Pillow with Tk support:  " + ("sudo apt install python3-pil.imagetk"
             if sys.platform.startswith("linux") else "python3 -m pip install pillow"))

import cliplib as c
import ocr_clean as ocr
import textools as tt

PRESETS = {
    "Light": ("#ffffff", "#1a1a1a"),
    "Medium gray": ("#a6a6a6", "#262626"),
    "Dark": ("#1f1f1f", "#d9d9d9"),
    "Sepia": ("#f0e6d2", "#3b2f1e"),
}
FONT_CHOICES = {
    "Serif": ["DejaVu Serif", "Liberation Serif", "Noto Serif", "Times New Roman", "Georgia"],
    "Sans": ["DejaVu Sans", "Liberation Sans", "Noto Sans", "Ubuntu", "Arial"],
    "Mono": ["DejaVu Sans Mono", "Liberation Mono", "Ubuntu Mono", "Noto Sans Mono", "Courier New"],
}
INSERT_CHARS = ["—", "–", "¿", "¡", "«", "»", "“", "”", "‘", "’", "ñ", "ü"]
VOWELS = ["á", "é", "í", "ó", "ú"]
FILTERS = ["All", "Unreviewed", "Reviewed", "Flagged"]

# Special characters palette (Tools > Special characters...). Add your own characters to these lines.
SPECIAL_SETS = [
    ("Ordinals and marks", "º ª ° № § ¶ † ‡ • ·"),
    ("Fractions", "½ ¼ ¾ ⅓ ⅔"),
    ("Ligatures", "æ Æ œ Œ ﬁ ﬂ ﬀ ﬃ ﬄ ß"),
]

# Linux (X11) hardware keycodes, so Ctrl shortcuts still work with a non-Latin keyboard layout.
LETTER_KEYCODES = {38: "a", 54: "c", 55: "v", 53: "x", 39: "s", 41: "f", 43: "h", 52: "z", 29: "y"}
ENTER_KEYSYMS = ("Return", "KP_Enter", "ISO_Enter")
ENTER_KEYCODES = (36, 104)


def blend(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def make_idx(content: str):
    """Function turning a character offset in `content` into a Tk 'line.column' index."""
    starts, pos = [], 0
    for ln in content.split("\n"):
        starts.append(pos)
        pos += len(ln) + 1

    def idx(off):
        i = bisect_right(starts, off) - 1
        return f"{i + 1}.{off - starts[i]}"
    return idx


# Platform keys: Cmd on the Mac, Ctrl elsewhere (Ctrl also keeps working on the Mac).
MOD_KEY = "Command" if c.IS_MAC else "Control"
MOD = "Cmd" if c.IS_MAC else "Ctrl"
ALT_MASK = 0x10 if c.IS_MAC else 0x8                     # Option on the Mac, Alt elsewhere


def bind_right_click(widget, fn):
    """Right-click: button 3, plus button 2 and Ctrl+click on the Mac."""
    widget.bind("<Button-3>", fn)
    if c.IS_MAC:
        widget.bind("<Button-2>", fn)
        widget.bind("<Control-Button-1>", fn)


def mod_label(text: str) -> str:
    return text.replace("Ctrl", MOD) if c.IS_MAC else text


LANG_CHOICES = [("Spanish", "spa"), ("Spanish + English", "spa+eng"), ("English", "eng")]
LANG_NAMES = {"spa": "Spanish", "eng": "English"}
APP_DIR = c.APP_DIR
SAMPLES_DIR = APP_DIR / "samples"


def images_without_text(folder: Path) -> list:
    clean = Path(folder) / "clean"
    return [p for p in c.list_images(folder) if not (clean / f"{p.stem}.txt").exists()]


def prepare_samples() -> Path | None:
    """Copy the bundled sample clippings to a folder of the user's own (so the app folder stays clean)."""
    if not SAMPLES_DIR.is_dir() or not c.list_images(SAMPLES_DIR):
        return None
    dest = Path.home() / "Proof-Press samples"
    if not dest.exists():
        shutil.copytree(SAMPLES_DIR, dest)
    return dest


class OcrRunner:
    """Ask for OCR options, OCR the images that have no text yet, and show progress with Cancel.

    on_done(result) gets run_batch's result dict, or None if the user backed out before starting.
    """

    def __init__(self, parent, folder, on_done, settings, dic=None, intro=None):
        self.parent, self.folder, self.on_done = parent, Path(folder), on_done
        self.settings, self.dic = settings, dic
        self.todo = images_without_text(self.folder)
        self.cancel = threading.Event()
        self.q: queue.Queue = queue.Queue()
        if not c.have_tesseract():
            messagebox.showinfo("OCR", "Proof-Press needs Tesseract to read text from images, and it is not installed.\n\n"
                                + c.tesseract_install_hint() + "\n\nThen open the folder again.", parent=parent)
            on_done(None)
            return
        self.win = tk.Toplevel(parent)
        self.win.title("Read text from images (OCR)")
        self.win.transient(parent)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self.back_out)
        self.ask(intro)

    def ask(self, intro):
        f = self.frame = tk.Frame(self.win, padx=18, pady=14)
        f.pack(fill="both")
        n = len(self.todo)
        tk.Label(f, justify="left", wraplength=420, text=intro or
                 f"{n} image{'s' if n != 1 else ''} in “{self.folder.name}” {'have' if n != 1 else 'has'} no text yet. "
                 "Proof-Press can read the text from them now (OCR).").pack(anchor="w", pady=(0, 10))
        tk.Label(f, text="Language of the clippings", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        self.lang = tk.StringVar(value=self.settings.get("lang", "spa") if self.settings.get("lang") in
                                 [v for _, v in LANG_CHOICES] else "spa")
        for label, val in LANG_CHOICES:
            tk.Radiobutton(f, text=label, variable=self.lang, value=val).pack(anchor="w", padx=10)
        tk.Label(f, text="Layout", font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(8, 0))
        self.columns = tk.BooleanVar(value=self.settings.get("ocr_columns", True))
        tk.Radiobutton(f, text="Newspaper columns: find them automatically", variable=self.columns, value=True).pack(anchor="w", padx=10)
        tk.Radiobutton(f, text="One block of text per image", variable=self.columns, value=False).pack(anchor="w", padx=10)
        tk.Label(f, fg="#555", justify="left", wraplength=420,
                 text="You can fix a clipping's columns later with Re-OCR… Clippings you have marked reviewed are never redone."
                 ).pack(anchor="w", pady=(8, 0))
        b = tk.Frame(f, pady=10)
        b.pack()
        tk.Button(b, text="Start", default="active", font=("TkDefaultFont", 10, "bold"), command=self.start).pack(side="left", padx=4)
        tk.Button(b, text="Not now", command=self.back_out).pack(side="left", padx=4)
        self.win.bind("<Return>", lambda e: self.start())
        self.win.bind("<Escape>", lambda e: self.back_out())

    def back_out(self):
        self.win.destroy()
        self.on_done(None)

    def start(self):
        lang = self.lang.get()
        have = c.tesseract_langs()
        missing = [x for x in lang.split("+") if have and x not in have]
        if missing:
            names = " and ".join(LANG_NAMES.get(x, x) for x in missing)
            messagebox.showinfo("OCR", f"Tesseract is installed but can't read {names} yet.\n\n"
                                + c.tesseract_install_hint(), parent=self.win)
            return
        self.settings.update(lang=lang, ocr_columns=self.columns.get())
        c.save_settings(self.settings)
        tasks = ocr.plan_tasks(self.folder, lang, None, self.settings.get("upscale", "auto"), self.columns.get(),
                               log=lambda m: None)
        self.total = len(tasks)
        if not tasks:
            self.win.destroy()
            self.on_done({"done": [], "errors": [], "flags": 0, "cancelled": False})
            return
        # switch the window to progress
        self.frame.destroy()
        self.win.unbind("<Return>")
        self.win.bind("<Escape>", lambda e: self.stop())
        self.win.protocol("WM_DELETE_WINDOW", self.stop)
        f = tk.Frame(self.win, padx=18, pady=14)
        f.pack(fill="both")
        self.msg = tk.Label(f, text=f"Reading 0 of {self.total}…", font=("TkDefaultFont", 10, "bold"), anchor="w")
        self.msg.pack(fill="x")
        self.bar = ttk.Progressbar(f, length=420, maximum=self.total, mode="determinate")
        self.bar.pack(pady=8)
        self.cur = tk.Label(f, text="", fg="#555", anchor="w", width=60)
        self.cur.pack(fill="x")
        self.stop_btn = tk.Button(f, text="Cancel", command=self.stop)
        self.stop_btn.pack(pady=(10, 0))
        self.t0 = time.time()
        dic = self.dic if (self.dic is not None and self.dic.loaded) else None

        def work():
            try:
                res = ocr.run_batch(self.folder, tasks, lang, ocr.default_jobs(), dic=dic, log=lambda m: None,
                                    progress=lambda d, t, n, e: self.q.put(("step", d, n, e)),
                                    cancelled=self.cancel.is_set)
                self.q.put(("end", res))
            except Exception as ex:                      # shown in the window
                self.q.put(("end", {"done": [], "errors": [("(all)", str(ex))], "flags": 0, "cancelled": False}))
        threading.Thread(target=work, daemon=True).start()
        self.win.after(150, self.poll)

    def stop(self):
        if not self.cancel.is_set():
            self.cancel.set()
            self.stop_btn.config(state="disabled")
            self.msg.config(text="Stopping after the images being read now…")

    def poll(self):
        while True:
            try:
                m = self.q.get_nowait()
            except queue.Empty:
                break
            if m[0] == "step":
                _, d, name, err = m
                self.bar["value"] = d
                if not self.cancel.is_set():
                    left = (time.time() - self.t0) / d * (self.total - d) if d else 0
                    eta = f" · about {int(left // 60)} min {int(left % 60)} s left" if d and left > 5 else ""
                    self.msg.config(text=f"Reading {d} of {self.total}{eta}")
                self.cur.config(text=("Problem with " if err else "Done: ") + name)
            else:
                self.finish(m[1])
                return
        self.win.after(150, self.poll)

    def finish(self, res):
        self.win.destroy()
        done, errs = len(res["done"]), res["errors"]
        if errs or res["cancelled"]:
            lines = [f"{done} image{'s' if done != 1 else ''} read."]
            if res["cancelled"]:
                lines.append("Stopped before the rest; File ▸ Run OCR on new images… continues later.")
            if errs:
                lines.append(f"{len(errs)} could not be read:")
                lines += [f"  {n}: {e[:120]}" for n, e in errs[:8]]
            messagebox.showinfo("OCR", "\n".join(lines), parent=self.parent)
        self.on_done(res)


SHORTCUTS = [
    ("Moving around", [
        ("Ctrl+Enter", "Save, mark reviewed, go to the next clipping"),
        ("Alt+Right / Alt+Left", "Next / previous clipping (nothing marked)"),
        ("F8 / Shift+F8", "Next / previous suspicious spot"),
        ("Go to box + Enter", "Jump to a clipping by number or part of its name"),
    ]),
    ("Editing", [
        ("Ctrl+C / X / V", "Copy, cut, paste"),
        ("Ctrl+A", "Select all"),
        ("Ctrl+Z / Ctrl+Y", "Undo / redo"),
        ("Ctrl+S", "Save (on a reviewed clipping: keep the changes)"),
        ("Ctrl+F or Ctrl+H", "Find / replace"),
        ("F3 / Shift+F3", "Find next / previous"),
        ("Right-click a word", "Suggestions, add to dictionary, change case"),
    ]),
    ("View", [
        ("Ctrl + / Ctrl -  / Ctrl+0", "Text size bigger / smaller / reset"),
        ("Ctrl+mouse wheel", "Zoom the image"),
        ("Click the image", "Put the cursor on that word"),
        ("Double-click the image", "Open it in your image viewer"),
    ]),
    ("Files", [
        ("Ctrl+O", "Open another clippings folder"),
        ("Ctrl+Q", "Quit"),
    ]),
]
MAX_RECENT = 5


CANCEL = object()                                        # save_text() result when the user cancels


class App:
    def __init__(self, folder: str):
        c.ensure_config_files()
        self.settings = c.load_settings()
        if not self.read_folder(folder):
            sys.exit("No images with a matching clean/<name>.txt here. Run ocr_clean.py first.")

        self.dic = c.Dictionary()
        self.dic_ready = False
        self.custom_mtime = self._custom_mtime()
        threading.Thread(target=self._load_dict, daemon=True).start()

        # image / text state
        self.pil_base = self.pil_adj = None
        self.photo = None
        self.zoom = 1.0
        self.loading = False
        self.saved_content = ""
        self.opened_content = ""                         # text as it was when the clipping was opened
        self.boxes = None
        self.line_boxes = {}
        self.align = None
        self.align_dirty = True
        self.after_analyze = self.after_align = self.after_adjust = None
        self.msg_job = None
        self.drag = None
        self.press = None
        self.moved = False
        self.split_mode = False
        self.layout = None
        self.job_q: queue.Queue = queue.Queue()
        self.job_running = False
        self.find_win = None
        self.chars_win = None
        self.spacing_win = None

        self.build_ui()
        self.apply_theme()
        self.remember_folder(self.folder)
        self.refresh_visible()
        self.load(self.index)
        new = len(images_without_text(self.folder))
        if new:
            self.note(f"{new} image(s) here have no text yet: File ▸ Run OCR on new images…", 12000)
        self.root.after(300, self.poll_dict)
        self.root.after(150, self.poll_jobs)
        self.root.after(60000, self.autosave)

    # --------------------------------------------------------------- folders
    @staticmethod
    def clipping_items(folder: Path):
        clean = folder / "clean"
        return [p for p in c.list_images(folder) if (clean / f"{p.stem}.txt").exists()]

    def read_folder(self, folder) -> bool:
        """Point the window at another clippings folder (data only). False if it has nothing to review."""
        folder = Path(folder).expanduser().resolve()
        items = self.clipping_items(folder) if folder.is_dir() else []
        if not items:
            return False
        self.folder = folder
        self.clean_dir = folder / "clean"
        self.items = items
        self.reviewed = c.read_reviewed(folder)
        self.flagged = c.flagged_names(folder)
        self.index = next((i for i, p in enumerate(items) if p.name not in self.reviewed), 0)
        self.visible = list(range(len(items)))
        return True

    def remember_folder(self, folder: Path):
        f = str(folder)
        recent = [r for r in self.settings.get("recent_folders", []) if r != f and Path(r).is_dir()]
        self.settings["recent_folders"] = [f] + recent[:MAX_RECENT - 1]
        self.settings["last_folder"] = f
        c.save_settings(self.settings)
        self.build_recent_menu()

    def open_folder_dialog(self):
        picked = filedialog.askdirectory(parent=self.root, title="Open a clippings folder",
                                         initialdir=str(self.folder.parent), mustexist=True)
        if picked:
            self.open_folder(picked)

    def open_folder(self, folder):
        folder = Path(folder).expanduser()
        if self.job_running:
            self.note("Wait for the OCR job to finish before switching folders.", 5000)
            return
        if not folder.is_dir():
            messagebox.showinfo(c.APP_NAME, f"That folder no longer exists:\n{folder}", parent=self.root)
            self.remember_folder(self.folder)            # drops it from Recent
            return
        if not self.clipping_items(folder.resolve()):
            if not c.list_images(folder):
                messagebox.showinfo(c.APP_NAME, "There are no clipping images (PNG, JPG or TIFF) in that folder.", parent=self.root)
                return
            if not self.settle():
                return
            self.start_ocr(folder, then_open=True)
            return
        if not self.settle():
            return
        for w in (self.spacing_win,):
            if w is not None and w.winfo_exists():
                w.destroy()
        self.exit_split(quiet=True)
        self.read_folder(folder)
        self.filter_var.set("All")
        self.remember_folder(self.folder)
        self.refresh_visible()
        self.load(self.index)
        new = len(images_without_text(self.folder))
        self.note(f"Opened {self.folder.name}: {len(self.items)} clippings."
                  + (f"  {new} new image(s) have no text yet: File ▸ Run OCR on new images…" if new else ""), 9000)

    def start_ocr(self, folder, then_open=False):
        """OCR the images without text in `folder`; then open it, or refresh the current folder."""
        if self.job_running:
            self.note("An OCR job is already running.", 4000)
            return
        self.job_running = True
        folder = Path(folder).resolve()

        def done(res):
            self.job_running = False
            if res is None:
                return
            if then_open:
                if self.clipping_items(folder):
                    self.open_folder(folder)
            else:
                self.refresh_folder()
                if res["done"]:
                    self.note(f"OCR finished: {len(res['done'])} new clipping(s) ready.", 8000)
        OcrRunner(self.root, folder, done, self.settings, self.dic if self.dic_ready else None)

    def ocr_new_images(self):
        if not images_without_text(self.folder):
            self.note("Every image in this folder already has text.", 4000)
            return
        if self.settle():
            self.start_ocr(self.folder)

    def refresh_folder(self):
        """Re-read the folder after new clippings were added, staying on the current clipping."""
        cur = self.items[self.index].name
        self.read_folder(self.folder)
        self.index = next((i for i, p in enumerate(self.items) if p.name == cur), self.index)
        self.refresh_visible()
        self.load(self.index)

    def open_samples(self):
        dest = prepare_samples()
        if dest is None:
            messagebox.showinfo(c.APP_NAME, "This copy of Proof-Press has no sample clippings.", parent=self.root)
            return
        self.open_folder(dest)

    def build_recent_menu(self):
        m = getattr(self, "recent_menu", None)
        if m is None:
            return
        m.delete(0, "end")
        recent = self.settings.get("recent_folders", [])
        if not recent:
            m.add_command(label="(none yet)", state="disabled")
        for r in recent:
            m.add_command(label=r, command=lambda r=r: self.open_folder(r))

    # ------------------------------------------------------------------ help
    def show_about(self):
        win = tk.Toplevel(self.root)
        win.title(f"About {c.APP_NAME}")
        win.transient(self.root)
        win.resizable(False, False)
        f = tk.Frame(win, padx=28, pady=20)
        f.pack()
        icon = Path(__file__).resolve().parent / "assets" / "proof-press-128.png"
        if icon.exists():
            win._img = tk.PhotoImage(file=str(icon))
            tk.Label(f, image=win._img).pack(pady=(0, 8))
        tk.Label(f, text=f"{c.APP_NAME} v{c.APP_VERSION}", font=("TkDefaultFont", 15, "bold")).pack()
        tk.Label(f, text=c.APP_TAGLINE).pack(pady=(4, 10))
        tk.Label(f, text=f"© {c.APP_AUTHOR}").pack()
        link = tk.Label(f, text=c.APP_EMAIL, fg="#1a5fb4", cursor="hand2", font=("TkDefaultFont", 10, "underline"))
        link.pack()
        link.bind("<Button-1>", lambda e: c.open_in_system(f"mailto:{c.APP_EMAIL}?subject={c.APP_NAME}%20v{c.APP_VERSION}"))
        b = tk.Frame(f, pady=14)
        b.pack()
        tk.Button(b, text="What's new", command=self.show_changelog).pack(side="left", padx=4)
        tk.Button(b, text="Close", command=win.destroy).pack(side="left", padx=4)
        win.bind("<Escape>", lambda e: win.destroy())

    def text_window(self, title, content, size="640x520"):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.transient(self.root)
        win.geometry(size)
        t = tk.Text(win, wrap="word", padx=12, pady=10, font=("TkFixedFont", 10))
        sb = tk.Scrollbar(win, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        t.insert("1.0", content)
        t.configure(state="disabled")
        win.bind("<Escape>", lambda e: win.destroy())
        return win

    def show_changelog(self):
        p = Path(__file__).resolve().parent / "CHANGELOG.txt"
        try:
            content = p.read_text(encoding="utf-8")
        except OSError:
            content = "CHANGELOG.txt was not found next to the program."
        self.text_window(f"{c.APP_NAME}: what's new", content)

    def show_guide(self):
        try:
            content = (APP_DIR / "USER-GUIDE.md").read_text(encoding="utf-8")
        except OSError:
            content = "USER-GUIDE.md was not found next to the program."
        self.text_window(f"{c.APP_NAME}: user guide", content, "760x640")

    def show_shortcuts(self):
        lines = []
        for section, rows in SHORTCUTS:
            lines.append(section.upper())
            lines += [f"  {mod_label(k):<28}{mod_label(v)}" for k, v in rows]
            lines.append("")
        lines.append("Highlights: red = unknown word, orange = accent problem, yellow = odd symbol, blue = extra space.")
        self.text_window(f"{c.APP_NAME}: keyboard shortcuts", "\n".join(lines), "720x560")

    def open_error_log(self):
        p = c.config_dir() / "errors.log"
        if not p.exists():
            self.note("No errors have been logged. Good news!", 4000)
            return
        self.open_path(p)

    # ------------------------------------------------------------ dictionary
    def _custom_mtime(self):
        try:
            return (c.config_dir() / "custom_words.txt").stat().st_mtime
        except OSError:
            return 0

    def _load_dict(self):
        try:
            self.dic.load()
        finally:
            self.dic_ready = True

    def poll_dict(self):
        if not self.dic_ready:
            if self.dic.building:
                self.legend.config(text="Preparing the spell-check dictionaries (first start only, may take a minute)…")
            self.root.after(300, self.poll_dict)
            return
        self.analyze()
        linux = sys.platform.startswith("linux")
        if "Spanish" in self.dic.missing:
            fix = "  Fix: sudo apt install hunspell hunspell-es hunspell-en-us  (then reopen)" if linux else ""
            self.legend.config(text="No Spanish dictionary found, so Spanish words show red." + fix, fg="#b00020")
        elif self.dic.loaded:
            self.legend.config(text="red = not Spanish/English · orange = accent problem · yellow = odd symbol · blue = extra space   (F8: next)")
        else:
            fix = "sudo apt install wspanish wamerican  ·  " if linux else ""
            self.legend.config(text=f"Spell-check off: {fix}yellow = odd symbol · blue = extra space")

    # --------------------------------------------------------------------- UI
    def build_ui(self):
        self.root = root = tk.Tk(className="Proof-press")
        root.report_callback_exception = self.on_tk_error
        root.title(c.APP_NAME)
        self.build_menubar()
        try:
            icon = Path(__file__).resolve().parent / "assets" / "proof-press-256.png"
            if icon.exists():
                self._icon = tk.PhotoImage(file=str(icon))
                root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        root.geometry(self.settings.get("geometry", "1400x880"))
        fams = set(tkfont.families())
        self.font_families = {k: next((f for f in v if f in fams), None) for k, v in FONT_CHOICES.items()}
        self.font_families["Mono"] = self.font_families["Mono"] or "TkFixedFont"
        self.font = tkfont.Font(family=self.font_families.get(self.settings["font"]) or "TkDefaultFont",
                                size=int(self.settings["size"]))

        # find / replace state (kept while the window is closed, so F3 keeps working)
        self.fr = {"find": tk.StringVar(), "repl": tk.StringVar(), "word": tk.BooleanVar(value=True),
                   "case": tk.BooleanVar(value=True), "scope": tk.StringVar(value="this")}
        self.fr["find"].trace_add("write", lambda *a: self.refresh_find_hl())

        # --- bottom bar (packed first so it keeps its space)
        bottom = tk.Frame(root)
        bottom.pack(side="bottom", fill="x", padx=8, pady=6)
        tk.Button(bottom, text="◀ Prev", command=lambda: self.go(-1)).pack(side="left")
        self.status = tk.Label(bottom, anchor="w")
        self.status.pack(side="left", padx=12, fill="x", expand=True)
        tk.Button(bottom, text="Save & Next ▶", font=("TkDefaultFont", 10, "bold"),
                  command=self.save_next).pack(side="right")
        tk.Button(bottom, text="Skip ▶", command=lambda: self.go(+1)).pack(side="right", padx=6)
        self.rev_var = tk.BooleanVar()
        tk.Checkbutton(bottom, text="Reviewed", variable=self.rev_var, command=self.toggle_reviewed).pack(side="right", padx=10)

        # --- top toolbar
        top = tk.Frame(root)
        top.pack(side="top", fill="x", padx=8, pady=(6, 2))
        mb = tk.Menubutton(top, text="Colors ▾", relief="raised")
        m = tk.Menu(mb, tearoff=0)
        self.preset_var = tk.StringVar(value=self.settings["preset"])
        for name in PRESETS:
            m.add_radiobutton(label=name, variable=self.preset_var, value=name, command=self.pick_preset)
        m.add_separator()
        m.add_command(label="Custom background…", command=lambda: self.pick_color("bg"))
        m.add_command(label="Custom text color…", command=lambda: self.pick_color("fg"))
        mb["menu"] = m
        mb.pack(side="left")
        mb = tk.Menubutton(top, text="Font ▾", relief="raised")
        m = tk.Menu(mb, tearoff=0)
        self.font_var = tk.StringVar(value=self.settings["font"])
        for name in FONT_CHOICES:
            m.add_radiobutton(label=name, variable=self.font_var, value=name, command=self.pick_font)
        mb["menu"] = m
        mb.pack(side="left", padx=4)
        tk.Button(top, text="A−", width=3, command=lambda: self.change_size(-1)).pack(side="left")
        tk.Button(top, text="A+", width=3, command=lambda: self.change_size(+1)).pack(side="left", padx=(2, 12))
        tk.Button(top, text="Find / Replace", command=self.find_replace).pack(side="left")
        mb = tk.Menubutton(top, text="Case ▾", relief="raised")
        mb["menu"] = self.build_case_menu(mb)
        mb.pack(side="left", padx=4)
        tk.Button(top, text="Re-OCR…", command=self.enter_split).pack(side="left", padx=4)
        mb = tk.Menubutton(top, text="Tools ▾", relief="raised")
        m = tk.Menu(mb, tearoff=0)
        m.add_command(label="Export master text + names index…", command=self.export)
        m.add_command(label="Fix split words (liber tad → libertad)…", command=self.split_words)
        m.add_command(label="Clean spacing (double spaces…)…", command=self.clean_spacing)
        m.add_command(label="Special characters…", command=self.special_chars)
        m.add_command(label="Open image in system viewer", command=self.open_image)
        m.add_command(label="Discard changes since opening this clipping", command=self.discard_changes)
        m.add_command(label="Revert this clipping to fresh OCR text", command=self.revert_raw)
        m.add_command(label="Build image-follow map (keeps your text)", command=self.build_map)
        m.add_separator()
        m.add_command(label="Edit my dictionary…", command=lambda: self.edit_file("custom_words.txt"))
        m.add_command(label="Edit automatic fix list…", command=lambda: self.edit_file("fixes.txt"))
        m.add_command(label="Edit names list (for the index)…", command=lambda: self.edit_file("names.txt"))
        mb["menu"] = m
        mb.pack(side="left")
        # navigation (right side)
        tk.Button(top, text="Go", command=self.goto).pack(side="right")
        self.goto_var = tk.StringVar()
        e = tk.Entry(top, textvariable=self.goto_var, width=14)
        e.pack(side="right", padx=2)
        e.bind("<Key>", self.goto_key)                  # Enter, keypad Enter, whatever the layout
        tk.Label(top, text="Go to #/name:").pack(side="right", padx=(10, 2))
        self.filter_var = tk.StringVar(value="All")
        cb = ttk.Combobox(top, textvariable=self.filter_var, values=FILTERS, width=11, state="readonly")
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda ev: self.refresh_visible())
        tk.Label(top, text="Show:").pack(side="right", padx=(10, 2))

        # --- main panes
        panes = tk.PanedWindow(root, orient="horizontal", sashrelief="raised")
        panes.pack(fill="both", expand=True, padx=8, pady=4)
        left = tk.Frame(panes)
        panes.add(left, minsize=360, stretch="always", width=640)
        right = tk.Frame(panes)
        panes.add(right, minsize=320, stretch="always")

        # image toolbar
        itb0 = tk.Frame(left)
        itb0.pack(side="top", fill="x")
        itb = tk.Frame(left)
        itb.pack(side="top", fill="x")
        tk.Button(itb0, text="−", width=2, command=lambda: self.zoom_by(1 / 1.25)).pack(side="left")
        tk.Button(itb0, text="+", width=2, command=lambda: self.zoom_by(1.25)).pack(side="left", padx=2)
        tk.Button(itb0, text="Fit width", command=self.fit_width).pack(side="left")
        tk.Label(itb, text=" Contrast").pack(side="left")
        self.contrast = tk.DoubleVar(value=1.0)
        ttk.Scale(itb, from_=0.6, to=3.0, variable=self.contrast, length=90, command=lambda v: self.adjust_soon()).pack(side="left")
        tk.Label(itb, text=" Light").pack(side="left")
        self.bright = tk.DoubleVar(value=1.0)
        ttk.Scale(itb, from_=0.5, to=1.8, variable=self.bright, length=90, command=lambda v: self.adjust_soon()).pack(side="left")
        self.invert = tk.BooleanVar(value=False)
        tk.Checkbutton(itb, text="Invert", variable=self.invert, command=self.adjust_now).pack(side="left", padx=4)
        tk.Button(itb, text="Reset", command=self.reset_adjust).pack(side="left")
        self.follow_var = tk.BooleanVar(value=True)
        tk.Checkbutton(itb0, text="Image follows text", variable=self.follow_var, command=self.toggle_follow).pack(side="right")

        # split editor bar (hidden until Re-OCR…)
        self.split_bar = tk.Frame(left, bd=1, relief="groove")
        r1 = tk.Frame(self.split_bar)
        r1.pack(fill="x", pady=1)
        tk.Label(r1, text="Drag red lines (right-click removes):").pack(side="left")
        tk.Button(r1, text="+ Cut", command=self.add_cut).pack(side="left", padx=4)
        self.hdr_var = tk.BooleanVar(value=True)
        tk.Checkbutton(r1, text="Header (blue)", variable=self.hdr_var, command=self.toggle_header).pack(side="left")
        tk.Button(r1, text="Auto", command=self.auto_detect).pack(side="left", padx=4)
        self.mode_var = tk.StringVar(value="columns")
        r2 = tk.Frame(self.split_bar)
        r2.pack(fill="x", pady=1)
        tk.Radiobutton(r2, text="Columns", variable=self.mode_var, value="columns", command=self.draw_split).pack(side="left")
        tk.Radiobutton(r2, text="Whole image", variable=self.mode_var, value="whole", command=self.draw_split).pack(side="left")
        tk.Button(r2, text="Run OCR", font=("TkDefaultFont", 10, "bold"), command=self.run_ocr).pack(side="right")
        tk.Button(r2, text="Cancel", command=self.exit_split).pack(side="right", padx=6)
        r3 = tk.Frame(self.split_bar)
        r3.pack(fill="x", pady=1)
        self.lang_var = tk.StringVar(value=self.settings["lang"])
        self.psm_var = tk.StringVar(value=self.settings["psm"])
        self.up_var = tk.StringVar(value=self.settings["upscale"])
        tk.Label(r3, text="Language").pack(side="left")
        ttk.Combobox(r3, textvariable=self.lang_var, values=["spa", "spa+eng", "eng"], width=8).pack(side="left", padx=2)
        tk.Label(r3, text=" Layout").pack(side="left")
        ttk.Combobox(r3, textvariable=self.psm_var, values=["auto", "3", "4", "6"], width=5, state="readonly").pack(side="left", padx=2)
        tk.Label(r3, text=" Upscale").pack(side="left")
        ttk.Combobox(r3, textvariable=self.up_var, values=["auto", "1", "2", "3"], width=5, state="readonly").pack(side="left", padx=2)

        # canvas
        cf = tk.Frame(left)
        cf.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(cf, background="#222", highlightthickness=0)
        vb = tk.Scrollbar(cf, orient="vertical", command=self.canvas.yview)
        hb = tk.Scrollbar(cf, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vb.set, xscrollcommand=hb.set)
        vb.pack(side="right", fill="y")
        hb.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        cv = self.canvas
        cv.bind("<ButtonPress-1>", self.on_press)
        cv.bind("<B1-Motion>", self.on_motion)
        cv.bind("<ButtonRelease-1>", self.on_release)
        cv.bind("<Double-Button-1>", self.on_double)
        bind_right_click(cv, self.on_right)
        cv.bind("<Button-4>", lambda e: cv.yview_scroll(-3, "units"))
        cv.bind("<Button-5>", lambda e: cv.yview_scroll(3, "units"))
        cv.bind("<Control-Button-4>", lambda e: self.zoom_by(1.15))
        cv.bind("<Control-Button-5>", lambda e: self.zoom_by(1 / 1.15))
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        cv.bind("<Control-MouseWheel>", lambda e: self.zoom_by(1.15 if e.delta > 0 else 1 / 1.15))

        # text side
        self.legend = tk.Label(right, anchor="w", text="Loading dictionaries…", font=("TkDefaultFont", 8))
        self.legend.pack(side="bottom", fill="x")
        self.insert_bar = tk.Frame(right)
        self.insert_bar.pack(side="bottom", fill="x", pady=2)
        self.build_insert_bar()
        tf = tk.Frame(right)
        tf.pack(side="top", fill="both", expand=True)
        self.text = tk.Text(tf, wrap="word", undo=True, maxundo=-1, font=self.font, padx=10, pady=8,
                            spacing2=2, spacing3=8, borderwidth=1, relief="sunken")
        tb = tk.Scrollbar(tf, command=self.text.yview)
        self.text.configure(yscrollcommand=tb.set)
        tb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for tag in ("dbl", "flag", "acc", "unk", "find"):   # later tags win: the search match is on top
            self.text.tag_configure(tag)
        self.text.tag_raise("sel")
        t = self.text
        t.bind("<<Modified>>", self.on_modified)
        t.bind("<KeyRelease>", lambda e: self.update_follow())
        t.bind("<ButtonRelease-1>", lambda e: self.update_follow())
        bind_right_click(t, self.text_menu)
        for seq, fn in (("<Control-Return>", self.save_next), ("<Control-Shift-Return>", lambda: self.go(-1)),
                        ("<Alt-Right>", lambda: self.go(+1)), ("<Alt-Left>", lambda: self.go(-1)),
                        ("<F8>", lambda: self.jump_suspect(True)), ("<Shift-F8>", lambda: self.jump_suspect(False)),
                        ("<F3>", lambda: self.find_step(True, True)), ("<Shift-F3>", lambda: self.find_step(False, True)),
                        ("<Control-plus>", lambda: self.change_size(+1)),
                        ("<Control-equal>", lambda: self.change_size(+1)), ("<Control-minus>", lambda: self.change_size(-1)),
                        ("<Control-0>", lambda: self.set_size(13))):
            for sq in {seq, seq.replace("<Control-", f"<{MOD_KEY}-")}:
                t.bind(sq, lambda e, f=fn: (f(), "break")[1])
                root.bind(sq, lambda e, f=fn: (f(), "break")[1])
        for mod in {"Control", MOD_KEY}:
            t.bind(f"<{mod}-Key>", self.on_ctrl_key_text)   # copy / paste / select all / undo / save / find
            root.bind(f"<{mod}-Key>", self.on_ctrl_key_root)
        root.bind("<FocusIn>", self.on_focus)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def build_menubar(self):
        bar = tk.Menu(self.root)
        if c.IS_MAC:                                     # the Mac's application menu: About goes here
            app_menu = tk.Menu(bar, name="apple", tearoff=0)
            app_menu.add_command(label=f"About {c.APP_NAME}", command=self.show_about)
            bar.add_cascade(menu=app_menu)
            self.root.createcommand("tk::mac::Quit", self.close)      # Cmd+Q asks about unsaved edits too
        fm = tk.Menu(bar, tearoff=0)
        fm.add_command(label="Open folder…", accelerator=f"{MOD}+O", command=self.open_folder_dialog)
        self.recent_menu = tk.Menu(fm, tearoff=0)
        fm.add_cascade(label="Recent folders", menu=self.recent_menu)
        fm.add_command(label="Show folder in file manager", command=lambda: self.open_path(self.folder))
        fm.add_separator()
        fm.add_command(label="Run OCR on new images…", command=self.ocr_new_images)
        fm.add_separator()
        fm.add_command(label="Export master text + names index…", command=self.export)
        fm.add_separator()
        fm.add_command(label="Quit", accelerator=f"{MOD}+Q", command=self.close)
        bar.add_cascade(label="File", menu=fm)
        hm = tk.Menu(bar, tearoff=0)
        hm.add_command(label="User guide", command=self.show_guide)
        hm.add_command(label="Keyboard shortcuts", command=self.show_shortcuts)
        if SAMPLES_DIR.is_dir():
            hm.add_command(label="Open the sample clippings", command=self.open_samples)
        hm.add_command(label="What's new", command=self.show_changelog)
        hm.add_separator()
        hm.add_command(label="Open settings folder", command=lambda: self.open_path(c.ensure_config_files()))
        hm.add_command(label="Open error log", command=self.open_error_log)
        hm.add_separator()
        hm.add_command(label=f"About {c.APP_NAME}", command=self.show_about)
        bar.add_cascade(label="Help", menu=hm)
        self.root.config(menu=bar)
        self.build_recent_menu()

    def build_case_menu(self, parent):
        m = tk.Menu(parent, tearoff=0)
        m.add_command(label="ALL CAPS", command=lambda: self.change_case("upper"))
        m.add_command(label="Sentence case", command=lambda: self.change_case("sentence"))
        m.add_command(label="Title Caps (English small words)", command=lambda: self.change_case("title_en"))
        m.add_command(label="Title Caps (Spanish small words)", command=lambda: self.change_case("title_es"))
        return m

    def build_insert_bar(self):
        for w in self.insert_bar.winfo_children():
            w.destroy()
        self.upper = getattr(self, "upper", False)
        tk.Label(self.insert_bar, text="Insert:", font=("TkDefaultFont", 8)).pack(side="left")
        for ch in INSERT_CHARS + [v.upper() if self.upper else v for v in VOWELS]:
            tk.Button(self.insert_bar, text=ch, width=2, padx=0, pady=0,
                      command=lambda ch=ch: self.insert_char(ch)).pack(side="left", padx=1)
        tk.Button(self.insert_bar, text="⇧", width=2, padx=0, pady=0, command=self.toggle_upper).pack(side="left", padx=(6, 0))
        tk.Button(self.insert_bar, text="More…", padx=4, pady=0, command=self.special_chars).pack(side="left", padx=(6, 0))

    def toggle_upper(self):
        self.upper = not self.upper
        self.build_insert_bar()

    def insert_char(self, ch):
        t = self.text
        with self.one_undo_step():
            if t.tag_ranges("sel"):
                t.delete("sel.first", "sel.last")           # selecting a typed "o" and clicking º replaces it
            t.insert("insert", ch)
        t.focus_force()

    # ----------------------------------------------------------------- errors
    def on_tk_error(self, exc, val, tb):
        import traceback
        msg = "".join(traceback.format_exception(exc, val, tb))
        try:
            with (c.config_dir() / "errors.log").open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + msg + "\n")
        except OSError:
            pass
        sys.stderr.write(msg)
        try:
            self.note(f"Something went wrong ({str(val)[:80]}). Details: Help ▸ Open error log", 12000)
        except Exception:
            pass

    # ----------------------------------------------------------------- theme
    def apply_theme(self):
        bg, fg = self.settings["bg"], self.settings["fg"]
        t = self.text
        t.configure(bg=bg, fg=fg, insertbackground=fg, selectbackground=blend(bg, fg, 0.35), selectforeground=fg,
                    inactiveselectbackground=blend(bg, fg, 0.3))
        t.tag_configure("dbl", background=blend(bg, "#3d9bff", 0.5))
        t.tag_configure("flag", background=blend(bg, "#ffd400", 0.8))
        t.tag_configure("acc", background=blend(bg, "#ff9d00", 0.55), underline=True)
        t.tag_configure("unk", background=blend(bg, "#ff3b3b", 0.5), underline=True)
        t.tag_configure("find", background=blend(bg, "#2ecc71", 0.6))
        t.tag_raise("sel")
        self.font.configure(family=self.font_families.get(self.settings["font"]) or "TkDefaultFont",
                            size=int(self.settings["size"]))

    def pick_preset(self):
        name = self.preset_var.get()
        self.settings.update(preset=name, bg=PRESETS[name][0], fg=PRESETS[name][1])
        self.apply_theme()
        c.save_settings(self.settings)

    def pick_color(self, which):
        col = colorchooser.askcolor(color=self.settings[which], parent=self.root,
                                    title="Background color" if which == "bg" else "Text color")[1]
        if col:
            self.settings[which] = col
            self.settings["preset"] = "Custom"
            self.preset_var.set("Custom")
            self.apply_theme()
            c.save_settings(self.settings)

    def pick_font(self):
        self.settings["font"] = self.font_var.get()
        self.apply_theme()
        c.save_settings(self.settings)

    def set_size(self, n):
        self.settings["size"] = max(8, min(40, n))
        self.apply_theme()
        c.save_settings(self.settings)

    def change_size(self, d):
        self.set_size(int(self.settings["size"]) + d)

    # ----------------------------------------------------------------- notes
    def note(self, msg, ms=5000):
        self._note = msg
        self.show_status()
        if self.msg_job:
            self.root.after_cancel(self.msg_job)
        self.msg_job = self.root.after(ms, self.clear_note)

    def clear_note(self):
        self._note = ""
        self.show_status()

    def show_status(self):
        it = self.items[self.index]
        state = "reviewed" if it.name in self.reviewed else "not reviewed"
        done = sum(1 for p in self.items if p.name in self.reviewed)
        pos = f"{self.visible.index(self.index) + 1}/{len(self.visible)} shown · " if self.index in self.visible else ""
        if self.is_edited():
            state += " · edited, not saved yet" if self.is_held() else " · edited"
        s = f"{self.index + 1}/{len(self.items)} · {it.name} · {state} · {done} of {len(self.items)} reviewed"
        if pos and self.filter_var.get() != "All":
            s = pos + s
        n = getattr(self, "_note", "")
        self.status.config(text=s + (f"   —   {n}" if n else ""))

    # -------------------------------------------------------------- navigation
    def refresh_visible(self):
        f = self.filter_var.get()
        self.flagged = c.flagged_names(self.folder)
        keep = {"All": lambda p: True, "Unreviewed": lambda p: p.name not in self.reviewed,
                "Reviewed": lambda p: p.name in self.reviewed, "Flagged": lambda p: p.name in self.flagged}[f]
        self.visible = [i for i, p in enumerate(self.items) if keep(p) or i == self.index]
        if hasattr(self, "status"):
            self.show_status()

    def clean_path(self, i=None):
        i = self.index if i is None else i
        return self.clean_dir / f"{self.items[i].stem}.txt"

    def load(self, i):
        self.index = i
        it = self.items[i]
        self.loading = True
        self.exit_split(quiet=True)
        self.pil_base = Image.open(it).convert("RGB")
        self.adjust_now(render=False)
        self.fit_width()
        self.saved_content = self.clean_path().read_text(encoding="utf-8").rstrip("\n") + "\n"
        self.opened_content = self.saved_content
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.saved_content.rstrip("\n"))
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.text.mark_set("insert", "1.0")
        self.text.see("1.0")
        self.loading = False
        self.boxes = c.load_boxes(self.folder, it.stem)
        self.line_boxes = {}
        for w in self.boxes or []:
            b = self.line_boxes.setdefault(w[4], [w[0], w[1], w[0] + w[2], w[1] + w[3]])
            b[0], b[1] = min(b[0], w[0]), min(b[1], w[1])
            b[2], b[3] = max(b[2], w[0] + w[2]), max(b[3], w[1] + w[3])
        self.align, self.align_dirty = None, True
        self.rev_var.set(it.name in self.reviewed)
        self.analyze()
        self.refresh_visible()
        self.root.title(f"{c.APP_NAME} — {self.folder.name} — {it.name}")
        self.canvas.delete("follow")
        if not self.boxes:
            self.note("No image-follow map for this clipping yet (Tools ▸ Build image-follow map).", 6000)
        self.text.focus_set()
        self.update_follow()

    def reload_text_from_disk(self):
        """Show the file's text again (after a change made on disk), keeping the cursor where it was."""
        self.loading = True
        pos = self.text.index("insert")
        self.saved_content = self.clean_path().read_text(encoding="utf-8")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.saved_content.rstrip("\n"))
        self.text.mark_set("insert", pos)
        self.text.edit_modified(False)
        self.loading = False
        self.align_dirty = True
        self.analyze()

    def current_text(self):
        return self.text.get("1.0", "end-1c").rstrip() + "\n"

    def is_edited(self):
        """True when the text differs from how it was when this clipping was opened."""
        return bool(self.opened_content) and self.current_text() != self.opened_content

    def is_held(self):
        """Edits to a reviewed clipping wait for Keep / Discard instead of being saved automatically."""
        return self.items[self.index].name in self.reviewed and self.is_edited()

    def _write(self, content):
        if content != self.saved_content:
            self.clean_path().write_text(content, encoding="utf-8")
            self.saved_content = content
            return True
        return False

    def save_text(self, keep=False, background=False):
        """Save the text. Returns True if written, False if nothing was written, CANCEL if the user cancelled."""
        content = self.current_text()
        if content == self.saved_content and not self.is_held():
            return False
        if self.is_held() and not keep:
            if background:
                return False                             # autosave never overwrites a reviewed clipping
            choice = self.ask_keep_discard()
            if choice is None:
                return CANCEL
            if choice == "discard":
                self.discard_changes(quiet=True)
                return False
        written = self._write(content)
        self.opened_content = content                    # what was kept is the new starting point
        self.show_status()
        return written

    def settle(self):
        """Resolve pending edits before an action. False means the user cancelled."""
        return self.save_text() is not CANCEL

    def ask_keep_discard(self):
        """Keep / Discard / Cancel for edits to a reviewed clipping. Returns "keep", "discard" or None."""
        name = self.items[self.index].name
        win = tk.Toplevel(self.root)
        win.title("Reviewed clipping changed")
        win.transient(self.root)
        win.resizable(False, False)
        result = {"v": None}
        tk.Label(win, justify="left", padx=16, pady=12,
                 text=f"{name} is marked reviewed, and its text has changed since you opened it.\n\n"
                      "Keep the changes, or discard them and go back to the reviewed text?").pack()
        b = tk.Frame(win, pady=10)
        b.pack()

        def pick(v):
            result["v"] = v
            win.destroy()
        tk.Button(b, text="Keep changes", default="active", command=lambda: pick("keep")).pack(side="left", padx=6)
        tk.Button(b, text="Discard changes", command=lambda: pick("discard")).pack(side="left", padx=6)
        tk.Button(b, text="Cancel", command=lambda: pick(None)).pack(side="left", padx=6)
        win.bind("<Return>", lambda e: pick("keep"))
        win.bind("<Escape>", lambda e: pick(None))
        win.protocol("WM_DELETE_WINDOW", lambda: pick(None))
        win.update_idletasks()
        win.grab_set()
        win.focus_force()
        self.root.wait_window(win)
        return result["v"]

    def discard_changes(self, quiet=False):
        """Go back to the text as it was when this clipping was opened (Ctrl+Z brings the changes back)."""
        if not self.is_edited():
            if not quiet:
                self.note("No changes to discard.", 2500)
            return
        t = self.text
        with self.one_undo_step():
            t.delete("1.0", "end")
            t.insert("1.0", self.opened_content.rstrip("\n"))
        t.mark_set("insert", "1.0")
        self._write(self.opened_content)
        self.align_dirty = True
        self.analyze()
        self.show_status()
        if not quiet:
            self.note(f"Changes discarded ({MOD}+Z brings them back).", 5000)

    def manual_save(self):
        self.note("Saved." if self.save_text(keep=True) else "Nothing new to save.", 2500)

    def set_reviewed(self, name, value):
        (self.reviewed.add if value else self.reviewed.discard)(name)
        c.write_reviewed(self.folder, self.reviewed)

    def toggle_reviewed(self):
        if self.rev_var.get():
            self.save_text(keep=True)                    # marking it reviewed accepts the current text
        self.set_reviewed(self.items[self.index].name, self.rev_var.get())
        self.refresh_visible()

    def go(self, delta, mark=False):
        if (self.save_text(keep=True) if mark else self.save_text()) is CANCEL:
            return
        if mark:
            self.set_reviewed(self.items[self.index].name, True)
        cur = self.index
        cand = [i for i in self.visible if (i > cur if delta > 0 else i < cur)]
        if not cand:
            self.refresh_visible()
            self.show_status()
            self.note("That was the last one." if delta > 0 else "This is the first one.")
            return
        self.load(cand[0] if delta > 0 else cand[-1])

    def save_next(self):
        self.go(+1, mark=True)

    def goto_key(self, e):
        enter = e.keysym in ENTER_KEYSYMS or (sys.platform.startswith("linux") and e.keycode in ENTER_KEYCODES)
        if enter:
            self.goto()
            return "break"
        return None

    def goto(self):
        q = self.goto_var.get().strip()
        if not q:
            return
        if q.isdigit() and 1 <= int(q) <= len(self.items):
            target = int(q) - 1
        elif q.isdigit():
            self.note(f"There are only {len(self.items)} clippings.")
            return
        else:
            n = len(self.items)
            target = next(((self.index + k) % n for k in range(1, n + 1) if q.lower() in self.items[(self.index + k) % n].name.lower()), None)
        if target is None:
            self.note(f"Nothing matches “{q}”.")
            return
        if not self.settle():
            return
        if target not in self.visible:
            self.filter_var.set("All")
        self.load(target)

    def autosave(self):
        if self.save_text(background=True):
            self.note("autosaved " + time.strftime("%H:%M"), 3000)
        self.root.after(60000, self.autosave)

    def close(self):
        if not self.settle():
            return
        self.settings["geometry"] = self.root.geometry()
        c.save_settings(self.settings)
        self.root.destroy()

    def on_focus(self, e):
        if e.widget is self.root and self._custom_mtime() != self.custom_mtime:
            self.custom_mtime = self._custom_mtime()
            self.dic.reload_custom()
            self.analyze()

    # ------------------------------------------------------------- shortcuts
    def key_letter(self, e):
        ks = e.keysym or ""
        if len(ks) == 1 and ks.isascii() and ks.isalpha():
            return ks.lower()
        if sys.platform.startswith("linux"):
            return LETTER_KEYCODES.get(e.keycode)       # non-Latin layouts
        return None

    def on_ctrl_key_text(self, e):
        if e.state & ALT_MASK:                          # Alt / Option held
            return None
        k = self.key_letter(e)
        if k is None:
            return None
        shift = bool(e.state & 0x1)
        if k == "c":
            self.do_copy()
        elif k == "x":
            self.do_copy(cut=True)
        elif k == "v":
            self.do_paste()
        elif k == "a":
            self.text.tag_add("sel", "1.0", "end-1c")
        elif k == "z":
            self.do_undo(redo=shift)
        elif k == "y":
            self.do_undo(redo=True)
        elif k == "s":
            self.manual_save()
        elif k in ("f", "h"):
            self.find_replace()
        elif k == "o":
            self.open_folder_dialog()
        elif k == "q":
            self.close()
        else:
            return None
        return "break"

    def on_ctrl_key_root(self, e):
        try:
            cls = e.widget.winfo_class()
        except (tk.TclError, AttributeError):
            return None
        if cls in ("Text", "Entry", "TEntry", "TCombobox") or e.state & ALT_MASK:
            return None
        k = self.key_letter(e)
        if k == "s":
            self.manual_save()
        elif k in ("f", "h"):
            self.find_replace()
        elif k == "o":
            self.open_folder_dialog()
        elif k == "q":
            self.close()
        else:
            return None
        return "break"

    def do_copy(self, cut=False):
        t = self.text
        try:
            s = t.get("sel.first", "sel.last")
        except tk.TclError:
            return
        t.clipboard_clear()
        t.clipboard_append(s)
        if cut:
            with self.one_undo_step():
                t.delete("sel.first", "sel.last")

    @contextlib.contextmanager
    def one_undo_step(self):
        """Make a delete + insert undo together with one Ctrl+Z."""
        t = self.text
        auto = t.cget("autoseparators")
        t.edit_separator()
        t.configure(autoseparators=False)
        try:
            yield
        finally:
            t.configure(autoseparators=auto)
            t.edit_separator()

    def do_paste(self):
        t = self.text
        try:
            data = t.clipboard_get()
        except tk.TclError:
            return
        with self.one_undo_step():
            if t.tag_ranges("sel"):
                t.delete("sel.first", "sel.last")           # paste replaces the selection
            t.insert("insert", data)
            t.see("insert")

    def do_undo(self, redo=False):
        try:
            (self.text.edit_redo if redo else self.text.edit_undo)()
        except tk.TclError:
            self.note("Nothing to redo." if redo else "Nothing to undo.", 2500)

    # ----------------------------------------------------- spell-check / flags
    def on_modified(self, e=None):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            if not self.loading:
                self.align_dirty = True
                self.schedule_analyze()

    def schedule_analyze(self):
        if self.after_analyze:
            self.root.after_cancel(self.after_analyze)
        self.after_analyze = self.root.after(450, self.analyze)

    def analyze(self):
        self.after_analyze = None
        t = self.text
        content = t.get("1.0", "end-1c")
        for tag in ("dbl", "flag", "acc", "unk"):
            t.tag_remove(tag, "1.0", "end")
        idx = make_idx(content)

        flag = []
        for pattern, _ in c.SYMBOL_FLAGS:
            for m in re.finditer(pattern, content):
                flag += [idx(m.start()), idx(m.end())]
        dbl = []
        for m in re.finditer(r" {2,}|\t", content):
            dbl += [idx(m.start()), idx(m.end())]
        acc, unk = [], []
        if self.dic.loaded:
            self.dic.prepare({m.group() for m in c.WORD_RE.finditer(content) if not c.should_skip_word(m.group())})
            for m in c.WORD_RE.finditer(content):
                w = m.group()
                if c.should_skip_word(w):
                    continue
                s = self.dic.status(w)
                if s == 1:
                    acc += [idx(m.start()), idx(m.end())]
                elif s == 2:
                    unk += [idx(m.start()), idx(m.end())]
        if dbl:
            t.tag_add("dbl", *dbl)
        if flag:
            t.tag_add("flag", *flag)
        if acc:
            t.tag_add("acc", *acc)
        if unk:
            t.tag_add("unk", *unk)
        self.suspects = (len(flag) // 2, len(acc) // 2, len(unk) // 2, len(dbl) // 2)
        self.refresh_find_hl()
        if hasattr(self, "status"):
            self.show_status()

    def jump_suspect(self, forward=True):
        t = self.text
        tags = ("dbl", "flag", "acc", "unk")
        found = None
        if forward:
            cur = t.index("insert +1c")
            cands = [r for r in (t.tag_nextrange(tg, cur) for tg in tags) if r]
            if not cands:
                cands = [r for r in (t.tag_nextrange(tg, "1.0") for tg in tags) if r]
            if cands:
                found = min(cands, key=lambda r: tuple(int(x) for x in str(r[0]).split(".")))
        else:
            cur = t.index("insert")
            cands = [r for r in (t.tag_prevrange(tg, cur) for tg in tags) if r]
            if not cands:
                cands = [r for r in (t.tag_prevrange(tg, "end") for tg in tags) if r]
            if cands:
                found = max(cands, key=lambda r: tuple(int(x) for x in str(r[0]).split(".")))
        if not found:
            self.note("Nothing suspicious left in this clipping.", 3000)
            return
        a, b = found
        t.mark_set("insert", a)
        t.see(a)
        t.tag_remove("sel", "1.0", "end")
        t.tag_add("sel", a, b)
        t.focus_set()
        self.update_follow()

    def word_at(self, event):
        t = self.text
        index = t.index(f"@{event.x},{event.y}")
        off = len(t.get("1.0", index))
        for m in c.WORD_RE.finditer(t.get("1.0", "end-1c")):
            if m.start() <= off <= m.end():
                return m
        return None

    def text_menu(self, event):
        t = self.text
        m = tk.Menu(self.root, tearoff=0)
        hit = self.word_at(event)
        if hit and self.dic.loaded and not c.should_skip_word(hit.group()):
            w = hit.group()
            st = self.dic.status(w)
            if st:
                sug = self.dic.suggest(w)
                for s in sug:
                    m.add_command(label=s, font=("TkDefaultFont", 10, "bold"),
                                  command=lambda s=s, h=hit: self.replace_range(h.start(), h.end(), s))
                if not sug:
                    m.add_command(label="(no suggestions)", state="disabled")
                m.add_separator()
            m.add_command(label=f"Add “{w}” to my dictionary", command=lambda: self.add_word(w))
            m.add_command(label=f"Ignore “{w}” this session", command=lambda: self.ignore_word(w))
            m.add_separator()
        if t.tag_ranges("sel"):
            m.add_cascade(label="Change case", menu=self.build_case_menu(m))
            m.add_separator()
        m.add_command(label="Cut", command=lambda: self.do_copy(cut=True))
        m.add_command(label="Copy", command=self.do_copy)
        m.add_command(label="Paste", command=self.do_paste)
        m.tk_popup(event.x_root, event.y_root)

    def replace_range(self, a, b, new):
        t = self.text
        with self.one_undo_step():
            t.delete(f"1.0+{a}c", f"1.0+{b}c")
            t.insert(f"1.0+{a}c", new)

    def add_word(self, w):
        self.dic.add_custom(w)
        self.custom_mtime = self._custom_mtime()
        self.analyze()
        self.note(f"“{w}” added to your dictionary.")

    def ignore_word(self, w):
        self.dic.ignored.add(w.lower())
        self.dic.cache.clear()
        self.analyze()

    # ------------------------------------------------------------ change case
    def change_case(self, mode):
        t = self.text
        try:
            a, b = t.index("sel.first"), t.index("sel.last")
        except tk.TclError:
            return                                       # nothing selected: do nothing
        s = t.get(a, b)
        if mode == "upper":
            new = tt.upper_case(s)
        else:
            proper = tt.load_proper()
            if mode == "sentence":
                new = tt.sentence_case(s, proper)
            else:
                new = tt.title_case(s, "en" if mode == "title_en" else "es", proper)
        if new == s:
            self.note("Already in that case.", 2500)
            return
        with self.one_undo_step():
            t.delete(a, b)
            t.insert(a, new)
        end = f"{a}+{len(new)}c"
        t.tag_add("sel", a, end)
        t.mark_set("insert", end)

    # --------------------------------------------------------- find / replace
    def find_pattern(self):
        f = self.fr["find"].get()
        if not f:
            return None
        p = re.escape(f)
        if self.fr["word"].get():
            p = (r"(?<![^\W\d_])" if f[0].isalpha() else "") + p + (r"(?![^\W\d_])" if f[-1].isalpha() else "")
        return re.compile(p, 0 if self.fr["case"].get() else re.IGNORECASE)

    def prefill_find(self):
        try:
            sel = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            return
        if sel and "\n" not in sel and len(sel) <= 80:
            self.fr["find"].set(sel)

    def refresh_find_hl(self):
        w = self.find_win
        if w is None or not w.winfo_exists():
            return
        t = self.text
        t.tag_remove("find", "1.0", "end")
        pat = self.find_pattern()
        if not pat:
            return
        content = t.get("1.0", "end-1c")
        idx = make_idx(content)
        spans = []
        for n, m in enumerate(pat.finditer(content)):
            if n >= 3000 or m.end() == m.start():
                break
            spans += [idx(m.start()), idx(m.end())]
        if spans:
            t.tag_add("find", *spans)

    def find_step(self, forward=True, focus=False):
        pat = self.find_pattern()
        if not pat:
            self.find_replace()
            return
        t = self.text
        content = t.get("1.0", "end-1c")
        try:
            sel_a, sel_b = len(t.get("1.0", "sel.first")), len(t.get("1.0", "sel.last"))
        except tk.TclError:
            sel_a = sel_b = len(t.get("1.0", "insert"))
        ms = [m for m in pat.finditer(content) if m.end() > m.start()]
        if not ms:
            self.note("No matches in this clipping.", 3000)
            return
        wrapped = False
        if forward:
            m = next((m for m in ms if m.start() >= sel_b), None)
            if m is None:
                m, wrapped = ms[0], True
        else:
            m = next((m for m in reversed(ms) if m.end() <= sel_a), None)
            if m is None:
                m, wrapped = ms[-1], True
        a, b = f"1.0+{m.start()}c", f"1.0+{m.end()}c"
        t.tag_remove("sel", "1.0", "end")
        t.tag_add("sel", a, b)
        t.mark_set("insert", a)
        t.see(a)
        if focus:
            t.focus_set()
        self.update_follow()
        k = ms.index(m) + 1
        self.note(f"Match {k} of {len(ms)}" + (" (went around)" if wrapped else ""), 3000)

    def replace_one(self):
        pat = self.find_pattern()
        if not pat:
            return
        t = self.text
        try:
            a, b = t.index("sel.first"), t.index("sel.last")
            cur = t.get(a, b)
        except tk.TclError:
            cur = None
        if cur is not None and pat.fullmatch(cur):
            new = self.fr["repl"].get()
            with self.one_undo_step():
                t.delete(a, b)
                t.insert(a, new)
            t.tag_remove("sel", "1.0", "end")
            t.mark_set("insert", f"{a}+{len(new)}c")
        self.find_step(True)

    def find_replace(self):
        w = self.find_win
        if w is not None and w.winfo_exists():
            self.prefill_find()
            w.deiconify()
            w.lift()
            self.find_entry.focus_set()
            self.find_entry.select_range(0, "end")
            self.refresh_find_hl()
            return
        win = self.find_win = tk.Toplevel(self.root)
        win.title("Find / Replace")
        win.transient(self.root)
        self.prefill_find()
        v = self.fr
        remember = tk.BooleanVar(value=False)
        g = tk.Frame(win, padx=10, pady=8)
        g.pack()
        tk.Label(g, text="Find").grid(row=0, column=0, sticky="e")
        fe = self.find_entry = tk.Entry(g, textvariable=v["find"], width=34)
        fe.grid(row=0, column=1, columnspan=2, pady=2)
        tk.Label(g, text="Replace with").grid(row=1, column=0, sticky="e")
        tk.Entry(g, textvariable=v["repl"], width=34).grid(row=1, column=1, columnspan=2, pady=2)
        tk.Checkbutton(g, text="Whole word", variable=v["word"], command=self.refresh_find_hl).grid(row=2, column=1, sticky="w")
        tk.Checkbutton(g, text="Match case", variable=v["case"], command=self.refresh_find_hl).grid(row=2, column=2, sticky="w")
        tk.Radiobutton(g, text="This clipping", variable=v["scope"], value="this").grid(row=3, column=1, sticky="w")
        tk.Radiobutton(g, text="All clippings in this folder", variable=v["scope"], value="all").grid(row=3, column=2, sticky="w")
        tk.Checkbutton(g, text="Also fix it automatically in future OCR runs", variable=remember).grid(row=4, column=1, columnspan=2, sticky="w")
        info = tk.Label(g, text="Find next / previous work on this clipping (F3 / Shift+F3).", fg="#555")
        info.grid(row=5, column=0, columnspan=3, pady=4)

        def targets():
            if not self.settle():
                return []
            return [self.clean_path()] if v["scope"].get() == "this" else [self.clean_path(i) for i in range(len(self.items))]

        def preview():
            pat = self.find_pattern()
            if not pat:
                return
            total = files = 0
            for p in targets():
                n = len(pat.findall(p.read_text(encoding="utf-8")))
                total += n
                files += 1 if n else 0
            info.config(text=f"{total} match(es) in {files} clipping(s)")

        def do():
            pat = self.find_pattern()
            if not pat:
                return
            repl = v["repl"].get()
            paths = targets()
            hits = [(p, pat.subn(lambda m: repl, p.read_text(encoding="utf-8"))) for p in paths]
            hits = [(p, t, n) for p, (t, n) in hits if n]
            total = sum(n for _, _, n in hits)
            if not total:
                info.config(text="Nothing found.")
                return
            if v["scope"].get() == "all" and not messagebox.askyesno(
                    "Replace in all clippings", f"Replace {total} match(es) in {len(hits)} clipping(s)?\n"
                    "Copies of the old files go to clean/.undo/.", parent=win):
                return
            if v["scope"].get() == "all":
                undo = self.clean_dir / ".undo" / time.strftime("%Y%m%d-%H%M%S")
                undo.mkdir(parents=True, exist_ok=True)
                for p, _, _ in hits:
                    shutil.copy2(p, undo / p.name)
            for p, text, _ in hits:
                p.write_text(text, encoding="utf-8")
            if remember.get():
                c.add_fix(v["find"].get(), repl)
            self.reload_text_from_disk()
            info.config(text=f"Replaced {total} in {len(hits)} clipping(s).")
            self.note(f"Replaced {total} match(es) in {len(hits)} clipping(s).")

        def close(ev=None):
            self.find_win = None
            self.text.tag_remove("find", "1.0", "end")
            win.destroy()

        b = tk.Frame(g)
        b.grid(row=6, column=0, columnspan=3, pady=(6, 0))
        tk.Button(b, text="Find next", command=lambda: self.find_step(True)).pack(side="left", padx=3)
        tk.Button(b, text="Find previous", command=lambda: self.find_step(False)).pack(side="left", padx=3)
        tk.Button(b, text="Replace", command=self.replace_one).pack(side="left", padx=3)
        tk.Button(b, text="Replace all", command=do).pack(side="left", padx=3)
        tk.Button(b, text="Count", command=preview).pack(side="left", padx=3)
        tk.Button(b, text="Close", command=close).pack(side="left", padx=3)
        for seq, fn in (("<Return>", lambda: self.find_step(True)), ("<KP_Enter>", lambda: self.find_step(True)),
                        ("<F3>", lambda: self.find_step(True)), ("<Shift-F3>", lambda: self.find_step(False))):
            win.bind(seq, lambda e, f=fn: (f(), "break")[1])
        win.bind("<Escape>", close)
        win.protocol("WM_DELETE_WINDOW", close)
        fe.focus_set()
        fe.select_range(0, "end")
        self.refresh_find_hl()

    # --------------------------------------------------------- clean spacing
    def clean_spacing(self):
        w = self.spacing_win
        if w is not None and w.winfo_exists():
            w.lift()
            return
        if not self.settle():
            return
        win = self.spacing_win = tk.Toplevel(self.root)
        win.title("Clean spacing")
        win.transient(self.root)
        opts = {"multi": tk.BooleanVar(value=True), "edges": tk.BooleanVar(value=True),
                "tabs": tk.BooleanVar(value=True), "punct": tk.BooleanVar(value=True)}
        scope = tk.StringVar(value="this")
        g = tk.Frame(win, padx=12, pady=10)
        g.pack()
        tk.Label(g, anchor="w", justify="left", text="Fix these (the blue highlights in the text show where):").grid(row=0, column=0, columnspan=2, sticky="w")
        labels = [("multi", "Two or more spaces in a row  →  one space"),
                  ("edges", "Spaces at the start or end of a line"),
                  ("tabs", "Tabs  →  one space"),
                  ("punct", "Space before  , ; : . ) »")]
        for r, (k, label) in enumerate(labels, start=1):
            tk.Checkbutton(g, text=label, variable=opts[k], command=lambda: count()).grid(row=r, column=0, columnspan=2, sticky="w")
        tk.Radiobutton(g, text="This clipping", variable=scope, value="this", command=lambda: count()).grid(row=5, column=0, sticky="w", pady=(8, 0))
        tk.Radiobutton(g, text="All clippings in this folder", variable=scope, value="all", command=lambda: count()).grid(row=5, column=1, sticky="w", pady=(8, 0))
        info = tk.Label(g, text="", anchor="w", justify="left", fg="#333")
        info.grid(row=6, column=0, columnspan=2, sticky="w", pady=6)

        def kw():
            return {k: var.get() for k, var in opts.items()}

        def sources():
            if scope.get() == "this":
                return [(None, self.text.get("1.0", "end-1c"))]
            if not self.settle():
                return []
            return [(self.clean_path(i), self.clean_path(i).read_text(encoding="utf-8")) for i in range(len(self.items))]

        def count():
            total, files, per = 0, 0, {}
            for _, txt in sources():
                _, cnt = tt.clean_spacing(txt, **kw())
                n = sum(cnt.values())
                total += n
                files += 1 if n else 0
                for k, x in cnt.items():
                    per[k] = per.get(k, 0) + x
            parts = [f"{x} {tt.SPACING_LABELS[k]}" for k, x in per.items() if x]
            info.config(text=f"{total} fix(es) in {files} clipping(s)" + (": " + ", ".join(parts) if parts else ""))

        def apply():
            k = kw()
            if scope.get() == "this":
                t = self.text
                txt = t.get("1.0", "end-1c")
                new, _ = tt.clean_spacing(txt, **k)
                if new == txt:
                    info.config(text="Nothing to fix.")
                    return
                off = len(t.get("1.0", "insert"))
                pref, _ = tt.clean_spacing(txt[:off], **k)
                with self.one_undo_step():
                    t.delete("1.0", "end")
                    t.insert("1.0", new)
                t.mark_set("insert", f"1.0+{len(pref)}c")
                t.see("insert")
                self.note(f"Spacing cleaned ({MOD}+Z undoes it).")
            else:
                changes = []
                for p, txt in sources():
                    new, _ = tt.clean_spacing(txt, **k)
                    if new != txt:
                        changes.append((p, new))
                if not changes:
                    info.config(text="Nothing to fix.")
                    return
                if not messagebox.askyesno("Clean spacing", f"Clean spacing in {len(changes)} clipping(s)?\n"
                                           "Copies of the old files go to clean/.undo/.", parent=win):
                    return
                undo = self.clean_dir / ".undo" / time.strftime("%Y%m%d-%H%M%S")
                undo.mkdir(parents=True, exist_ok=True)
                for p, new in changes:
                    shutil.copy2(p, undo / p.name)
                    p.write_text(new, encoding="utf-8")
                self.reload_text_from_disk()
                self.note(f"Spacing cleaned in {len(changes)} clipping(s).")
            count()

        def close(ev=None):
            self.spacing_win = None
            win.destroy()

        b = tk.Frame(g)
        b.grid(row=7, column=0, columnspan=2, pady=(4, 0))
        tk.Button(b, text="Clean", font=("TkDefaultFont", 10, "bold"), command=apply).pack(side="left", padx=4)
        tk.Button(b, text="Close", command=close).pack(side="left", padx=4)
        win.bind("<Escape>", close)
        win.protocol("WM_DELETE_WINDOW", close)
        count()

    # ------------------------------------------------------ special characters
    def special_chars(self):
        w = self.chars_win
        if w is not None and w.winfo_exists():
            w.lift()
            return
        win = self.chars_win = tk.Toplevel(self.root)
        win.title("Special characters")
        win.transient(self.root)
        win.geometry(f"+{self.root.winfo_rootx() + 80}+{self.root.winfo_rooty() + 120}")
        big = tkfont.Font(family=self.font_families.get("Serif") or "TkDefaultFont", size=15)
        tk.Label(win, anchor="w", justify="left", font=("TkDefaultFont", 9),
                 text="Click to insert at the cursor (a selected character is replaced).").pack(fill="x", padx=10, pady=(8, 2))
        name = tk.Label(win, anchor="w", font=("TkDefaultFont", 9), fg="#444", text=" ")

        def hover(ch):
            try:
                nm = unicodedata.name(ch)
            except ValueError:
                nm = ""
            name.config(text=f"{ch}   U+{ord(ch):04X}   {nm.lower()}")

        for title, chars in SPECIAL_SETS:
            fr = tk.LabelFrame(win, text=title, padx=6, pady=4)
            fr.pack(fill="x", padx=10, pady=4)
            for i, ch in enumerate(chars.split()):
                btn = tk.Button(fr, text=ch, width=3, font=big, command=lambda ch=ch: self.insert_char(ch))
                btn.grid(row=i // 8, column=i % 8, padx=1, pady=1)
                btn.bind("<Enter>", lambda e, ch=ch: hover(ch))
        name.pack(fill="x", padx=10, pady=2)
        tk.Button(win, text="Close", command=win.destroy).pack(pady=(2, 8))
        win.bind("<Escape>", lambda e: win.destroy())

    # ------------------------------------------------------------------ image
    def adjust_soon(self):
        if self.after_adjust:
            self.root.after_cancel(self.after_adjust)
        self.after_adjust = self.root.after(90, self.adjust_now)

    def adjust_now(self, render=True):
        self.after_adjust = None
        if self.pil_base is None:
            return
        im = self.pil_base
        if self.invert.get():
            im = ImageOps.invert(im)
        if abs(self.contrast.get() - 1) > 0.01:
            im = ImageEnhance.Contrast(im).enhance(self.contrast.get())
        if abs(self.bright.get() - 1) > 0.01:
            im = ImageEnhance.Brightness(im).enhance(self.bright.get())
        self.pil_adj = im
        if render:
            self.render()

    def reset_adjust(self):
        self.contrast.set(1.0)
        self.bright.set(1.0)
        self.invert.set(False)
        self.adjust_now()

    def render(self):
        if self.pil_adj is None:
            return
        w, h = max(1, int(self.pil_adj.width * self.zoom)), max(1, int(self.pil_adj.height * self.zoom))
        im = self.pil_adj.resize((w, h), Image.LANCZOS if self.zoom < 1 else Image.BICUBIC)
        self.photo = ImageTk.PhotoImage(im)
        cv = self.canvas
        cv.delete("img")
        cv.create_image(0, 0, anchor="nw", image=self.photo, tags="img")
        cv.tag_lower("img")
        cv.configure(scrollregion=(0, 0, w, h))
        self.draw_split()
        self.update_follow(scroll=False)

    def fit_width(self):
        if self.pil_adj is None:
            return
        self.root.update_idletasks()
        cw = max(self.canvas.winfo_width(), 240)
        self.zoom = min(cw / self.pil_adj.width, 3.0)
        self.render()
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def zoom_by(self, f):
        if self.pil_adj is None:
            return
        cv = self.canvas
        cx, cy = cv.canvasx(cv.winfo_width() / 2) / self.zoom, cv.canvasy(cv.winfo_height() / 2) / self.zoom
        max_zoom = min(5.0, (40e6 / (self.pil_adj.width * self.pil_adj.height)) ** 0.5)
        self.zoom = min(max(self.zoom * f, 0.08), max_zoom)
        self.render()
        W, H = self.pil_adj.width * self.zoom, self.pil_adj.height * self.zoom
        cv.xview_moveto(max(0, (cx * self.zoom - cv.winfo_width() / 2) / W))
        cv.yview_moveto(max(0, (cy * self.zoom - cv.winfo_height() / 2) / H))

    def open_image(self):
        """Open the original image file in the system's default image viewer."""
        p = self.items[self.index]
        self.open_path(p)
        self.note(f"Opened {p.name} in your image viewer.", 4000)

    def on_double(self, e):
        if self.split_mode:
            return
        self.open_image()

    # ----------------------------------------------------------- image follows
    def toggle_follow(self):
        if self.follow_var.get() and not self.boxes:
            self.note("No image-follow map yet: Tools ▸ Build image-follow map.", 6000)
        self.update_follow()

    def get_alignment(self):
        if self.align is None or (self.align_dirty and self.after_align is None):
            self.align = c.align(self.boxes, self.text.get("1.0", "end-1c"))
            self.align_dirty = False
        return self.align

    def update_follow(self, scroll=True):
        cv = self.canvas
        cv.delete("follow")
        if self.split_mode or not self.follow_var.get() or not self.boxes or self.pil_adj is None:
            return
        if self.align_dirty and self.align is not None:
            if self.after_align is None:                 # refresh the word map once typing pauses
                self.after_align = self.root.after(700, self._realign)
        al = self.get_alignment()
        off = len(self.text.get("1.0", "insert"))
        j = c.token_at(al, off)
        if j >= len(al.cur_to_ocr) or not al.cur_to_ocr[j]:
            return
        ids = al.cur_to_ocr[j]
        z = self.zoom
        keys = []
        for i in ids:
            k = self.boxes[i][4]
            if k not in keys:
                keys.append(k)
        self.follow_imgs = []
        IW, IH = self.pil_adj.size
        for k in keys:                                   # yellow "multiply" bar: the print stays readable
            x0, y0, x1, y1 = self.line_boxes[k]
            a, b = max(0, int(x0 - 6)), max(0, int(y0 - 3))
            e, f = min(IW, int(x1 + 6)), min(IH, int(y1 + 3))
            if e <= a or f <= b:
                continue
            crop = self.pil_adj.crop((a, b, e, f))
            size = (max(1, int(crop.width * z)), max(1, int(crop.height * z)))
            crop = crop.resize(size, Image.BICUBIC)
            crop = ImageChops.multiply(crop, Image.new("RGB", size, (255, 226, 40)))
            ph = ImageTk.PhotoImage(crop)
            self.follow_imgs.append(ph)
            cv.create_image(a * z, b * z, anchor="nw", image=ph, tags="follow")
        bx = [self.boxes[i] for i in ids]
        for w in bx:
            cv.create_rectangle(w[0] * z - 2, w[1] * z - 2, (w[0] + w[2]) * z + 2, (w[1] + w[3]) * z + 2,
                                outline="#e00000", width=2, tags="follow")
        if scroll:
            x0, y0 = min(w[0] for w in bx) * z, min(w[1] for w in bx) * z
            x1, y1 = max(w[0] + w[2] for w in bx) * z, max(w[1] + w[3] for w in bx) * z
            self.ensure_visible(x0, y0, x1, y1)

    def _realign(self):
        self.after_align = None
        if self.boxes:
            self.align = c.align(self.boxes, self.text.get("1.0", "end-1c"))
            self.align_dirty = False
            self.update_follow(scroll=False)

    def ensure_visible(self, x0, y0, x1, y1):
        cv = self.canvas
        W, H = self.pil_adj.width * self.zoom, self.pil_adj.height * self.zoom
        vx0, vy0 = cv.canvasx(0), cv.canvasy(0)
        vw, vh = cv.winfo_width(), cv.winfo_height()
        if y0 < vy0 + 30 or y1 > vy0 + vh - 30:
            cv.yview_moveto(max(0, (y0 - vh * 0.3) / H))
        if x0 < vx0 + 10 or x1 > vx0 + vw - 10:
            cv.xview_moveto(max(0, (x0 - vw * 0.2) / W))

    def image_click(self, e):
        if not self.boxes or not self.follow_var.get():
            return
        z = self.zoom
        x, y = self.canvas.canvasx(e.x) / z, self.canvas.canvasy(e.y) / z
        best, bd = None, 1e18
        for i, w in enumerate(self.boxes):
            dx = max(w[0] - x, 0, x - (w[0] + w[2]))
            dy = max(w[1] - y, 0, y - (w[1] + w[3]))
            d = dx * dx + dy * dy
            if d < bd:
                best, bd = i, d
        if best is None or bd > 50 * 50:
            return
        al = self.get_alignment()
        j = al.ocr_to_cur[best]
        if j is None or j >= len(al.starts):
            return
        pos = f"1.0+{al.starts[j]}c"
        self.text.mark_set("insert", pos)
        self.text.see(pos)
        self.text.focus_set()
        self.update_follow(scroll=False)

    # ------------------------------------------------------------ mouse (image)
    def near_line(self, e, tol=9):
        if not self.split_mode or self.layout is None:
            return None
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        best = None
        if self.mode_var.get() == "columns":
            for i, x in enumerate(self.layout.cuts):
                d = abs(cx - x * self.zoom)
                if d <= tol and (best is None or d < best[0]):
                    best = (d, ("v", i))
            if self.hdr_var.get() and self.layout.header_y is not None:
                d = abs(cy - self.layout.header_y * self.zoom)
                if d <= tol and (best is None or d < best[0]):
                    best = (d, ("h", 0))
        return best[1] if best else None

    def on_press(self, e):
        self.canvas.focus_set()
        self.press = (e.x, e.y)
        self.moved = False
        self.drag = self.near_line(e)
        if not self.drag:
            self.canvas.scan_mark(e.x, e.y)

    def on_motion(self, e):
        if self.drag and self.layout:
            kind, i = self.drag
            if kind == "v":
                W = self.pil_base.width
                self.layout.cuts[i] = int(min(max(self.canvas.canvasx(e.x) / self.zoom, 5), W - 5))
            else:
                H = self.pil_base.height
                self.layout.header_y = int(min(max(self.canvas.canvasy(e.y) / self.zoom, 5), H - 5))
            self.draw_split()
            return
        if abs(e.x - self.press[0]) + abs(e.y - self.press[1]) > 4:
            self.moved = True
        if self.moved:
            self.canvas.scan_dragto(e.x, e.y, gain=1)

    def on_release(self, e):
        if self.drag and self.layout:
            self.layout.cuts.sort()
            self.drag = None
            self.draw_split()
        elif not self.moved and not self.split_mode:
            self.image_click(e)

    def on_right(self, e):
        d = self.near_line(e, tol=14)
        if d and d[0] == "v":
            del self.layout.cuts[d[1]]
            self.draw_split()
        elif d and d[0] == "h":
            self.hdr_var.set(False)
            self.toggle_header()

    # ------------------------------------------------------------ split editor
    def enter_split(self):
        if self.job_running:
            return
        if not self.settle():
            return
        it = self.items[self.index]
        self.layout = c.load_layout(self.folder, it.stem)
        if self.layout is None:
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            self.layout = c.detect_layout(it)
            self.root.config(cursor="")
        self.split_mode = True
        self.canvas.delete("follow")
        self.mode_var.set(self.layout.mode)
        self.hdr_var.set(self.layout.header_y is not None)
        self.split_bar.pack(side="top", fill="x", before=self.canvas.master)
        self.draw_split()
        self.note("Adjust the lines, then Run OCR. Your current text is kept as a .bak file.", 8000)

    def exit_split(self, quiet=False):
        if not self.split_mode:
            return
        self.split_mode = False
        self.split_bar.pack_forget()
        self.canvas.delete("split")
        if not quiet:
            self.update_follow()

    def add_cut(self):
        if self.layout is None:
            return
        self.mode_var.set("columns")
        cv = self.canvas
        x = int((cv.canvasx(0) + cv.winfo_width() / 2) / self.zoom)
        self.layout.cuts = sorted(self.layout.cuts + [min(max(x, 10), self.pil_base.width - 10)])
        self.draw_split()

    def toggle_header(self):
        if self.layout is None:
            return
        if self.hdr_var.get():
            if self.layout.header_y is None:
                self.layout.header_y = int(self.pil_base.height * 0.1)
        else:
            self.layout.header_y = None
        self.draw_split()

    def auto_detect(self):
        self.root.config(cursor="watch")
        self.root.update_idletasks()
        self.layout = c.detect_layout(self.items[self.index])
        self.root.config(cursor="")
        self.mode_var.set(self.layout.mode)
        self.hdr_var.set(self.layout.header_y is not None)
        self.draw_split()

    def draw_split(self):
        cv = self.canvas
        cv.delete("split")
        if not self.split_mode or self.layout is None or self.pil_base is None:
            return
        z, W, H = self.zoom, self.pil_base.width, self.pil_base.height
        cols = self.mode_var.get() == "columns"

        def label(x, y, text, color):
            tid = cv.create_text(x, y, text=text, anchor="nw", fill="white", font=("TkDefaultFont", 9, "bold"), tags="split")
            bb = cv.bbox(tid)
            r = cv.create_rectangle(bb[0] - 3, bb[1] - 1, bb[2] + 3, bb[3] + 1, fill=color, outline="", tags="split")
            cv.tag_lower(r, tid)

        if not cols:
            label(6, 6, "whole image: one block of text", "#444")
            return
        hy = self.layout.header_y
        top = (hy or 0)
        edges = [0] + sorted(self.layout.cuts) + [W]
        n = 0
        for a, b in zip(edges, edges[1:]):
            if b - a >= 12:
                n += 1
                label(a * z + 6, top * z + 6, f"col {n}", "#c0392b")
        for x in self.layout.cuts:
            cv.create_line(x * z, 0, x * z, H * z, fill="#ff2a2a", width=3, tags="split")
        if hy is not None:
            cv.create_line(0, hy * z, W * z, hy * z, fill="#2a62ff", width=3, tags="split")
            label(6, hy * z - 20, "header ↑ / columns ↓", "#1f4fcf")

    def run_ocr(self, boxes_only=False):
        if self.job_running or self.layout is None:
            return
        if not self.settle():
            return
        it = self.items[self.index]
        lay = c.Layout(mode=self.mode_var.get(), header_y=self.layout.header_y if self.hdr_var.get() else None,
                       cuts=sorted(int(x) for x in self.layout.cuts), auto=False, size=[self.pil_base.width, self.pil_base.height])
        if lay.mode == "columns" and not lay.cuts and not lay.header_y:
            lay.mode = "whole"
        psm = None if self.psm_var.get() == "auto" else int(self.psm_var.get())
        self.settings.update(lang=self.lang_var.get(), psm=self.psm_var.get(), upscale=self.up_var.get())
        c.save_settings(self.settings)
        self.start_job(it, lay, self.lang_var.get(), psm, self.up_var.get(), boxes_only)

    def build_map(self):
        if self.job_running:
            return
        it = self.items[self.index]
        lay = c.load_layout(self.folder, it.stem)
        if lay is None:
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            lay = c.detect_layout(it)
            self.root.config(cursor="")
        psm = None if self.settings["psm"] == "auto" else int(self.settings["psm"])
        self.start_job(it, lay, self.settings["lang"], psm, self.settings["upscale"], boxes_only=True)

    def start_job(self, item, layout, lang, psm, upscale, boxes_only):
        self.job_running = True
        self.root.config(cursor="watch")
        self.note("Running OCR… (you can keep reading, but this clipping is locked until it finishes)", 600000)

        def work():
            try:
                res = c.ocr_layout(item, layout, lang, psm, upscale, threads=1)
                self.job_q.put(("ok", item, layout, lang, boxes_only, res))
            except Exception as ex:                      # reported in the window
                self.job_q.put(("err", item, str(ex)))
        threading.Thread(target=work, daemon=True).start()

    def poll_jobs(self):
        try:
            msg = self.job_q.get_nowait()
        except queue.Empty:
            self.root.after(150, self.poll_jobs)
            return
        self.job_running = False
        self.root.config(cursor="")
        if msg[0] == "err":
            self.note("OCR failed: " + msg[2][:200], 12000)
            messagebox.showerror("OCR failed", msg[2], parent=self.root)
        else:
            _, item, layout, lang, boxes_only, res = msg
            self.finish_job(item, layout, lang, boxes_only, res)
        self.root.after(150, self.poll_jobs)

    def finish_job(self, item, layout, lang, boxes_only, res):
        stem = item.stem
        layout.size = res["size"]
        c.save_boxes(self.folder, stem, res["words"], res["size"])
        c.save_layout(self.folder, stem, layout, {"lang": lang})
        if not boxes_only:
            cp = self.clean_dir / f"{stem}.txt"
            if cp.exists():
                shutil.copy2(cp, cp.with_name(cp.name + ".bak"))
            (self.folder / "raw").mkdir(exist_ok=True)
            (self.folder / "raw" / f"{stem}.txt").write_text(res["raw"], encoding="utf-8")
            text = c.postprocess(res["raw"], self.dic if self.dic.loaded else None)
            cp.write_text(text + "\n", encoding="utf-8")
            self.set_reviewed(item.name, False)
        if self.items[self.index] == item:
            self.load(self.index)
            self.note("New OCR text loaded; the old text is saved as .bak and the clipping is marked not reviewed."
                      if not boxes_only else "Image-follow map built.", 9000)

    def revert_raw(self):
        raw = self.folder / "raw" / f"{self.items[self.index].stem}.txt"
        if not raw.exists():
            messagebox.showinfo("Revert", "There is no raw OCR file for this clipping.", parent=self.root)
            return
        if not messagebox.askyesno("Revert", "Replace the text with a fresh clean-up of the raw OCR?\n"
                                   "Your current text is kept as a .bak file.", parent=self.root):
            return
        if not self.settle():
            return
        cp = self.clean_path()
        shutil.copy2(cp, cp.with_name(cp.name + ".bak"))
        text = c.postprocess(raw.read_text(encoding="utf-8"), self.dic if self.dic.loaded else None)
        cp.write_text(text + "\n", encoding="utf-8")
        self.load(self.index)

    # ------------------------------------------------------------ split words
    def split_words(self):
        if not self.dic.loaded:
            messagebox.showinfo("Split words", "The dictionaries are still loading (or missing).", parent=self.root)
            return
        if not self.settle():
            return
        win = tk.Toplevel(self.root)
        win.title("Fix split words")
        win.transient(self.root)
        win.geometry("640x420")
        tk.Label(win, anchor="w", justify="left",
                 text="Pairs of pieces that are not words by themselves but make a real word when joined.\n"
                      "Select the ones to join (all are selected). Double-click one to see it in the text.").pack(fill="x", padx=10, pady=6)
        sc = tk.Radiobutton
        scope = tk.StringVar(value="this")
        row = tk.Frame(win)
        row.pack(fill="x", padx=10)
        sc(row, text="This clipping", variable=scope, value="this", command=lambda: fill()).pack(side="left")
        sc(row, text="All clippings", variable=scope, value="all", command=lambda: fill()).pack(side="left", padx=10)
        fr = tk.Frame(win)
        fr.pack(fill="both", expand=True, padx=10, pady=6)
        lb = tk.Listbox(fr, selectmode="extended", activestyle="none", font=("TkFixedFont", 10))
        sb = tk.Scrollbar(fr, command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="both", expand=True)
        info = tk.Label(win, anchor="w")
        info.pack(fill="x", padx=10)
        cands = []                                       # (path, a, b, joined, context)

        def fill():
            if not self.settle():
                return
            cands.clear()
            lb.delete(0, "end")
            paths = [self.clean_path()] if scope.get() == "this" else [self.clean_path(i) for i in range(len(self.items))]
            for p in paths:
                for a, b, jn, ctx in c.find_split_words(p.read_text(encoding="utf-8"), self.dic):
                    cands.append((p, a, b, jn, ctx))
                    tag = "" if scope.get() == "this" else p.stem[:18] + " · "
                    lb.insert("end", f"{tag}{ctx}   →   {jn}")
            lb.select_set(0, "end")
            info.config(text=f"{len(cands)} candidate(s)")

        def show(ev=None):
            sel = lb.curselection()
            if not sel or scope.get() != "this":
                return
            _, a, b, _, _ = cands[sel[0]]
            self.text.tag_remove("sel", "1.0", "end")
            self.text.tag_add("sel", f"1.0+{a}c", f"1.0+{b}c")
            self.text.see(f"1.0+{a}c")
            self.text.mark_set("insert", f"1.0+{a}c")
            self.update_follow()

        lb.bind("<Double-Button-1>", show)

        def apply():
            chosen = [cands[i] for i in lb.curselection()]
            if not chosen:
                return
            if scope.get() == "all" and not messagebox.askyesno(
                    "Join split words", f"Join {len(chosen)} pair(s) across all clippings?\nCopies go to clean/.undo/.", parent=win):
                return
            by_file = {}
            for p, a, b, jn, _ in chosen:
                by_file.setdefault(p, []).append((a, b, jn))
            undo = self.clean_dir / ".undo" / time.strftime("%Y%m%d-%H%M%S")
            for p, items in by_file.items():
                text = p.read_text(encoding="utf-8")
                if p != self.clean_path():
                    undo.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, undo / p.name)
                for a, b, jn in sorted(items, reverse=True):
                    text = text[:a] + jn + text[b:]
                p.write_text(text, encoding="utf-8")
            self.reload_text_from_disk()
            self.note(f"Joined {len(chosen)} split word(s).")
            fill()

        b = tk.Frame(win)
        b.pack(pady=8)
        tk.Button(b, text="Join selected", command=apply).pack(side="left", padx=4)
        tk.Button(b, text="Close", command=win.destroy).pack(side="left", padx=4)
        win.bind("<Escape>", lambda e: win.destroy())
        fill()

    # ------------------------------------------------------------ export, files
    def export(self):
        if not self.settle():
            return
        try:
            import export_clippings as ex
        except ImportError:
            messagebox.showerror("Export", "export_clippings.py must be in the same folder as this program.", parent=self.root)
            return
        self.root.config(cursor="watch")
        self.root.update_idletasks()
        try:
            r = ex.export_all([self.folder], self.folder / "exports")
        finally:
            self.root.config(cursor="")
        if messagebox.askyesno("Export finished",
                               f"{r['clippings']} clippings exported to\n{self.folder / 'exports'}\n\n"
                               "master_text.txt · names_index.md · names_index.csv\n\nOpen that folder?", parent=self.root):
            self.open_path(self.folder / "exports")

    def open_path(self, p):
        if not c.open_in_system(p):
            messagebox.showinfo("Open", f"Open this yourself:\n{p}", parent=self.root)

    def edit_file(self, name):
        p = c.ensure_config_files() / name
        self.open_path(p)
        self.note(f"Opened {p}. Save it and come back: changes are picked up automatically.", 9000)

    def run(self):
        self.root.mainloop()


def has_work(folder: Path) -> bool:
    return (folder / "clean").is_dir() and any(c.list_images(folder))


def welcome() -> str:
    """First screen when there is no folder to reopen: open a folder (OCR it if needed) or try the samples."""
    c.ensure_config_files()
    st = c.load_settings()
    root = tk.Tk(className="Proof-press")
    root.title(f"Welcome to {c.APP_NAME}")
    root.resizable(False, False)
    chosen = {"folder": None}
    icon = APP_DIR / "assets" / "proof-press-128.png"
    f = tk.Frame(root, padx=32, pady=22)
    f.pack()
    if icon.exists():
        root._img = tk.PhotoImage(file=str(icon))
        root.iconphoto(True, root._img)
        tk.Label(f, image=root._img).pack()
    tk.Label(f, text=f"Welcome to {c.APP_NAME}", font=("TkDefaultFont", 16, "bold")).pack(pady=(8, 2))
    tk.Label(f, text=c.APP_TAGLINE).pack()
    tk.Label(f, justify="left", pady=14, text=(
        "1.  Put your clipping images (PNG, JPG or TIFF) in a folder.\n"
        "2.  Open the folder. Proof-Press reads the text from each image (OCR).\n"
        "3.  Proofread each clipping next to its image, then export it all with citations.")).pack()
    status = tk.Label(f, fg="#555")

    def use(folder):
        folder = Path(folder).resolve()
        if App.clipping_items(folder):
            chosen["folder"] = str(folder)
            root.destroy()
        elif not c.list_images(folder):
            messagebox.showinfo(c.APP_NAME, "There are no clipping images (PNG, JPG or TIFF) in that folder.", parent=root)
        else:
            OcrRunner(root, folder, lambda res: use(folder) if res and App.clipping_items(folder) else None, st)

    def pick():
        p = filedialog.askdirectory(parent=root, title="Open a clippings folder", mustexist=True,
                                    initialdir=st.get("last_folder") or str(Path.home()))
        if p:
            use(p)

    def samples():
        d = prepare_samples()
        if d:
            use(d)

    b = tk.Frame(f)
    b.pack(pady=(0, 6))
    tk.Button(b, text="Open a folder…", font=("TkDefaultFont", 10, "bold"), command=pick).pack(side="left", padx=4)
    if SAMPLES_DIR.is_dir():
        tk.Button(b, text="Try the sample clippings", command=samples).pack(side="left", padx=4)
    recent = [r for r in st.get("recent_folders", []) if Path(r).is_dir()]
    if recent:
        tk.Label(f, text="Recent folders", font=("TkDefaultFont", 10, "bold")).pack(pady=(12, 2))
        for r in recent:
            tk.Button(f, text=r, relief="flat", fg="#1a5fb4", cursor="hand2", command=lambda r=r: use(r)).pack()
    status.pack()
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    if not chosen["folder"]:
        sys.exit(0)
    return chosen["folder"]


def selftest(report_path: str) -> int:
    """Check a built copy of the app without opening its window: used by the automatic builds.

    Writes a JSON report and returns 0 if everything essential works.
    """
    import json
    import tempfile
    r = {"version": c.APP_VERSION, "platform": sys.platform, "python": sys.version.split()[0],
         "frozen": bool(getattr(sys, "frozen", False)), "app_dir": str(c.APP_DIR)}
    ok = True
    try:
        root = tk.Tk()
        root.withdraw()
        r["tk"] = root.tk.call("info", "patchlevel")
        root.destroy()
    except Exception as e:
        r["tk"], ok = f"FAILED: {e}", False
    r["samples"] = len(c.list_images(SAMPLES_DIR)) if SAMPLES_DIR.is_dir() else 0
    r["guide"] = (APP_DIR / "USER-GUIDE.md").exists()
    tmp = Path(tempfile.mkdtemp())
    os.environ.setdefault("XDG_CONFIG_HOME", str(tmp / "config"))
    try:
        d = c.Dictionary().load()
        r["dictionary"] = {"sources": d.sources, "missing": d.missing, "hunspell": d.hs_dicts, "bundled": d.bundled,
                           "renunció": d.status("renunció"), "insurrecclonado": d.status("insurrecclonado")}
        ok &= not d.missing and d.status("renunció") == 0 and d.status("insurrecclonado") == 2
    except Exception as e:
        r["dictionary"], ok = f"FAILED: {e}", False
    r["tesseract"] = c.tesseract_exe()
    r["tesseract_langs"] = sorted(c.tesseract_langs())
    need_ocr = "--need-ocr" in sys.argv
    if r["tesseract"]:
        src = next(p for p in c.list_images(SAMPLES_DIR) if "ORDERED-TO-ROW" in p.name)
        for jobs in (1, 2):                                  # 2 = with worker processes
            key = f"ocr_jobs{jobs}"
            try:
                folder = tmp / f"clips{jobs}"
                folder.mkdir()
                shutil.copy2(src, folder / "a.jpg")
                shutil.copy2(src, folder / "b.jpg")
                tasks = ocr.plan_tasks(folder, "eng", columns=False, log=lambda m: None)
                res = ocr.run_batch(folder, tasks, "eng", jobs=jobs, log=lambda m: None)
                clean = folder / "clean" / "a.txt"
                text = clean.read_text(encoding="utf-8") if clean.exists() else ""
                r[key] = {"done": res["done"], "errors": res["errors"], "text": text[:80]}
                ok &= len(res["done"]) == 2 and "lifeboat" in text
            except Exception as e:
                import traceback
                r[key], ok = "FAILED: " + traceback.format_exc()[-600:], False
    elif need_ocr:
        ok = False
    r["ok"] = bool(ok)
    Path(report_path).write_text(json.dumps(r, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if ok else 1


def main():
    import multiprocessing
    multiprocessing.freeze_support()                     # needed once the app is bundled (Windows / Mac)
    for name in ("stdout", "stderr"):                    # a windowed Windows app has no console to print to
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))
    # Finder on older macOS adds a "-psn_…" argument; options start with "--".
    args = [a for a in sys.argv[1:] if not a.startswith("-psn")]
    if "--selftest" in args:
        i = args.index("--selftest")
        sys.exit(selftest(args[i + 1] if i + 1 < len(args) else "selftest.json"))
    args = [a for a in args if not a.startswith("--")]
    last = c.load_settings().get("last_folder")
    if args:
        folder = args[0]
    elif has_work(Path(".")):
        folder = "."
    elif last and has_work(Path(last)):                # reopen where you left off
        folder = last
    else:
        folder = welcome()
    App(folder).run()


if __name__ == "__main__":
    main()
