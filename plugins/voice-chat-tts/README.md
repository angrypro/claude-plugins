# voice-chat-tts

Claude Code reads its answers out loud while it works, with a local text-to-speech
engine ([Kokoro](https://github.com/thewh1teagle/kokoro-onnx)). While Claude is busy
and has nothing to say, a soft "processing" tune plays and fades out before speech.

- English (default), Portuguese or Spanish: speech accent, default voice and messages
- Everything runs on your machine; no audio or text leaves it
- One command, three names: `claude-voice`, `claude-voz`, `claude-audio`; subcommands
  in the three languages (`on`, `ligar`, `activar`...)
- Esc skips the current audio (hold it to silence everything); Ctrl+D (VS Code voice
  dictation) silences it at once
- Global shortcuts, in any window: Super+Shift+V turns the Voice on/off and
  Super+Shift+M the processing tune, saying the new state out loud; Super+Shift+R
  stops everything and plays the last audio again; change or disable them with
  `claude-voice keys` (X11 only)
- Several sessions share one queue; a new message silences only its own session, and
  when another session's answer plays right after, a short chime and "Session <name>"
  mark the switch
- When Claude stops to wait for you (permission prompt, question, plan approval), the
  processing tune stops and a chime plus "Attention needed in session: <name>" tell you
  it is your turn
- Plays on your default output, so it follows a Bluetooth headset
- Rotating processing tunes, volume and on/off configurable (`claude-voice sound`)
- Small context cost: about 160 tokens per session

## Requirements

- Linux with PulseAudio or PipeWire (`paplay`, `pactl`: package `pulseaudio-utils`)
- Python 3.8+ as `python3`, and `uv` (preferred) or Python 3.10–3.13 with `python3-venv`
  (the Kokoro environment needs 3.10–3.13; with `uv`, it is downloaded if missing)
- `curl` (downloads the ~340 MB model once)
- Optional: `xinput`, for the Esc / Ctrl+D keys
- Optional: an X11 desktop (`libX11`), for the global shortcuts; on Cinnamon they are
  registered as the desktop's own custom shortcuts

## Install

```
/plugin marketplace add angrypro/claude-plugins
/plugin install voice-chat-tts@angrypro-plugins
```

Installing the plugin only makes the skill available. Then ask Claude, in any
session: **"install the voice"** (or "instale a voz" / "instala la voz"). It runs
the skill's `scripts/install.sh`, which sets the Voice up in your home. Open a new
session afterwards: the hooks apply to sessions started after the installation.

## What the installer changes on your machine

Review `skills/voice-chat-tts/scripts/install.sh` before running it. It writes:

| Where | What |
|---|---|
| `~/.local/bin/` | `claude-voice` (+ links `claude-voz`, `claude-audio`) and `claude-voices` |
| `~/.claude/hooks/claude-voice-hook.py` | the hook that follows each answer |
| `~/.claude/settings.json` | 5 hooks (`UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`, `Notification`); other settings are kept, a backup is saved first |
| `~/.claude/CLAUDE.md` | a 5-line section between markers; the rest of the file is kept, a backup is saved first |
| `~/.local/share/claude-voice/` | background process, Python venv with `kokoro-onnx`, model and voices (hash-checked) |
| `~/.claude/claude-voice-*` | your settings (language, voice, sound list), only when you change them |
| Cinnamon keyboard settings (Cinnamon only) | three custom shortcuts named "Claude Voice: ..."; removed on uninstall |

It installs no system packages and never runs with `sudo`. To remove everything:
ask Claude to **"uninstall the voice"** (it runs `install.sh --uninstall`), then
`/plugin uninstall voice-chat-tts@angrypro-plugins`.

## Use

```
claude-voice on | off          claude-voice status
claude-voice lang pt           claude-voice voice default
claude-voice sound off         claude-voice sounds        (preview the tunes)
claude-voice keys               claude-voice keys voice super+f9
claude-voice repeat             (the last audio again)
claude-voice help
```

Or just ask Claude ("turn off the voice", "speak faster", "desliga a musiquinha").

## Author and feedback

André Felipe Silveira Avelar — version 1.8.0. License: MIT (see `skills/voice-chat-tts/LICENSE`).

Bugs, questions or change requests: [open an issue](https://github.com/angrypro/claude-plugins/issues).
