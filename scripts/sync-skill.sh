#!/usr/bin/env bash
# Copy a skill into its plugin and set the plugin version from the skill.
#
# Usage: scripts/sync-skill.sh PLUGIN SKILL_DIR
#   PLUGIN     plugin folder name under plugins/ (e.g. voice-chat-tts)
#   SKILL_DIR  the skill folder that holds SKILL.md (its source of truth),
#              e.g. ~/angry/angry-ai/.claude/skills/voice-chat-tts
#
# The skill is copied to plugins/PLUGIN/skills/<skill name>/ (files that no
# longer exist in the source are removed), and plugins/PLUGIN/.claude-plugin/
# plugin.json gets "version" from the skill's metadata.version ("1.3" -> "1.3.0").
# The plugin is then validated in strict mode. Nothing is committed.
set -euo pipefail

PLUGIN="${1:?usage: sync-skill.sh PLUGIN SKILL_DIR}"
SRC="${2:?usage: sync-skill.sh PLUGIN SKILL_DIR}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_DIR="$ROOT/plugins/$PLUGIN"
MANIFEST="$PLUGIN_DIR/.claude-plugin/plugin.json"

[ -f "$SRC/SKILL.md" ] || { echo "no SKILL.md in $SRC" >&2; exit 1; }
[ -f "$MANIFEST" ] || { echo "no plugin manifest: $MANIFEST" >&2; exit 1; }

read -r NAME VERSION < <(python3 - "$SRC/SKILL.md" <<'EOF'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
front = text.split("---", 2)[1]
name = re.search(r"^name:\s*(\S+)", front, re.M).group(1)
m = re.search(r"^\s+version:\s*\"?([0-9][0-9.]*)\"?", front, re.M)
version = m.group(1) if m else ""
parts = version.split(".") if version else []
print(name, ".".join((parts + ["0", "0"])[:3]) if parts else "")
EOF
)

DEST="$PLUGIN_DIR/skills/$NAME"
mkdir -p "$DEST"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude '*.bak-*' "$SRC/" "$DEST/"
echo "copied: $SRC -> plugins/$PLUGIN/skills/$NAME"

if [ -n "$VERSION" ]; then
  python3 - "$MANIFEST" "$VERSION" <<'EOF'
import json, sys
path, version = sys.argv[1], sys.argv[2]
data = json.load(open(path, encoding="utf-8"))
old = data.get("version")
data["version"] = version
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write("\n")
print(f"version: {old} -> {version}" if old != version else f"version: {version} (unchanged)")
EOF
fi

claude plugin validate --strict "$PLUGIN_DIR"
