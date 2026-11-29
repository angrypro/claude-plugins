# youtube-transcript

Paste a YouTube link and ask Claude to transcribe, summarize, quote, translate or
take notes on it. The skill downloads the video's captions locally with
[yt-dlp](https://github.com/yt-dlp/yt-dlp) and turns them into clean text in
paragraphs: no account, no API key, nothing sent to third-party services.

- Auto captions repeat each line two or three times; the text keeps each line once
- Picks the best track: manual captions, then auto captions of the original audio,
  then YouTube's dubbed audio track, then YouTube's machine translation (and says
  which one it used)
- Plain text by default; `.srt` subtitles (or raw `.vtt`, `.json` metadata) on request
- Works in any language ("transcreve esse vídeo", "resume este vídeo do YouTube",
  "transcribe this video", "gera a legenda .srt")
- Saves to your project's `output/transcripts/`, named
  `YYYY-MM-DD_HHMMSS_<video id>_<lang>.txt`

## Dependencies

| Software | Needed for | Installed by |
|---|---|---|
| Python 3 | running the scripts | you (system package) |
| `yt-dlp` (recent) | downloading the captions | the skill, **after asking your permission** |
| `pipx`, `uv` or Python's `venv` module (one of them) | installing `yt-dlp` without sudo | you (system package) |

`ffmpeg` is not needed. Linux and macOS.

**First run:** when the skill finds no `yt-dlp`, or one older than 90 days, Claude
asks your permission before installing or updating it. With your yes it runs the
skill's `scripts/install.sh`, which puts `yt-dlp` in your home with pipx, uv or a
private venv in `~/.local/share/youtube-transcript/`. It never uses `sudo`, installs
no system packages and never overwrites a `yt-dlp` it did not install. Review the
script before saying yes. In a non-interactive run nothing is installed: Claude
reports what is missing.

If Python, pipx or venv is missing, install one of them yourself: on Ubuntu/Debian
`sudo apt install pipx` (or `python3-venv`); on macOS `brew install pipx`.

## Install

```
/plugin marketplace add angrypro/claude-plugins
/plugin install youtube-transcript@angrypro-plugins
```

Then paste a YouTube link in any session and ask for what you want.

## Use

Just ask Claude. The script can also be run by hand:

```
python3 skills/youtube-transcript/scripts/youtube_transcript.py URL [--lang pt] [--formats txt,srt]
python3 skills/youtube-transcript/scripts/youtube_transcript.py URL --list
python3 skills/youtube-transcript/scripts/youtube_transcript.py --check
bash skills/youtube-transcript/scripts/install.sh [--check | --uninstall]
```

Videos without any captions would need speech-to-text (e.g. Whisper), which this
plugin does not do.

## Author and feedback

André Felipe Silveira Avelar — version 1.0.1. License: MIT (see `skills/youtube-transcript/LICENSE`).

Bugs, questions or change requests: [open an issue](https://github.com/angrypro/claude-plugins/issues).
