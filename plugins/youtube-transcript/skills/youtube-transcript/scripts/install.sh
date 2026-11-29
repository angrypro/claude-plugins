#!/usr/bin/env bash
# Installs or updates yt-dlp, the only thing the youtube-transcript skill needs.
# Everything goes to the user's home: no sudo, no system packages. Safe to run
# again: it updates what is there instead of installing a second copy.
#
# Usage: install.sh [--check | --uninstall] [--method pipx|uv|venv]
#   (no option)      install yt-dlp, or update the copy it finds
#   --check          only report which yt-dlp the skill uses; changes nothing
#                    (exit 1 if it is missing or older than 90 days)
#   --uninstall      remove only what this installer installed (see MARKER)
#   --method M       how to install when yt-dlp is not managed yet; default: the
#                    first available of pipx, uv, venv
#
# Methods:
#   pipx  pipx install "yt-dlp[default]"      -> ~/.local/bin/yt-dlp
#   uv    uv tool install "yt-dlp[default]"   -> ~/.local/bin/yt-dlp
#   venv  python3 -m venv in ~/.local/share/youtube-transcript/venv (needs python3-venv
#         on Debian/Ubuntu); the skill finds it there, nothing is added to PATH
# A yt-dlp that pipx or uv already manage is upgraded with that same tool. A copy
# installed some other way (pip --user, apt) is never overwritten: if pipx/uv refuse
# because of it, the private venv is used instead, and the skill picks the newest.
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$SKILL_DIR/scripts/youtube_transcript.py"
DATA="$HOME/.local/share/youtube-transcript"
VENV="$DATA/venv"
MARKER="$DATA/installed-by"   # the method this installer used: pipx | uv | venv
PKG="yt-dlp[default]"

MODE=install
METHOD=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check) MODE=check ;;
    --uninstall) MODE=uninstall ;;
    --method) METHOD="${2:?--method needs pipx, uv or venv}"; shift ;;
    -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done
case "$METHOD" in ""|pipx|uv|venv) ;; *) echo "--method must be pipx, uv or venv" >&2; exit 2 ;; esac

have() { command -v "$1" >/dev/null 2>&1; }
managed_by_pipx() { have pipx && pipx list --short 2>/dev/null | grep -q '^yt-dlp '; }
managed_by_uv() { have uv && uv tool list 2>/dev/null | grep -q '^yt-dlp '; }
check() { python3 "$SCRIPT" --check; }

if ! have python3; then
  echo "python3 is missing: install Python 3 (Ubuntu/Debian: sudo apt install python3)." >&2
  exit 1
fi

if [ "$MODE" = check ]; then
  check
  exit $?
fi

if [ "$MODE" = uninstall ]; then
  by="$(cat "$MARKER" 2>/dev/null || true)"
  case "$by" in
    pipx) managed_by_pipx && pipx uninstall yt-dlp ;;
    uv) managed_by_uv && uv tool uninstall yt-dlp ;;
  esac
  if [ -d "$VENV" ]; then rm -rf "$VENV"; echo "removed $VENV"; fi
  rm -f "$MARKER"
  rmdir "$DATA" 2>/dev/null || true
  [ -z "$by" ] && echo "nothing installed by this skill to remove (a yt-dlp installed some other way is kept)"
  check || true
  exit 0
fi

remember() { mkdir -p "$DATA"; echo "$1" > "$MARKER"; }

install_venv() {
  echo "installing $PKG in a private venv: $VENV"
  mkdir -p "$DATA"
  if [ ! -x "$VENV/bin/python" ]; then
    rm -rf "$VENV"
    if have uv; then
      uv venv -q "$VENV"
    elif ! python3 -m venv "$VENV" 2>/dev/null; then
      rm -rf "$VENV"
      echo "cannot create a Python venv. Install one of these and run again:" >&2
      echo "  sudo apt install pipx        (or: sudo apt install python3-venv)" >&2
      echo "  on macOS: brew install pipx" >&2
      exit 1
    fi
  fi
  if [ -x "$VENV/bin/pip" ]; then
    "$VENV/bin/pip" install -q --upgrade pip "$PKG"
  else
    uv pip install -q --python "$VENV/bin/python" --upgrade "$PKG"
  fi
  remember venv
}

# 1. Update what is already managed.
if managed_by_pipx; then
  echo "updating yt-dlp with pipx"
  pipx upgrade yt-dlp || pipx install --force "$PKG"
elif managed_by_uv; then
  echo "updating yt-dlp with uv"
  uv tool upgrade yt-dlp
elif [ -x "$VENV/bin/yt-dlp" ] && [ -z "$METHOD" ]; then
  install_venv
else
  # 2. Fresh install with the chosen or first available method.
  if [ -z "$METHOD" ]; then
    if have pipx; then METHOD=pipx; elif have uv; then METHOD=uv; else METHOD=venv; fi
  fi
  case "$METHOD" in
    pipx)
      have pipx || { echo "pipx is not installed" >&2; exit 1; }
      echo "installing $PKG with pipx"
      if pipx install "$PKG"; then remember pipx
      else echo "pipx refused (another yt-dlp in ~/.local/bin?); using a private venv"; install_venv; fi ;;
    uv)
      have uv || { echo "uv is not installed" >&2; exit 1; }
      echo "installing $PKG with uv"
      if uv tool install "$PKG"; then remember uv
      else echo "uv refused (another yt-dlp in ~/.local/bin?); using a private venv"; install_venv; fi ;;
    venv) install_venv ;;
  esac
fi

echo
check
