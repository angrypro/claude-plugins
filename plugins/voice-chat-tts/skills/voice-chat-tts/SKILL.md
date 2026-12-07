---
name: voice-chat-tts
description: 'Install, update, repair or uninstall Claude Voice (answers read aloud with local Kokoro TTS, en/pt/es, plus processing music) and change its code. Use for "install the voice", "the voice is not working", "instale a voz", "atualiza a voz", "instala la voz", or when the claude-voice command is missing. Not for on/off, voice, speed, language or sound: that is the claude-voice command.'
license: MIT
metadata:
  author: André Felipe Silveira Avelar
  version: "1.8"
  repository: "https://github.com/angrypro/claude-plugins"
  issues: "https://github.com/angrypro/claude-plugins/issues"
---

# Claude Voice

Claude Voice reads Claude Code answers out loud while Claude works and plays a soft
"processing" tune while there is nothing to say. It lives entirely in the user's
home, outside this repository, so on a new machine nothing works until the
installer runs. This skill keeps a copy of everything in `files/` and
`scripts/install.sh` puts each piece in place.

## Languages

It speaks **English** (default), **Portuguese** or **Spanish**. The user
language sets the speech accent, the default voice (`af_heart`, `pf_dora`,
`ef_dora`) and the messages of the `claude-voice` command. Commands are accepted in
all three languages and under three names: `claude-voice`, `claude-voz` and
`claude-audio` are the same program; `claude-voice on`, `claude-voz ligar` and
`claude-audio activar` do the same thing.

Pick the language from the conversation: if the user writes in Portuguese, install
with `--lang pt`; in Spanish, `--lang es`; otherwise English. If they already have a
language set, the installer keeps it unless `--lang` is given. Later changes:
`claude-voice lang pt`. Talk to the user in their language even though this file is
in English.

Each language is one JSON file in `files/locales/` (`en.json`, `pt.json`,
`es.json`): Kokoro language code, default voice, the names users type for the
language, command words, messages, help text and the voice presets of
`claude-voices`. English is the reference; a missing message falls back to it.
To add a language, copy `en.json` to `<code>.json`, translate it, set its Kokoro
code and voices, and check it:
```bash
python3 files/claude_voice_i18n.py --check
```
It lists missing or extra keys and messages whose `{placeholders}` differ from
English. Then add the language's phrases to the table in
`files/claude-md-section.md` and run the installer. Kokoro v1.0 also has voices for
French, Italian, Hindi, Japanese and Mandarin.

## Keys

While audio plays, Esc skips it (hold 1 s to silence everything) and Ctrl+D silences
the rest of the answer. In any window, Super+Shift+V turns the Voice on/off and
Super+Shift+M the processing sound, saying the new state out loud, and Super+Shift+R
plays the last audio again; `claude-voice keys`
shows, changes or disables them. On Cinnamon the installer registers them as
custom shortcuts of the desktop (and `--uninstall` takes them out); on other X11
desktops `files/claude_voice_keys.py` grabs the keys itself. They do not work on
pure Wayland or without a display.

## What the installer does

| Piece | Destination |
|---|---|
| `claude-voice` (+ links `claude-voz`, `claude-audio`), `claude-voices` | `~/.local/bin/` |
| `claude-voice-hook.py` (Claude Code hook) | `~/.claude/hooks/` |
| `claude_voice_daemon.py`, `claude_voice_say.py`, `claude_voice_sounds.py`, `claude_voice_keys.py`, `claude_voice_i18n.py`, `locales/*.json`, `REFERENCE.md` | `~/.local/share/claude-voice/` |
| venv with `kokoro-onnx` (pinned version) | `~/.local/share/claude-voice/venv` |
| model `kokoro-v1.0.onnx` + `voices-v1.0.bin` (~340 MB, hash-checked) | `~/.local/share/claude-voice/` |
| hooks `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`, `Notification` | `~/.claude/settings.json` |
| user language (only with `--lang`) | `~/.claude/claude-voice-lang` |
| on Cinnamon: three custom keyboard shortcuts ("Claude Voice: ...") | desktop settings (dconf) |
| short "Claude Voice" section between markers (points to `REFERENCE.md`) | `~/.claude/CLAUDE.md` |

**Upgrading from the old name.** Before version 1.0 the Voice was installed as
`claude-voz` (engine in `~/.local/share/kokoro`, settings `~/.claude/claude-voz-*`).
The installer detects that installation and migrates it: it moves the model instead
of downloading it again, renames the personal settings, swaps the hook in
`settings.json`, updates the CLAUDE.md section and removes the old programs. Only
files the old Voice created are touched.

**Context cost.** The CLAUDE.md section and the hook's per-message note are loaded in
every session, so they are kept to a few lines. Commands, files and behaviour are
documented in `files/REFERENCE.md` (installed next to the engine) and `claude-voice
help`, read only when needed. Keep it that way when changing the Voice.

It is idempotent: what is already right stays the same. Programs are overwritten
without backup, because the version that counts is the one in Git (`files/`).
`settings.json` and `CLAUDE.md` hold other content, so they get a
`NAME.bak-YYYY-MM-DD_HHMMSS` backup before changing, and the rest of them is kept.
If a program changed, the background process is stopped so it comes back with the
new code on the next speech, and the shortcut watcher is restarted. Personal settings (voice, language, sound list) are
never overwritten.

## Steps

Run the commands from this skill's folder (the one that holds this SKILL.md: `.claude/skills/voice-chat-tts/`
in a project, or the plugin's `skills/voice-chat-tts/` when installed as a plugin).

1. **Check the state** (changes nothing):
   ```bash
   bash scripts/install.sh --check
   ```
   If it says "Voice installed and complete" and nothing needs updating, say so and stop.

2. **System prerequisites.** `--check` lists what is missing. The installer does not
   install system packages; if something is missing, stop and tell the user what to
   install. On Ubuntu/Debian:
   - `paplay`/`pactl`: `sudo apt install pulseaudio-utils`
   - `xinput` (optional, for Esc / Ctrl+D): `sudo apt install xinput`
   - `libX11` (optional, for the global shortcuts; present on any X11 desktop)
   - `python3` 3.8 or newer (runs the hook and the commands)
   - `uv` (preferred) or `sudo apt install python3-venv`. The Kokoro venv needs
     Python 3.10-3.13 (kokoro-onnx); the installer looks for `python3`, then
     `python3.13`..`python3.10`, then a Python uv already has. With uv, if none
     is found, uv downloads one, so an older system `python3` (e.g. 3.8 on
     Ubuntu 20.04 / Mint 20) is fine.
   - `curl`, to download the model

3. **Install** (with the language picked above):
   ```bash
   bash scripts/install.sh --lang pt
   ```
   Downloading the model takes a few minutes; use a long timeout (10 min). If another
   machine has the Voice, the model can be copied from there with `--model-from DIR`
   (the folder with `kokoro-v1.0.onnx` and `voices-v1.0.bin`). At the end it runs a
   silent synthesis test and says "Voice installed." on the sound card, in the user
   language. In a session without audio (server, CI), use `--no-speak`.

4. **Check again** with `--check` and report the result.

5. **Say when it applies:** the hooks apply to Claude Code sessions opened after the
   installation. The current session may not be read out loud. If `~/.local/bin` is
   not in PATH, the installer warns; pass the warning on.

## Uninstall

Only on an explicit request, because it deletes files outside the repository:
```bash
bash scripts/install.sh --uninstall
```
Removes programs, links, hooks, the CLAUDE.md section, the venv and the model. Keeps
the settings (`~/.claude/claude-voice-*`), the log and the backups.

## Changing the Voice (Git wins)

The source of the Voice is this skill's `files/`. To fix a bug, change a key, a
sound, a message or the CLAUDE.md text:

1. Edit the file in `files/` (`claude-md-section.md` is the CLAUDE.md section; keep
   the markers; texts of each language are in `locales/<code>.json`).
2. Apply it to the home: `bash scripts/install.sh --no-speak`. It copies only what
   changed and restarts the background process.
3. Check with `bash scripts/install.sh --check` and, if possible, in the log
   (`claude-voice log 30`).
4. Show the `git diff`; commit and push only if the user asks.

On another machine, after `git pull`, the same `install.sh` applies the change.

If someone changed the home copy directly and wants to keep it, the reverse is
`bash scripts/collect.sh` (copies home -> `files/`). So if `--check` reports
"DIFFERENT from the skill", find out which side is newer before installing:
installing overwrites the home copy without backup.

## Common problems

- **Wrong model hash**: corrupted download; run again. If it persists, the file on
  GitHub changed: check
  https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0 and only
  update the hashes in `install.sh` with the user's approval.
- **Installed but silent**: see `claude-voice status` and `claude-voice log 30`. If
  `~/.claude/claude-voice-off` exists, the Voice is off (`claude-voice on`).
- **Wrong accent**: the voice does not match the language (`claude-voice status` warns);
  `claude-voice voice default` uses the default voice of the language.
- **Audio on the wrong device**: players use `pick_sink()` (claude_voice_i18n.py): the default
  sink when it is a real device (`alsa_output.*`, `bluez_sink.*`), else the first sound card;
  virtual sinks (NoMachine, null, `snd_aloop`) are skipped.

## Final answer

In the user's language: what was installed or was already right, the language set,
what is missing (prerequisites, PATH) and that it applies to the next sessions. The
details of each file are in the script output; do not repeat the whole list.

## Author and feedback

André Felipe Silveira Avelar (https://github.com/angrypro/claude-plugins). Bugs, questions and change requests: open an issue at
https://github.com/angrypro/claude-plugins/issues.
