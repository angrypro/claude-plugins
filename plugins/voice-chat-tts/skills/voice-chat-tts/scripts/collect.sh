#!/usr/bin/env bash
# Update the copy of the Voice kept in this skill (files/) with the version
# installed in the home. Use it after changing the Voice directly in the home,
# to carry the change to other machines through Git. It does not commit: it
# only shows what changed. Personal settings (voice, language, sound list)
# are not collected: they stay in each user's home.
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FILES="$SKILL_DIR/files"

copy() {  # copy SOURCE NAME
  [ -e "$1" ] || { echo "   missing: $1 (skill copy kept)"; return; }
  if cmp -s "$1" "$FILES/$2"; then echo "   same: $2"; else cp -p "$1" "$FILES/$2"; echo "   updated: $2"; fi
}

copy "$HOME/.local/bin/claude-voice"                claude-voice
copy "$HOME/.local/bin/claude-voices"               claude-voices
copy "$HOME/.claude/hooks/claude-voice-hook.py"       claude-voice-hook.py
copy "$HOME/.local/share/claude-voice/claude_voice_i18n.py" claude_voice_i18n.py
copy "$HOME/.local/share/claude-voice/claude_voice_daemon.py"   claude_voice_daemon.py
copy "$HOME/.local/share/claude-voice/claude_voice_say.py"      claude_voice_say.py
copy "$HOME/.local/share/claude-voice/claude_voice_sounds.py"   claude_voice_sounds.py
copy "$HOME/.local/share/claude-voice/claude_voice_keys.py"     claude_voice_keys.py
copy "$HOME/.local/share/claude-voice/REFERENCE.md"             REFERENCE.md
for f in "$HOME"/.local/share/claude-voice/locales/*.json; do
  [ -e "$f" ] && copy "$f" "locales/$(basename "$f")"
done

tmp="$(mktemp)"
if python3 "$SKILL_DIR/scripts/configure.py" claudemd-extract >"$tmp"; then
  copy "$tmp" claude-md-section.md
  chmod 644 "$FILES/claude-md-section.md"
fi
rm -f "$tmp"

echo
echo "Done. Review with: git -C \"$SKILL_DIR\" diff -- files/"
