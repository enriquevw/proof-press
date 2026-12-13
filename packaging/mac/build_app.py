#!/usr/bin/env python3
"""Build Proof-Press.app (and a zip of it) for macOS. Runs on any system: the app is just files.

    python3 packaging/mac/build_app.py            # -> dist/Proof-Press-<version>-Mac.zip

The app has no Python inside: it starts an installed Python 3 (python.org, MacPorts or Homebrew),
which is what lets it run on macOS 10.13 High Sierra as well as on new Macs.
"""
import shutil
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import cliplib  # noqa: E402

CODE = ["review_clippings.py", "cliplib.py", "ocr_clean.py", "export_clippings.py", "textools.py"]
FOLDERS = ["assets", "samples", "dicts"]
DOCS = ["USER-GUIDE.md", "CHANGELOG.txt", "README.txt", "THIRD-PARTY-NOTICES.txt", "LICENSE"]

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Proof-Press</string>
  <key>CFBundleDisplayName</key><string>Proof-Press</string>
  <key>CFBundleIdentifier</key><string>app.proof-press</string>
  <key>CFBundleVersion</key><string>{v}</string>
  <key>CFBundleShortVersionString</key><string>{v}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>Proof-Press</string>
  <key>CFBundleIconFile</key><string>proof-press.icns</string>
  <key>LSMinimumSystemVersion</key><string>10.13</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>© {author}</string>
</dict>
</plist>
"""

FIRST_RUN = """PROOF-PRESS FOR MAC

1. Move Proof-Press to your Applications folder.
2. Proof-Press needs Python 3 (free). If you don't have it, Proof-Press will offer to open
   python.org: download the macOS installer and install it. Python 3.13 works on macOS 10.13
   High Sierra and newer.
3. The first time you open Proof-Press, macOS will say it is from an unidentified developer:
   - macOS 10.13 to 14: right-click (or Ctrl+click) Proof-Press, choose Open, then Open again.
   - macOS 15 and newer: try to open it once, then go to System Settings > Privacy & Security,
     scroll down and click "Open Anyway".
   The first start also sets up an image library (Pillow); that needs the internet once.
4. To read text from new images (OCR) you need Tesseract:
   - macOS 10.13 or other older Macs: install MacPorts (macports.org), then in Terminal:
         sudo port install tesseract tesseract-spa tesseract-eng
   - Newer Macs with Homebrew:   brew install tesseract tesseract-lang
   Proofreading clippings that already have text, like the samples, works without it.

The user guide is in the app: Help > User guide.
"""


def build(out_dir: Path) -> Path:
    v = cliplib.APP_VERSION
    stage = out_dir / "mac"
    shutil.rmtree(stage, ignore_errors=True)
    app = stage / "Proof-Press.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    res = app / "Resources"
    (res / "app").mkdir(parents=True)
    (app / "Info.plist").write_text(PLIST.format(v=v, author=cliplib.APP_AUTHOR), encoding="utf-8")
    launcher = app / "MacOS" / "Proof-Press"
    shutil.copy2(ROOT / "packaging" / "mac" / "launcher.sh", launcher)
    launcher.chmod(0o755)
    shutil.copy2(ROOT / "assets" / "proof-press.icns", res / "proof-press.icns")
    for f in CODE + [d for d in DOCS if (ROOT / d).exists()]:
        shutil.copy2(ROOT / f, res / "app" / f)
    for d in FOLDERS:
        shutil.copytree(ROOT / d, res / "app" / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    (stage / "Read me first.txt").write_text(FIRST_RUN, encoding="utf-8")

    zip_path = out_dir / f"Proof-Press-{v}-Mac.zip"
    zip_path.unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(stage.rglob("*")):
            rel = p.relative_to(stage).as_posix()
            info = zipfile.ZipInfo(rel + ("/" if p.is_dir() else ""))
            info.create_system = 3                          # Unix, so the permissions below are kept
            mode = 0o755 if (p.is_dir() or p == launcher) else 0o644
            info.external_attr = ((stat.S_IFDIR if p.is_dir() else stat.S_IFREG) | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, b"" if p.is_dir() else p.read_bytes())
    return zip_path


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    out.mkdir(parents=True, exist_ok=True)
    print(build(out))
