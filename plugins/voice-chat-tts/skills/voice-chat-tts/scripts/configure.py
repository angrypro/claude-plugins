#!/usr/bin/env python3
"""Register / remove the Voice in ~/.claude/settings.json and ~/.claude/CLAUDE.md.

Usage: configure.py ACTION
  settings-add      add the 4 Voice hooks (other hooks are kept)
  settings-remove   remove only the Voice hooks
  settings-check    exit 0 if the 4 hooks are registered
  claudemd-add      write/update the Voice section between its markers
  claudemd-remove   remove the Voice section
  claudemd-check    exit 0 if the section exists
  claudemd-extract  print the current section (with markers), to update the skill

Before changing a file, a copy NAME.bak-YYYY-MM-DD_HHMMSS is saved next to it.
"""
import json
import os
import re
import shutil
import sys
import time

HOME = os.path.expanduser("~")
SETTINGS = os.path.join(HOME, ".claude", "settings.json")
CLAUDE_MD = os.path.join(HOME, ".claude", "CLAUDE.md")
SECTION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files",
                       "claude-md-section.md")

MARK = "claude-voice-hook.py"
LEGACY_MARK = "claude-voz-hook.py"   # hook name before the rename to Claude Voice
HOOK = "python3 ~/.claude/hooks/claude-voice-hook.py"
HOOKS = {
    "UserPromptSubmit": (f"{HOOK} --stop", 5),
    "PreToolUse": (HOOK, 10),
    "PostToolUse": (HOOK, 10),
    "Stop": (HOOK, 10),
    "Notification": (HOOK, 10),  # permission prompt: attention sound
}
START = "<!-- claude-voice:start"
END = "<!-- claude-voice:end -->"
MARKERS = ((START, END), ("<!-- claude-voz:start", "<!-- claude-voz:end -->"))  # new, legacy
# old section, written by hand before the markers existed
OLD_HEADINGS = ("# Voz (claude-voz)", "# Voice (claude-voz)", "# Claude Voice")


def backup(path):
    if os.path.exists(path):
        dst = f"{path}.bak-{time.strftime('%Y-%m-%d_%H%M%S')}"
        shutil.copy2(path, dst)
        print(f"   backup: {dst}")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


# ------------------------------------------------------------ settings.json
def load_settings():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as e:
        sys.exit(f"ERROR: {SETTINGS} is not valid JSON ({e}); fix it by hand first.")


def has_hook(groups):
    return any(MARK in (h.get("command") or "")
               for g in groups or [] for h in g.get("hooks", []))


def strip_hooks(hooks, marks):
    """Remove hook entries whose command contains one of the marks. True if changed."""
    changed = False
    for ev in list(hooks):
        groups = []
        for g in hooks[ev]:
            kept = [h for h in g.get("hooks", [])
                    if not any(m in (h.get("command") or "") for m in marks)]
            changed |= len(kept) != len(g.get("hooks", []))
            if kept:
                groups.append({**g, "hooks": kept})
        if groups:
            hooks[ev] = groups
        else:
            del hooks[ev]
    return changed


def settings_add():
    data = load_settings()
    hooks = data.setdefault("hooks", {})
    legacy = strip_hooks(hooks, (LEGACY_MARK,))
    missing = [ev for ev in HOOKS if not has_hook(hooks.get(ev))]
    if not missing and not legacy:
        print(f"   same: {SETTINGS} (hooks already registered)")
        return
    for ev in missing:
        cmd, timeout = HOOKS[ev]
        hooks.setdefault(ev, []).append(
            {"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]})
    backup(SETTINGS)
    write(SETTINGS, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    if legacy:
        print(f"   old claude-voz hooks removed from {SETTINGS}")
    print(f"   hooks added to {SETTINGS}: {', '.join(missing)}")


def settings_remove():
    data = load_settings()
    hooks = data.get("hooks") or {}
    if not strip_hooks(hooks, (MARK, LEGACY_MARK)):
        print(f"   nothing to remove in {SETTINGS}")
        return
    if not hooks:
        data.pop("hooks", None)
    backup(SETTINGS)
    write(SETTINGS, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"   Voice hooks removed from {SETTINGS}")


def settings_check():
    hooks = load_settings().get("hooks") or {}
    missing = [ev for ev in HOOKS if not has_hook(hooks.get(ev))]
    if missing:
        print(f"   missing hooks: {', '.join(missing)}")
        return 1
    print(f"   hooks: ok ({len(HOOKS)} events)")
    return 0


# ------------------------------------------------------------ CLAUDE.md
def read_md():
    try:
        with open(CLAUDE_MD) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def join(*parts):
    """Join Markdown pieces with one blank line between them."""
    parts = [p.strip("\n") for p in parts if p.strip()]
    return "\n\n".join(parts) + "\n" if parts else ""


def find_section(text):
    """(start, end) of the Voice section in the text, or None."""
    for start, end in MARKERS:
        s = text.find(start)
        if s >= 0:
            e = text.find(end, s)
            if e >= 0:
                return s, e + len(end)
    m = re.search(r"^(" + "|".join(map(re.escape, OLD_HEADINGS)) + r").*$", text, flags=re.M)
    if m:  # no markers: from the heading to the next level-1 heading or the end
        nxt = re.search(r"^# ", text[m.end():], flags=re.M)
        return m.start(), (m.end() + nxt.start()) if nxt else len(text)
    return None


def claudemd_add():
    with open(SECTION) as f:
        section = f.read().strip() + "\n"
    text = read_md()
    span = find_section(text)
    s, e = span or (len(text), len(text))
    new = join(text[:s], section, text[e:])
    if new == text:
        print(f"   same: {CLAUDE_MD} (Voice section)")
        return
    backup(CLAUDE_MD)
    write(CLAUDE_MD, new)
    print(f"   Voice section {'updated' if span else 'added'} in {CLAUDE_MD}")


def claudemd_remove():
    text = read_md()
    span = find_section(text)
    if not span:
        print(f"   nothing to remove in {CLAUDE_MD}")
        return
    s, e = span
    backup(CLAUDE_MD)
    write(CLAUDE_MD, join(text[:s], text[e:]))
    print(f"   Voice section removed from {CLAUDE_MD}")


def claudemd_check():
    text = read_md()
    span = find_section(text)
    if not span:
        print("   CLAUDE.md: Voice section missing")
        return 1
    marked = START in text
    print("   CLAUDE.md: ok" + ("" if marked else " (old section, no markers)"))
    return 0


def claudemd_extract():
    text = read_md()
    span = find_section(text)
    if not span:
        sys.exit(f"ERROR: Voice section not found in {CLAUDE_MD}")
    s, e = span
    body = text[s:e].strip()
    if not body.startswith(START):  # old section: add the markers
        body = (f"{START} (managed by the voice-chat-tts skill; do not edit between the "
                f"markers) -->\n{body}\n{END}")
    print(body)


ACTIONS = {
    "settings-add": settings_add, "settings-remove": settings_remove,
    "settings-check": settings_check, "claudemd-add": claudemd_add,
    "claudemd-remove": claudemd_remove, "claudemd-check": claudemd_check,
    "claudemd-extract": claudemd_extract,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ACTIONS:
        sys.exit(__doc__)
    sys.exit(ACTIONS[sys.argv[1]]() or 0)
