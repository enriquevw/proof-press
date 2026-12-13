#!/bin/bash
# Proof-Press for Mac: starts the app with a Python 3 that is already installed
# (python.org, MacPorts or Homebrew). Works on macOS 10.13 High Sierra and newer.
# Written for the bash 3.2 that comes with macOS.

APP_RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
APP_CODE="$APP_RES/app"
LOG="$HOME/Library/Logs/Proof-Press.log"
mkdir -p "$HOME/Library/Logs" 2>/dev/null
export PATH="/opt/local/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"   # MacPorts / Homebrew tools (tesseract, hunspell)

alert() {   # alert "message" ["button"]  -> prints the button pressed
    /usr/bin/osascript -e "display dialog \"$1\" with title \"Proof-Press\" buttons {\"Cancel\", \"${2:-OK}\"} default button 2 with icon note" \
        -e 'button returned of result' 2>/dev/null
}

good_python() {   # Python 3.8+ with Tk
    "$1" -c 'import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1
}

# Newest python.org Python first, then MacPorts / Homebrew / anything on PATH.
# (/usr/bin/python3 is skipped: on newer macOS it only offers to install developer tools.)
CANDIDATES=()
[ -n "$PROOF_PRESS_PYTHON" ] && CANDIDATES+=("$PROOF_PRESS_PYTHON")   # to choose a specific Python
for minor in 20 19 18 17 16 15 14 13 12 11 10 9 8; do
    p="/Library/Frameworks/Python.framework/Versions/3.$minor/bin/python3"
    [ -x "$p" ] && CANDIDATES+=("$p")
done
CANDIDATES+=(/opt/local/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3)
for minor in 20 19 18 17 16 15 14 13 12 11 10 9 8; do     # python3.13, python3.12… on the PATH
    command -v "python3.$minor" >/dev/null 2>&1 && CANDIDATES+=("$(command -v "python3.$minor")")
done
command -v python3 >/dev/null 2>&1 && CANDIDATES+=("$(command -v python3)")

PY=""
for p in "${CANDIDATES[@]}"; do
    [ "$p" = "/usr/bin/python3" ] && continue
    if [ -x "$p" ] && good_python "$p"; then PY="$p"; break; fi
done

if [ -z "$PY" ]; then
    b=$(alert "Proof-Press needs Python 3, which is free.\n\nDownload the macOS installer from python.org (Python 3.13 works on macOS 10.13 and newer), install it, then open Proof-Press again." "Open python.org")
    [ "$b" = "Open python.org" ] && /usr/bin/open "https://www.python.org/downloads/macos/"
    exit 1
fi

# Pillow (images) is installed once, for this user only.
if ! "$PY" -c 'import PIL.ImageTk' >/dev/null 2>&1; then
    b=$(alert "Proof-Press needs to set itself up the first time (it downloads Pillow, an image library, about 3 MB). This takes a minute." "Set up")
    [ "$b" = "Set up" ] || exit 1
    if ! "$PY" -m pip install --user --upgrade pillow >"$LOG" 2>&1; then
        alert "Setting up failed. Details are in:\n$LOG\n\nCheck your internet connection and try again." >/dev/null
        exit 1
    fi
fi

cd "$HOME"
exec "$PY" "$APP_CODE/review_clippings.py" "$@" 2>>"$LOG"
