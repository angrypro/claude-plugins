"""Languages of Claude Voice: user language, Kokoro settings and UI text.

Every language is one JSON file in locales/ next to this module (en.json,
pt.json, es.json...). Adding a language = adding a file; nothing else in the
code changes. Each file has:
  language     code, name, Kokoro language code, default voice, voice-name
               prefixes, and the names users may type for the language
  commands     command words in that language (words of every language are
               accepted, whatever the user language is)
  subcommands  words used inside "sound" / "voice" (add, remove, vol, default)
  messages     UI text, by key ({placeholders} are filled by t())
  help         the help text, one list item per line
  voices       voice presets offered by claude-voices

English (en.json) is the reference: a missing message falls back to it.
Check for missing or extra keys:  python3 claude_voice_i18n.py --check

Standard library only: imported by the CLI (system python3), by the background
process and by the sound/voice tools (Kokoro venv). The user language lives in
~/.claude/claude-voice-lang; without the file the language is English.
"""
import glob
import json
import os
import sys

HOME = os.path.expanduser("~")
LANG_FILE = f"{HOME}/.claude/claude-voice-lang"
LOCALES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")
DEFAULT_LANG = "en"


def _load():
    locales = {}
    for path in sorted(glob.glob(os.path.join(LOCALES_DIR, "*.json"))):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        locales[data["language"]["code"]] = data
    if DEFAULT_LANG not in locales:
        raise SystemExit(f"claude-voice: {LOCALES_DIR}/{DEFAULT_LANG}.json is missing")
    return locales


LOCALES = _load()
EN = LOCALES[DEFAULT_LANG]

# Views kept for the rest of the code
LANGS = {code: {"kokoro": d["language"]["kokoro"], "voice": d["language"]["default_voice"],
                "prefixes": d["language"]["voice_prefixes"], "name": d["language"]["name"]}
         for code, d in LOCALES.items()}
LANG_ALIASES = {alias.lower(): code for code, d in LOCALES.items()
                for alias in d["language"]["aliases"] + [code]}


def _merge(section):
    """Words of every language for each canonical key (e.g. "on": ["on", "ligar", ...])."""
    merged = {}
    for d in [EN] + [d for c, d in LOCALES.items() if c != DEFAULT_LANG]:
        for key, words in d.get(section, {}).items():
            merged.setdefault(key, [])
            merged[key] += [w for w in words if w not in merged[key]]
    return merged


COMMANDS = _merge("commands")
SUBWORDS = {**_merge("subcommands"), "on": COMMANDS["on"], "off": COMMANDS["off"]}


def lang():
    try:
        with open(LANG_FILE) as f:
            code = LANG_ALIASES.get(f.read().strip().lower())
    except OSError:
        code = None
    return code if code in LOCALES else DEFAULT_LANG


def set_lang(code):
    with open(LANG_FILE, "w") as f:
        f.write(code + "\n")


def kokoro_lang():
    return LANGS[lang()]["kokoro"]


def default_voice():
    return LANGS[lang()]["voice"]


def voices():
    """Voice presets of the user language: {name: Kokoro spec}."""
    return LOCALES[lang()].get("voices") or EN.get("voices", {})


def voice_matches_lang(spec):
    """True if every voice in the spec (e.g. "pm_alex:0.8+pf_dora:0.2 cut=12") fits the language."""
    names = [p.split(":")[0].strip() for p in spec.split()[0].split("+")] if spec.strip() else []
    return all(n[:1] in LANGS[lang()]["prefixes"] for n in names)


def t(key, **kw):
    """Message in the user language (falls back to English)."""
    text = LOCALES[lang()]["messages"].get(key)
    if text is None:
        text = EN["messages"][key]
    return text.format(**kw)


def help_text(cmd):
    lines = LOCALES[lang()].get("help") or EN["help"]
    return "\n".join(lines).format(cmd=cmd)


def canon(word, table=COMMANDS):
    w = (word or "").lower()
    for key, words in table.items():
        if w in words:
            return key
    return None


def check():
    """Compare every locale with en.json; return the number of problems."""
    problems = 0
    for code, d in sorted(LOCALES.items()):
        for section in ("language", "commands", "subcommands", "messages"):
            ref, cur = set(EN.get(section, {})), set(d.get(section, {}))
            for k in sorted(ref - cur):
                print(f"{code}.json: missing {section}.{k}")
                problems += 1
            for k in sorted(cur - ref):
                print(f"{code}.json: extra {section}.{k} (not in en.json)")
                problems += 1
        for k, v in d.get("messages", {}).items():
            ref = EN["messages"].get(k, "")
            want = sorted(set(_fields(ref)))
            got = sorted(set(_fields(v)))
            if want != got:
                print(f"{code}.json: messages.{k} uses {got}, en.json uses {want}")
                problems += 1
        for key in ("help", "voices"):
            if not d.get(key):
                print(f"{code}.json: missing {key}")
                problems += 1
    print(f"{len(LOCALES)} languages ({', '.join(sorted(LOCALES))}), "
          f"{problems} problem(s)")
    return problems


def _fields(text):
    import string
    return [f for _, f, _, _ in string.Formatter().parse(text) if f]


# ------------------------------------------------------------ audio output
# Shared by every player (daemon, sound preview, claude-voices): this module
# is the one they all import with plain python3 (no numpy).
_REAL_SINK = ("alsa_output.", "bluez_sink.", "bluez_output.")
_VIRTUAL_SINK = ("snd_aloop",)  # ALSA loopback: an alsa_output that nobody hears


def _is_real_sink(name):
    return name.startswith(_REAL_SINK) and not any(v in name for v in _VIRTUAL_SINK)


def pick_sink():
    """The sink to play on: the default one (e.g. a Bluetooth headset) when it
    is a real device; otherwise the first sound card. Virtual devices
    (NoMachine's nx_voice_out, null sinks, the ALSA loopback) are skipped.
    None = let PulseAudio decide."""
    import subprocess
    env = dict(os.environ, LC_ALL="C")  # pactl labels are translated otherwise
    try:
        sinks = [line.split("\t")[1] for line in subprocess.run(
            ["pactl", "list", "short", "sinks"], capture_output=True, text=True,
            timeout=3, env=env).stdout.splitlines() if "\t" in line]
        info = subprocess.run(["pactl", "info"], capture_output=True, text=True,
                              timeout=3, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    default = next((line.split(":", 1)[1].strip() for line in info.splitlines()
                    if line.startswith("Default Sink:")), "")
    if default in sinks and _is_real_sink(default):
        return default
    for name in sinks:
        if name.startswith("alsa_output.") and _is_real_sink(name):
            return name
    return next((n for n in sinks if n.startswith("alsa_output.")), None)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.exit(1 if check() else 0)
    print(__doc__)
