# angrypro Claude Code plugins

A [Claude Code](https://code.claude.com) plugin marketplace by André Felipe Silveira Avelar.

## Install

Add the marketplace once:

```
/plugin marketplace add angrypro/claude-plugins
```

Then install any plugin from it:

```
/plugin install voice-chat-tts@angrypro-plugins
```

The same works from a terminal with `claude plugin marketplace add angrypro/claude-plugins`
and `claude plugin install voice-chat-tts@angrypro-plugins`. Get new versions with
`claude plugin update voice-chat-tts@angrypro-plugins`.

## Plugins

| Plugin | What it does |
|---|---|
| [voice-chat-tts](plugins/voice-chat-tts) | Reads Claude Code answers out loud with local Kokoro TTS (English, Portuguese, Spanish), with soft processing music while Claude works. Linux. |
| [youtube-transcript](plugins/youtube-transcript) | Turns what is said in a YouTube video into clean text from its captions, locally with yt-dlp; subtitles on request. Needs Python 3 and yt-dlp, which it asks permission to install on first use. Linux, macOS. |

## For the maintainer

Each plugin's skill is developed elsewhere and copied here per release:

```bash
scripts/sync-skill.sh PLUGIN ~/angry/angry-ai/.claude/skills/PLUGIN   # e.g. voice-chat-tts, youtube-transcript
git add -A && git commit -m "chore(marketplace): sync PLUGIN X.Y.Z" && git push
```

`sync-skill.sh` copies the skill, sets the plugin version from the skill's
`metadata.version` and validates the plugin in strict mode. Users only receive an
update when that version changes.

## Feedback

Bugs, questions or requests for any plugin: [open an issue](https://github.com/angrypro/claude-plugins/issues).

## License

MIT. Copyright (c) 2026 André Felipe Silveira Avelar. See [LICENSE](LICENSE).
