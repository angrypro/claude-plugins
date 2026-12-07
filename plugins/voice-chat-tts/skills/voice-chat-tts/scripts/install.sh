#!/usr/bin/env bash
# Installs Claude Voice: Claude Code answers read out loud with Kokoro
# (local TTS; English, Portuguese or Spanish). Safe to run again: it only
# changes what is missing or outdated.
#
# Usage: install.sh [--check | --uninstall] [--lang en|pt|es] [--model-from DIR] [--no-speak]
#   (no option)       install or update everything in the user's home from files/
#                     (the Git version wins; the home copy is overwritten)
#   --check           only report the state; changes nothing (exit 1 if incomplete)
#   --uninstall       remove programs, hooks, the CLAUDE.md section, venv and model
#                     (keeps voice/sound/language settings, the log and backups)
#   --lang CODE       set the user language (en, pt, es); default: keep it, or English
#   --model-from DIR  copy the model from DIR instead of downloading it
#   --no-speak        do not play the test audio at the end
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FILES="$SKILL_DIR/files"
CONFIGURE="python3 $SKILL_DIR/scripts/configure.py"

BIN="$HOME/.local/bin"
HOOKS_DIR="$HOME/.claude/hooks"
KOKORO_DIR="$HOME/.local/share/claude-voice"
VENV="$KOKORO_DIR/venv"
PY="$VENV/bin/python"
LANG_FILE="$HOME/.claude/claude-voice-lang"

KOKORO_ONNX_VERSION="0.6.1"
# Python range kokoro-onnx accepts (Requires-Python). It is only for the venv:
# the hook and the commands run with the system python3 (3.8 or newer).
VENV_PY_SPEC=">=3.10,<3.14"
VENV_PY_CHECK='import sys; sys.exit(not ((3, 10) <= sys.version_info[:2] < (3, 14)))'
VENV_PYTHON=""   # interpreter for the venv, found by find_venv_python
MODEL_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
declare -A SHA256=(
  [kokoro-v1.0.onnx]=7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5
  [voices-v1.0.bin]=bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
)
# file in files/  ->  destination and mode
PROGRAMS=(
  "claude-voice|$BIN/claude-voice|755"
  "claude-voices|$BIN/claude-voices|755"
  "claude-voice-hook.py|$HOOKS_DIR/claude-voice-hook.py|755"
  "claude_voice_i18n.py|$KOKORO_DIR/claude_voice_i18n.py|644"
  "claude_voice_daemon.py|$KOKORO_DIR/claude_voice_daemon.py|644"
  "claude_voice_say.py|$KOKORO_DIR/claude_voice_say.py|644"
  "claude_voice_sounds.py|$KOKORO_DIR/claude_voice_sounds.py|644"
  "claude_voice_keys.py|$KOKORO_DIR/claude_voice_keys.py|644"
  "REFERENCE.md|$KOKORO_DIR/REFERENCE.md|644"
)
# installation before the rename to Claude Voice (claude-voz + ~/.local/share/kokoro)
LEGACY_DIR="$HOME/.local/share/kokoro"
LEGACY_SETTINGS=(  # old name : new name, in ~/.claude
  "claude-voz-config:claude-voice-config" "claude-voz-off:claude-voice-off"
  "claude-voz-lang:claude-voice-lang" "claude-voz-som:claude-voice-sound"
  "claude-voz-som-off:claude-voice-sound-off"
)
# other names for the same command (one per language)
LINKS=(claude-voz claude-audio)

MODE=install
MODEL_FROM=""
SPEAK=1
SET_LANG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check) MODE=check;;
    --uninstall) MODE=uninstall;;
    --lang) SET_LANG="${2:?missing language after --lang (en, pt or es)}"; shift;;
    --model-from) MODEL_FROM="${2:?missing folder after --model-from}"; shift;;
    --no-speak) SPEAK=0;;
    -h|--help) sed -n '2,15p' "$0"; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
  shift
done
case "$SET_LANG" in ""|en|pt|es) ;; *) echo "unknown language: $SET_LANG (use en, pt or es)" >&2; exit 2;; esac

STAMP="$(date +%Y-%m-%d_%H%M%S)"
PROBLEMS=0
step() { echo "==> $*"; }
ok()   { echo "   ok: $*"; }
bad()  { echo "   MISSING: $*"; PROBLEMS=$((PROBLEMS + 1)); }
die()  { echo "ERROR: $*" >&2; exit 1; }

sha() { sha256sum "$1" | cut -d' ' -f1; }
current_lang() { cat "$LANG_FILE" 2>/dev/null || echo "en (default)"; }

# Sets VENV_PYTHON to a Python that kokoro-onnx accepts ($VENV_PY_SPEC): the
# system python3 when it fits, else python3.13..python3.10 in PATH, else one
# uv already has. Empty when none is found (uv can still download one).
find_venv_python() {
  VENV_PYTHON=""
  local c p
  for c in python3 python3.13 python3.12 python3.11 python3.10; do
    p="$(command -v "$c" 2>/dev/null)" || continue
    if "$p" -c "$VENV_PY_CHECK" 2>/dev/null; then VENV_PYTHON="$p"; return; fi
  done
  if command -v uv >/dev/null; then
    p="$(uv python find --no-python-downloads "$VENV_PY_SPEC" 2>/dev/null)" || p=""
    if [ -n "$p" ] && "$p" -c "$VENV_PY_CHECK" 2>/dev/null; then VENV_PYTHON="$p"; fi
  fi
  return 0
}

# ------------------------------------------------------------ prerequisites
check_prereqs() {
  step "System prerequisites"
  [ "$(uname -s)" = Linux ] || die "Linux only (uses PulseAudio/PipeWire through paplay)."
  local missing=() optional=()
  if python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then
    ok "python3 $(python3 -c 'import platform; print(platform.python_version())')"
  else
    missing+=("python3 (3.8 or newer)")
  fi
  for c in paplay pactl; do
    command -v "$c" >/dev/null && ok "$c" || missing+=("$c (package pulseaudio-utils)")
  done
  if [ -z "$MODEL_FROM" ]; then
    command -v curl >/dev/null && ok "curl" || missing+=("curl")
  fi
  find_venv_python
  if command -v uv >/dev/null; then
    ok "uv $(uv --version | cut -d' ' -f2)"
    if [ -n "$VENV_PYTHON" ]; then
      ok "Python for Kokoro: $VENV_PYTHON ($("$VENV_PYTHON" -c 'import platform; print(platform.python_version())'))"
    else
      ok "Python for Kokoro: none $VENV_PY_SPEC found; uv will download one"
    fi
  elif [ -n "$VENV_PYTHON" ] && "$VENV_PYTHON" -m venv --help >/dev/null 2>&1 \
       && "$VENV_PYTHON" -c 'import ensurepip' 2>/dev/null; then
    ok "Python for Kokoro: $VENV_PYTHON -m venv (uv not found; using venv + pip)"
  elif [ -n "$VENV_PYTHON" ]; then
    missing+=("uv, or the venv module for $VENV_PYTHON (package python3-venv)")
  else
    missing+=("uv, or Python $VENV_PY_SPEC with venv (kokoro-onnx needs it)")
  fi
  command -v xinput >/dev/null && ok "xinput" \
    || optional+=("xinput (package xinput): without it Esc / Ctrl+D do not skip or silence audio")
  python3 -c 'import ctypes.util, sys; sys.exit(not ctypes.util.find_library("X11"))' 2>/dev/null && ok "libX11" \
    || optional+=("libX11 (package libx11-6): without it the global shortcuts (Super+Shift+V / Super+Shift+M) do not work")
  for o in "${optional[@]}"; do echo "   optional, missing: $o"; done
  if [ ${#missing[@]} -gt 0 ]; then
    for m in "${missing[@]}"; do echo "   MISSING: $m"; done
    [ "$MODE" = install ] && die "install the items above and run again (system packages are not installed by this script)."
    PROBLEMS=$((PROBLEMS + ${#missing[@]}))
  fi
}

# ------------------------------------------------------------ old claude-voz installation
has_legacy() { [ -f "$LEGACY_DIR/kokoro_daemon.py" ] || [ -f "$HOME/.claude/hooks/claude-voz-hook.py" ]; }

migrate_legacy() {
  has_legacy || return 0
  step "Migrating the old claude-voz installation to Claude Voice"
  local p old new f
  [ -f "$HOME/.claude/hooks/claude-voz-hook.py" ] && python3 "$HOME/.claude/hooks/claude-voz-hook.py" --quit 2>/dev/null || true
  for p in "${LEGACY_SETTINGS[@]}"; do  # personal settings keep their content
    old="$HOME/.claude/${p%%:*}"; new="$HOME/.claude/${p##*:}"
    if [ -e "$old" ] && [ ! -e "$new" ]; then mv "$old" "$new"; echo "   moved: $old -> $new"; fi
  done
  if [ -e "$HOOKS_DIR/claude-voz.log" ] && [ ! -e "$HOOKS_DIR/claude-voice.log" ]; then
    mv "$HOOKS_DIR/claude-voz.log" "$HOOKS_DIR/claude-voice.log"; echo "   moved: the log"
  fi
  mkdir -p "$KOKORO_DIR"
  for f in "${!SHA256[@]}"; do  # the model is 340 MB: move it instead of downloading again
    if [ -f "$LEGACY_DIR/$f" ] && [ ! -f "$KOKORO_DIR/$f" ]; then
      mv "$LEGACY_DIR/$f" "$KOKORO_DIR/$f"; echo "   moved: $f -> $KOKORO_DIR"
    fi
  done
  rm -f "$BIN/claude-vozes" "$HOME/.claude/hooks/claude-voz-hook.py"
  [ -L "$BIN/claude-voz" ] || rm -f "$BIN/claude-voz"   # becomes a link to claude-voice
  if [ -f "$LEGACY_DIR/kokoro_daemon.py" ]; then  # only files this Voice created there
    rm -rf "$LEGACY_DIR/venv" "$LEGACY_DIR/__pycache__" "$LEGACY_DIR/kokoro_daemon.py" \
           "$LEGACY_DIR/kokoro_say.py" "$LEGACY_DIR/kokoro_sounds.py" "$LEGACY_DIR/claude_voz_i18n.py"
    rmdir "$LEGACY_DIR" 2>/dev/null && echo "   removed: $LEGACY_DIR" || echo "   cleaned: $LEGACY_DIR (other files kept)"
  fi
  rm -f "$HOME/.cache/claude-voz.sock" "$HOME/.cache/claude-voz.lock" "$HOME/.cache/claude-voz-previa"
  echo "   old programs removed"
}

# ------------------------------------------------------------ programs
# Programs are versioned in this skill's Git (files/), so they are overwritten
# without backup. Changes made straight in the home are lost: run collect.sh
# first if something there must be kept.
CHANGED=0
put() {  # put SOURCE DEST MODE
  local src="$1" dst="$2" mode="$3"
  mkdir -p "$(dirname "$dst")"
  if [ -e "$dst" ] && cmp -s "$src" "$dst"; then
    chmod "$mode" "$dst"; echo "   same: $dst"; return
  fi
  local verb=installed
  [ -e "$dst" ] && verb=updated
  install -m "$mode" "$src" "$dst"
  CHANGED=1
  echo "   $verb: $dst"
}

install_programs() {
  step "Voice programs"
  local p name dst mode l
  for p in "${PROGRAMS[@]}"; do
    IFS='|' read -r name dst mode <<<"$p"
    put "$FILES/$name" "$dst" "$mode"
  done
  for name in "$FILES"/locales/*.json; do  # one file per language
    put "$name" "$KOKORO_DIR/locales/$(basename "$name")" 644
  done
  for name in "$KOKORO_DIR"/locales/*.json; do  # languages removed from the skill
    [ -e "$name" ] && [ ! -e "$FILES/locales/$(basename "$name")" ] && { rm -f "$name"; CHANGED=1; echo "   removed: $name"; }
  done
  for l in "${LINKS[@]}"; do
    if [ "$(readlink "$BIN/$l" 2>/dev/null)" != claude-voice ]; then
      rm -f "$BIN/$l"; ln -s claude-voice "$BIN/$l"; echo "   link: $BIN/$l -> claude-voice"
    else
      echo "   same: $BIN/$l"
    fi
  done
  if [ -n "$SET_LANG" ]; then
    echo "$SET_LANG" > "$LANG_FILE"; echo "   language: $SET_LANG ($LANG_FILE)"
  else
    echo "   language kept: $(current_lang)"
  fi
}

restart_daemon() {  # the background process keeps the old code in memory
  if [ "$CHANGED" -eq 1 ] && [ -S "$HOME/.cache/claude-voice.sock" ]; then
    python3 "$HOOKS_DIR/claude-voice-hook.py" --quit || true
    echo "   background process restarted (it comes back with the new code on the next speech)"
  fi
  restart_keys
}

KEYS_LOCK="$HOME/.cache/claude-voice-keys.lock"
stop_keys() {  # the shortcut watcher: its pid is in the lock file it holds
  local pid
  pid="$(cat "$KEYS_LOCK" 2>/dev/null || true)"
  if [ -n "$pid" ] && grep -qs claude_voice_keys "/proc/$pid/cmdline"; then kill "$pid" 2>/dev/null || true; fi
}
restart_keys() {  # it starts with the desktop session, so start it now too
  [ -n "${DISPLAY:-}" ] || { echo "   shortcuts: no graphical session here; they start with the first Claude Code message"; return 0; }
  if [ "$CHANGED" -eq 1 ]; then stop_keys; sleep 0.3; fi
  # Cinnamon: registers them as custom shortcuts of the desktop; other X11: starts the watcher
  python3 "$KOKORO_DIR/claude_voice_keys.py" --apply && sleep 0.3 \
    && echo "   shortcuts: $(python3 "$KOKORO_DIR/claude_voice_keys.py" --check | tr '\n' ' ')" || true
}

check_programs() {
  step "Voice programs"
  local p name dst mode l
  for p in "${PROGRAMS[@]}"; do
    IFS='|' read -r name dst mode <<<"$p"
    if [ ! -e "$dst" ]; then bad "$dst"
    elif cmp -s "$FILES/$name" "$dst"; then ok "$dst"
    else echo "   DIFFERENT from the skill: $dst (install overwrites it with the Git version; collect.sh does the opposite)"
    fi
  done
  for name in "$FILES"/locales/*.json; do
    dst="$KOKORO_DIR/locales/$(basename "$name")"
    if [ ! -e "$dst" ]; then bad "$dst"
    elif cmp -s "$name" "$dst"; then ok "$dst"
    else echo "   DIFFERENT from the skill: $dst"
    fi
  done
  if [ -e "$KOKORO_DIR/claude_voice_i18n.py" ]; then
    python3 "$KOKORO_DIR/claude_voice_i18n.py" --check >/dev/null && ok "translations complete" \
      || bad "translations (run: python3 $KOKORO_DIR/claude_voice_i18n.py --check)"
  fi
  for l in "${LINKS[@]}"; do
    [ "$(readlink "$BIN/$l" 2>/dev/null)" = claude-voice ] && ok "$BIN/$l" || bad "$BIN/$l (link to claude-voice)"
  done
  ok "language: $(current_lang)"
  [ -e "$HOME/.claude/claude-voice-off" ] && echo "   state: OFF (claude-voice on turns it on)" || true
}

# ------------------------------------------------------------ Kokoro
install_venv() {
  step "Kokoro Python environment (kokoro-onnx $KOKORO_ONNX_VERSION)"
  if [ -x "$PY" ] && "$PY" -c "import kokoro_onnx, importlib.metadata as m; \
      assert m.version('kokoro-onnx') == '$KOKORO_ONNX_VERSION'" 2>/dev/null; then
    echo "   same: $VENV"; return
  fi
  mkdir -p "$KOKORO_DIR"
  if command -v uv >/dev/null; then
    [ -x "$PY" ] || uv venv -q --python "${VENV_PYTHON:-$VENV_PY_SPEC}" "$VENV"
    uv pip install -q --python "$PY" "kokoro-onnx==$KOKORO_ONNX_VERSION"
  else
    [ -x "$PY" ] || "$VENV_PYTHON" -m venv "$VENV"
    "$PY" -m pip install -q "kokoro-onnx==$KOKORO_ONNX_VERSION"
  fi
  echo "   installed: $VENV"
}

install_model() {
  step "Kokoro model and voices (~340 MB)"
  local f dst
  mkdir -p "$KOKORO_DIR"
  for f in "${!SHA256[@]}"; do
    dst="$KOKORO_DIR/$f"
    if [ -f "$dst" ] && [ "$(sha "$dst")" = "${SHA256[$f]}" ]; then echo "   same: $dst"; continue; fi
    if [ -n "$MODEL_FROM" ]; then
      cp "$MODEL_FROM/$f" "$dst.part"
    else
      echo "   downloading $f ..."
      curl -fL --retry 3 --progress-bar -o "$dst.part" "$MODEL_URL/$f"
    fi
    [ "$(sha "$dst.part")" = "${SHA256[$f]}" ] || { rm -f "$dst.part"; die "wrong hash for $f (corrupted download or different file)."; }
    mv "$dst.part" "$dst"
    echo "   installed: $dst"
  done
}

check_kokoro() {
  step "Kokoro"
  if [ -x "$PY" ] && "$PY" -c "import kokoro_onnx" 2>/dev/null; then ok "$VENV"; else bad "$VENV (kokoro-onnx)"; fi
  local f dst
  for f in "${!SHA256[@]}"; do
    dst="$KOKORO_DIR/$f"
    if [ ! -f "$dst" ]; then bad "$dst"
    elif [ "$(sha "$dst")" = "${SHA256[$f]}" ]; then ok "$dst"
    else bad "$dst (different hash)"
    fi
  done
}

synth_test() {  # synthesize a short audio without playing it: model + venv work
  step "Synthesis test (silent)"
  local bytes
  bytes="$(echo "Voice test." | "$PY" "$KOKORO_DIR/claude_voice_say.py" 2>/dev/null | wc -c)"
  if [ "${bytes:-0}" -gt 10000 ]; then ok "produced $bytes bytes of audio"; else bad "synthesis produced no audio"; fi
}

# ------------------------------------------------------------ PATH
check_path() {
  case ":$PATH:" in
    *":$BIN:"*) ok "$BIN is in PATH";;
    *) echo "   WARNING: $BIN is not in PATH; the hooks work, but the claude-voice command does not."
       echo "            Add to ~/.bashrc:  export PATH=\"\$HOME/.local/bin:\$PATH\"";;
  esac
}

# ------------------------------------------------------------ run
case "$MODE" in
  check)
    check_prereqs
    has_legacy && bad "old claude-voz installation (installing migrates it to Claude Voice)"
    check_programs
    check_kokoro
    step "Claude Code"
    $CONFIGURE settings-check || PROBLEMS=$((PROBLEMS + 1))
    $CONFIGURE claudemd-check || PROBLEMS=$((PROBLEMS + 1))
    check_path
    if [ "$PROBLEMS" -eq 0 ]; then synth_test; fi
    echo
    if [ "$PROBLEMS" -eq 0 ]; then echo "Voice installed and complete."; else echo "Voice incomplete: $PROBLEMS item(s) missing."; exit 1; fi
    ;;
  install)
    check_prereqs
    migrate_legacy
    install_programs
    install_venv
    install_model
    step "Claude Code (hooks and CLAUDE.md)"
    $CONFIGURE settings-add
    $CONFIGURE claudemd-add
    check_path
    synth_test
    [ "$PROBLEMS" -eq 0 ] || die "installation finished, but the synthesis test failed."
    restart_daemon
    if [ "$SPEAK" -eq 1 ]; then
      step "Audio test"
      msg="$(python3 -c "import sys; sys.path.insert(0, '$KOKORO_DIR'); import claude_voice_i18n as i; print(i.t('installed'))")"
      python3 "$HOOKS_DIR/claude-voice-hook.py" --say "$msg"
      echo "   playing \"$msg\" on the sound card"
    fi
    echo
    echo "Voice installed (language: $(current_lang)). It applies to Claude Code sessions opened from now on."
    [ -e "$HOME/.claude/claude-voice-off" ] && echo "It is OFF (file claude-voice-off); use: claude-voice on" || true
    ;;
  uninstall)
    step "Stopping the background process"
    [ -e "$HOOKS_DIR/claude-voice-hook.py" ] && python3 "$HOOKS_DIR/claude-voice-hook.py" --quit || true
    # before the files go: takes the shortcuts out of the desktop settings (Cinnamon)
    [ -e "$KOKORO_DIR/claude_voice_keys.py" ] && python3 "$KOKORO_DIR/claude_voice_keys.py" --remove || true
    stop_keys
    step "Claude Code (hooks and CLAUDE.md)"
    $CONFIGURE settings-remove
    $CONFIGURE claudemd-remove
    step "Files"
    for p in "${PROGRAMS[@]}"; do
      IFS='|' read -r name dst mode <<<"$p"
      if [ -e "$dst" ]; then rm -f "$dst"; echo "   removed: $dst"; fi
    done
    for l in "${LINKS[@]}"; do
      if [ -L "$BIN/$l" ]; then rm -f "$BIN/$l"; echo "   removed: $BIN/$l"; fi
    done
    rm -rf "$VENV" "$KOKORO_DIR/locales" "$KOKORO_DIR/__pycache__" "$HOOKS_DIR/__pycache__"
    for f in "${!SHA256[@]}"; do rm -f "$KOKORO_DIR/$f"; done
    echo "   removed: $VENV and the model in $KOKORO_DIR"
    echo
    echo "Voice uninstalled. Kept: settings in ~/.claude/claude-voice-* , the log and .bak-* files."
    ;;
esac
