#!/usr/bin/env python3
"""Review window for OCR'd clippings: the image on the left, your editable text on the right.

Run it from the folder with the clippings (after ocr_clean.py):

    python3 review_clippings.py                 # current folder
    python3 review_clippings.py /path/to/folder

Highlights in the text:  red = word not in Spanish or English, orange = valid only if accents are ignored,
yellow = odd symbol.  F8 / Shift+F8 jump to the next / previous one.  Right-click a word for suggestions
or to add it to your dictionary.

Keys:  Ctrl+Enter  save, mark reviewed, next        Alt+Right  skip ahead (nothing marked)
       Alt+Left    previous                          F8 / Shift+F8  next / previous suspicious spot
       Ctrl+H      find / replace                    Ctrl +/-  text size       Ctrl+wheel  zoom image
"""
from __future__ import annotations

import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from bisect import bisect_right
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

try:
    from PIL import Image, ImageChops, ImageEnhance, ImageOps, ImageTk
except ImportError:
    sys.exit("This needs Pillow with Tk support:  sudo apt install python3-pil.imagetk")

import cliplib as c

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


def blend(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


class App:
    def __init__(self, folder: str):
        self.folder = Path(folder).resolve()
        c.ensure_config_files()
        self.settings = c.load_settings()
        self.clean_dir = self.folder / "clean"
        self.items = [p for p in c.list_images(self.folder) if (self.clean_dir / f"{p.stem}.txt").exists()]
        if not self.items:
            sys.exit("No images with a matching clean/<name>.txt here. Run ocr_clean.py first.")
        self.reviewed = c.read_reviewed(self.folder)
        self.flagged = c.flagged_names(self.folder)
        self.index = next((i for i, p in enumerate(self.items) if p.name not in self.reviewed), 0)
        self.visible = list(range(len(self.items)))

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

        self.build_ui()
        self.apply_theme()
        self.refresh_visible()
        self.load(self.index)
        self.root.after(300, self.poll_dict)
        self.root.after(150, self.poll_jobs)
        self.root.after(60000, self.autosave)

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
            self.root.after(300, self.poll_dict)
            return
        self.analyze()
        if "Spanish" in self.dic.missing:
            self.legend.config(text="No Spanish dictionary found, so Spanish words show red. Fix: sudo apt install hunspell hunspell-es hunspell-en-us  (then reopen)",
                               fg="#b00020")
        elif self.dic.loaded:
            self.legend.config(text="red = not Spanish/English · orange = accent problem · yellow = odd symbol   (F8: next)")
        else:
            self.legend.config(text="Spell-check off: sudo apt install wspanish wamerican  ·  yellow = odd symbol")

    # --------------------------------------------------------------------- UI
    def build_ui(self):
        self.root = root = tk.Tk(className="Proof-press")
        root.title(c.APP_NAME)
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
        tk.Button(top, text="Re-OCR…", command=self.enter_split).pack(side="left", padx=4)
        mb = tk.Menubutton(top, text="Tools ▾", relief="raised")
        m = tk.Menu(mb, tearoff=0)
        m.add_command(label="Export master text + names index…", command=self.export)
        m.add_command(label="Fix split words (liber tad → libertad)…", command=self.split_words)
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
        e.bind("<Return>", lambda ev: self.goto())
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
        cv.bind("<Button-3>", self.on_right)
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
        for tag in ("flag", "acc", "unk"):               # later tags win: unknown is on top
            self.text.tag_configure(tag)
        t = self.text
        t.bind("<<Modified>>", self.on_modified)
        t.bind("<KeyRelease>", lambda e: self.update_follow())
        t.bind("<ButtonRelease-1>", lambda e: self.update_follow())
        t.bind("<Button-3>", self.text_menu)
        for seq, fn in (("<Control-Return>", self.save_next), ("<Control-Shift-Return>", lambda: self.go(-1)),
                        ("<Alt-Right>", lambda: self.go(+1)), ("<Alt-Left>", lambda: self.go(-1)),
                        ("<F8>", lambda: self.jump_suspect(True)), ("<Shift-F8>", lambda: self.jump_suspect(False)),
                        ("<Control-h>", self.find_replace), ("<Control-plus>", lambda: self.change_size(+1)),
                        ("<Control-equal>", lambda: self.change_size(+1)), ("<Control-minus>", lambda: self.change_size(-1)),
                        ("<Control-0>", lambda: self.set_size(13))):
            t.bind(seq, lambda e, f=fn: (f(), "break")[1])
            root.bind(seq, lambda e, f=fn: (f(), "break")[1])
        root.bind("<FocusIn>", self.on_focus)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def build_insert_bar(self):
        for w in self.insert_bar.winfo_children():
            w.destroy()
        self.upper = getattr(self, "upper", False)
        tk.Label(self.insert_bar, text="Insert:", font=("TkDefaultFont", 8)).pack(side="left")
        for ch in INSERT_CHARS + [v.upper() if self.upper else v for v in VOWELS]:
            tk.Button(self.insert_bar, text=ch, width=2, padx=0, pady=0,
                      command=lambda ch=ch: self.insert_char(ch)).pack(side="left", padx=1)
        tk.Button(self.insert_bar, text="⇧", width=2, padx=0, pady=0, command=self.toggle_upper).pack(side="left", padx=(6, 0))

    def toggle_upper(self):
        self.upper = not self.upper
        self.build_insert_bar()

    def insert_char(self, ch):
        self.text.insert("insert", ch)
        self.text.focus_set()

    # ----------------------------------------------------------------- theme
    def apply_theme(self):
        bg, fg = self.settings["bg"], self.settings["fg"]
        t = self.text
        t.configure(bg=bg, fg=fg, insertbackground=fg, selectbackground=blend(bg, fg, 0.35), selectforeground=fg,
                    inactiveselectbackground=blend(bg, fg, 0.3))
        t.tag_configure("flag", background=blend(bg, "#ffd400", 0.8))
        t.tag_configure("acc", background=blend(bg, "#ff9d00", 0.55), underline=True)
        t.tag_configure("unk", background=blend(bg, "#ff3b3b", 0.5), underline=True)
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
        self.root.title(f"{c.APP_NAME} — {it.name}")
        self.canvas.delete("follow")
        if not self.boxes:
            self.note("No image-follow map for this clipping yet (Tools ▸ Build image-follow map).", 6000)
        self.text.focus_set()
        self.update_follow()

    def save_text(self):
        content = self.text.get("1.0", "end-1c").rstrip() + "\n"
        if content != self.saved_content:
            self.clean_path().write_text(content, encoding="utf-8")
            self.saved_content = content
            return True
        return False

    def set_reviewed(self, name, value):
        (self.reviewed.add if value else self.reviewed.discard)(name)
        c.write_reviewed(self.folder, self.reviewed)

    def toggle_reviewed(self):
        self.set_reviewed(self.items[self.index].name, self.rev_var.get())
        self.refresh_visible()

    def go(self, delta, mark=False):
        self.save_text()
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

    def goto(self):
        q = self.goto_var.get().strip()
        if not q:
            return
        if q.isdigit() and 1 <= int(q) <= len(self.items):
            target = int(q) - 1
        else:
            n = len(self.items)
            target = next(((self.index + k) % n for k in range(1, n + 1) if q.lower() in self.items[(self.index + k) % n].name.lower()), None)
        if target is None:
            self.note(f"Nothing matches “{q}”.")
            return
        self.save_text()
        if target not in self.visible:
            self.filter_var.set("All")
        self.load(target)

    def autosave(self):
        if self.save_text():
            self.note("autosaved " + time.strftime("%H:%M"), 3000)
        self.root.after(60000, self.autosave)

    def close(self):
        self.save_text()
        self.settings["geometry"] = self.root.geometry()
        c.save_settings(self.settings)
        self.root.destroy()

    def on_focus(self, e):
        if e.widget is self.root and self._custom_mtime() != self.custom_mtime:
            self.custom_mtime = self._custom_mtime()
            self.dic.reload_custom()
            self.analyze()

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
        for tag in ("flag", "acc", "unk"):
            t.tag_remove(tag, "1.0", "end")
        starts, pos = [], 0
        for ln in content.split("\n"):
            starts.append(pos)
            pos += len(ln) + 1

        def idx(off):
            i = bisect_right(starts, off) - 1
            return f"{i + 1}.{off - starts[i]}"

        flag = []
        for pattern, _ in c.SYMBOL_FLAGS:
            for m in re.finditer(pattern, content):
                flag += [idx(m.start()), idx(m.end())]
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
        if flag:
            t.tag_add("flag", *flag)
        if acc:
            t.tag_add("acc", *acc)
        if unk:
            t.tag_add("unk", *unk)
        self.suspects = (len(flag) // 2, len(acc) // 2, len(unk) // 2)

    def jump_suspect(self, forward=True):
        t = self.text
        tags = ("flag", "acc", "unk")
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
        m.add_command(label="Cut", command=lambda: t.event_generate("<<Cut>>"))
        m.add_command(label="Copy", command=lambda: t.event_generate("<<Copy>>"))
        m.add_command(label="Paste", command=lambda: t.event_generate("<<Paste>>"))
        m.tk_popup(event.x_root, event.y_root)

    def replace_range(self, a, b, new):
        t = self.text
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

    # --------------------------------------------------------- find / replace
    def find_replace(self):
        win = tk.Toplevel(self.root)
        win.title("Find / Replace")
        win.transient(self.root)
        try:
            sel = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            sel = ""
        f_var, r_var = tk.StringVar(value=sel), tk.StringVar()
        word, case, remember = tk.BooleanVar(value=True), tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        scope = tk.StringVar(value="this")
        g = tk.Frame(win, padx=10, pady=8)
        g.pack()
        tk.Label(g, text="Find").grid(row=0, column=0, sticky="e")
        fe = tk.Entry(g, textvariable=f_var, width=34)
        fe.grid(row=0, column=1, columnspan=2, pady=2)
        tk.Label(g, text="Replace with").grid(row=1, column=0, sticky="e")
        tk.Entry(g, textvariable=r_var, width=34).grid(row=1, column=1, columnspan=2, pady=2)
        tk.Checkbutton(g, text="Whole word", variable=word).grid(row=2, column=1, sticky="w")
        tk.Checkbutton(g, text="Match case", variable=case).grid(row=2, column=2, sticky="w")
        tk.Radiobutton(g, text="This clipping", variable=scope, value="this").grid(row=3, column=1, sticky="w")
        tk.Radiobutton(g, text="All clippings in this folder", variable=scope, value="all").grid(row=3, column=2, sticky="w")
        tk.Checkbutton(g, text="Also fix it automatically in future OCR runs", variable=remember).grid(row=4, column=1, columnspan=2, sticky="w")
        info = tk.Label(g, text="", fg="#555")
        info.grid(row=5, column=0, columnspan=3, pady=4)

        def pattern():
            f = f_var.get()
            if not f:
                return None
            p = re.escape(f)
            if word.get():
                p = (r"(?<![^\W\d_])" if f[0].isalpha() else "") + p + (r"(?![^\W\d_])" if f[-1].isalpha() else "")
            return re.compile(p, 0 if case.get() else re.IGNORECASE)

        def targets():
            self.save_text()
            return [self.clean_path()] if scope.get() == "this" else [self.clean_path(i) for i in range(len(self.items))]

        def preview():
            pat = pattern()
            if not pat:
                return
            total = files = 0
            for p in targets():
                n = len(pat.findall(p.read_text(encoding="utf-8")))
                total += n
                files += 1 if n else 0
            info.config(text=f"{total} match(es) in {files} clipping(s)")

        def do():
            pat = pattern()
            if not pat:
                return
            paths = targets()
            hits = [(p, pat.subn(lambda m: r_var.get(), p.read_text(encoding="utf-8"))) for p in paths]
            hits = [(p, t, n) for p, (t, n) in hits if n]
            total = sum(n for _, _, n in hits)
            if not total:
                info.config(text="Nothing found.")
                return
            if scope.get() == "all" and not messagebox.askyesno(
                    "Replace in all clippings", f"Replace {total} match(es) in {len(hits)} clipping(s)?\n"
                    "Copies of the old files go to clean/.undo/.", parent=win):
                return
            if scope.get() == "all":
                undo = self.clean_dir / ".undo" / time.strftime("%Y%m%d-%H%M%S")
                undo.mkdir(parents=True, exist_ok=True)
                for p, _, _ in hits:
                    shutil.copy2(p, undo / p.name)
            for p, text, _ in hits:
                p.write_text(text, encoding="utf-8")
            if remember.get():
                c.add_fix(f_var.get(), r_var.get())
            self.loading = True
            self.saved_content = self.clean_path().read_text(encoding="utf-8")
            pos = self.text.index("insert")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", self.saved_content.rstrip("\n"))
            self.text.mark_set("insert", pos)
            self.text.edit_modified(False)
            self.loading = False
            self.align_dirty = True
            self.analyze()
            info.config(text=f"Replaced {total} in {len(hits)} clipping(s).")
            self.note(f"Replaced {total} match(es) in {len(hits)} clipping(s).")

        b = tk.Frame(g)
        b.grid(row=6, column=0, columnspan=3, pady=(6, 0))
        tk.Button(b, text="Count", command=preview).pack(side="left", padx=4)
        tk.Button(b, text="Replace all", command=do).pack(side="left", padx=4)
        tk.Button(b, text="Close", command=win.destroy).pack(side="left", padx=4)
        fe.focus_set()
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
        self.save_text()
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
        self.save_text()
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
        self.save_text()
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
        self.save_text()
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
            self.save_text()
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
        self.save_text()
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
        try:
            subprocess.Popen(["xdg-open", str(p)])
        except OSError:
            messagebox.showinfo("Open", f"Open this yourself:\n{p}", parent=self.root)

    def edit_file(self, name):
        p = c.ensure_config_files() / name
        self.open_path(p)
        self.note(f"Opened {p}. Save it and come back: changes are picked up automatically.", 9000)

    def run(self):
        self.root.mainloop()


def has_work(folder: Path) -> bool:
    return (folder / "clean").is_dir() and any(c.list_images(folder))


def choose_folder() -> str:
    """Launched from the app menu: ask which clippings folder to open."""
    root = tk.Tk()
    root.withdraw()
    st = c.load_settings()
    start = st.get("last_folder") or str(Path.home())
    while True:
        picked = filedialog.askdirectory(title="Proof-Press: choose the folder with your clippings (it needs a clean/ folder)",
                                         initialdir=start, mustexist=True)
        if not picked:
            sys.exit(0)
        if has_work(Path(picked)):
            st["last_folder"] = picked
            c.save_settings(st)
            root.destroy()
            return picked
        start = picked
        messagebox.showinfo("Proof-Press", "That folder has no clean/ folder with OCR text yet.\n"
                            "Run  python3 ocr_clean.py  inside it first, or pick another folder.")


def main():
    if len(sys.argv) > 1:
        folder = sys.argv[1]
    elif has_work(Path(".")):
        folder = "."
    else:
        folder = choose_folder()
    App(folder).run()


if __name__ == "__main__":
    main()
