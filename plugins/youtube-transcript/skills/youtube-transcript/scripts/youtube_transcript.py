#!/usr/bin/env python3
"""Download a YouTube video's captions with yt-dlp and save clean text + SRT.

Usage:
  youtube_transcript.py URL [--lang CODE] [--out DIR] [--formats txt,srt,vtt,json]
  youtube_transcript.py URL --list          show the caption tracks the video has
  youtube_transcript.py --check             show which yt-dlp is used (install it with install.sh)

Track choice (first one available):
  1. manual captions in the wanted language
  2. auto captions in the video's original language ("<lang>-orig" or "<lang>"),
     or of YouTube's auto-dubbed audio in the wanted language ("<lang>-orig")
  3. YouTube's auto-translation into the wanted language
The wanted language defaults to the video's original language.

Auto captions repeat each line two or three times (rolling captions); the
text and SRT written here keep each line once. No ffmpeg needed: the script
downloads WebVTT and converts it itself.

By default only the text is written: what was said, in paragraphs, without
timestamps. Subtitle files are for showing captions somewhere and are written
only when asked for with --formats.

Output files (lowercase, date-time first, never overwriting; <out> defaults to
<project>/output/transcripts, where <project> is the project that holds
.claude/skills/, or the current folder when the skill runs from a plugin):
  <out>/YYYY-MM-DD_HHMMSS_<video id>_<lang>.txt   header + plain text in paragraphs (default)
  <out>/YYYY-MM-DD_HHMMSS_<video id>_<lang>.srt   clean subtitles with timestamps (--formats srt)
  <out>/YYYY-MM-DD_HHMMSS_<video id>_<lang>.vtt   the raw WebVTT from YouTube (--formats vtt)
  <out>/YYYY-MM-DD_HHMMSS_<video id>_<lang>.json  title, channel, url, track used (--formats json)
The last line printed is the path of the .txt file when it is written.
"""
import argparse
import datetime
import glob
import html
import json
import os
import re
import subprocess
import sys
import tempfile

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _workspace():
    """The project the transcript belongs to.

    A project skill lives in <project>/.claude/skills/<skill>: use that project.
    Installed as a plugin, the skill sits in Claude's plugin cache, so use the
    current folder (the user's project, where Claude runs the command)."""
    skills = os.path.dirname(SKILL_ROOT)
    dot_claude = os.path.dirname(skills)
    if os.path.basename(skills) == "skills" and os.path.basename(dot_claude) == ".claude":
        return os.path.dirname(dot_claude)
    return os.getcwd()


DEFAULT_OUT = os.path.join(_workspace(), "output", "transcripts")
MAX_AGE_DAYS = 90  # older yt-dlp builds tend to break on YouTube changes


def die(msg, code=1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


PRIVATE_VENV = os.path.expanduser("~/.local/share/youtube-transcript/venv")
INSTALL_HINT = f"run: bash {os.path.join(SKILL_ROOT, 'scripts', 'install.sh')}"


def ytdlp_version(path):
    try:
        return subprocess.run([path, "--version"], capture_output=True, text=True,
                              timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def version_key(version):
    try:
        return tuple(int(x) for x in version.split("."))
    except ValueError:
        return ()


def ytdlp_candidates():
    """Every yt-dlp found: pipx/uv/pip in ~/.local/bin, the private venv made by
    install.sh, and the ones in PATH (a distro package is often too old)."""
    found = [os.path.expanduser("~/.local/bin/yt-dlp"),
             os.path.join(PRIVATE_VENV, "bin", "yt-dlp")]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        found.append(os.path.join(d, "yt-dlp"))
    seen, result = set(), []
    for path in found:
        if not os.access(path, os.X_OK):
            continue
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        result.append(path)
    return result


def ytdlp_path():
    """(path, version) of the newest yt-dlp found, or (None, '')."""
    best, best_version = None, ""
    for path in ytdlp_candidates():
        version = ytdlp_version(path)
        if version and (best is None or version_key(version) > version_key(best_version)):
            best, best_version = path, version
    return best, best_version


def version_age(version):
    try:
        return (datetime.date.today() - datetime.date(*map(int, version.split(".")[:3]))).days
    except (ValueError, TypeError):
        return None


def require_ytdlp():
    path, version = ytdlp_path()
    if not path:
        die(f"yt-dlp is not installed; {INSTALL_HINT}", 3)
    age = version_age(version)
    if age is not None and age > MAX_AGE_DAYS:
        print(f"WARNING: yt-dlp {version} is {age} days old; if the download fails, update it: "
              f"{INSTALL_HINT}", file=sys.stderr)
    return path, version


def check():
    """Report the yt-dlp that would be used. Exit 0 if ready, 1 if missing or old."""
    path, version = ytdlp_path()
    if not path:
        print(f"yt-dlp: MISSING ({INSTALL_HINT})")
        return 1
    age = version_age(version)
    others = [p for p in ytdlp_candidates() if os.path.realpath(p) != os.path.realpath(path)]
    print(f"yt-dlp: {path} (version {version}"
          + (f", {age} days old)" if age is not None else ")"))
    for p in others:
        print(f"  also found, not used: {p} (version {ytdlp_version(p) or '?'})")
    if age is not None and age > MAX_AGE_DAYS:
        print(f"yt-dlp: OLD, older than {MAX_AGE_DAYS} days ({INSTALL_HINT})")
        return 1
    print("yt-dlp: OK")
    return 0


def run_ytdlp(ytdlp, args):
    p = subprocess.run([ytdlp, "--no-warnings", *args], capture_output=True, text=True)
    if p.returncode != 0:
        err = (p.stderr or p.stdout).strip().splitlines()
        die("yt-dlp failed: " + (err[-1] if err else f"exit code {p.returncode}") +
            "\nIf it says 'HTTP Error 400' or 'Precondition check failed', update yt-dlp: "
            + INSTALL_HINT, 4)
    return p.stdout


def base_lang(code):
    return (code or "").split("-")[0].lower()


def choose_track(info, wanted):
    """(track code, kind) or None. kind: manual | auto | auto-translated."""
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    manual = {k: v for k, v in manual.items() if k != "live_chat"}
    original = base_lang(info.get("language")) or next(
        (base_lang(k[:-5]) for k in auto if k.endswith("-orig")), "")
    wanted = base_lang(wanted) or original
    if not wanted:  # no language asked and YouTube does not say the original one
        return (next(iter(manual)), "manual") if len(manual) == 1 else None

    for code in manual:  # 1. manual, exact language first, then any variant (pt-BR...)
        if code.lower() == wanted:
            return code, "manual"
    for code in manual:
        if base_lang(code) == wanted:
            return code, "manual"
    if wanted == original or not original:  # 2. auto in the original language
        for code in (f"{wanted}-orig", wanted):
            if code in auto:
                return code, "auto"
    elif f"{wanted}-orig" in auto:  # 2b. auto captions of YouTube's dubbed audio track
        return f"{wanted}-orig", "auto-dubbed"
    for code in auto:  # 3. YouTube's translation into the wanted language
        if base_lang(code) == wanted and not code.endswith("-orig"):
            return code, "auto-translated"
    return None


def parse_vtt(text):
    """[(start_seconds, end_seconds, [lines])] from WebVTT, tags removed."""
    def secs(ts):
        parts = ts.replace(",", ".").split(":")
        parts = [0] * (3 - len(parts)) + parts
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])

    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            if "-->" in line:
                start, end = [s.strip().split(" ")[0] for s in line.split("-->")]
                body = []
                for raw in lines[i + 1:]:
                    clean = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
                    if clean:
                        body.append(clean)
                cues.append((secs(start), secs(end), body))
                break
    return cues


def unique_lines(cues):
    """Each caption line once, with the time it first appeared (rolling auto captions repeat)."""
    out, last = [], None
    for start, end, body in cues:
        for line in body:
            if line != last:
                out.append([start, end, line])
                last = line
    # A line stays on screen at least until the next one starts, and up to 2 s, but
    # not past the line after next (rolling captions show two lines at a time).
    for i in range(len(out)):
        nxt = out[i + 1][0] if i + 1 < len(out) else out[i][1]
        after = out[i + 2][0] if i + 2 < len(out) else max(out[i][1], nxt, out[i][0] + 2.0)
        out[i][1] = max(nxt, min(out[i][0] + 2.0, after))
    return out


def srt_time(s):
    ms = int(round(s * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{sec:02},{ms:03}"


def to_srt(lines):
    return "\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n"
                     for i, (a, b, t) in enumerate(lines, 1))


def to_paragraphs(lines, pause=2.0, size=700):
    """Plain text: a new paragraph after a pause or when it gets long."""
    paras, cur, prev_end = [], [], None
    for start, end, text in lines:
        if cur and ((prev_end is not None and start - prev_end >= pause) or
                    sum(len(x) + 1 for x in cur) >= size):
            paras.append(" ".join(cur))
            cur = []
        cur.append(text)
        prev_end = end
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras)


def main():
    ap = argparse.ArgumentParser(description="YouTube captions -> clean text and SRT (yt-dlp)")
    ap.add_argument("url", nargs="?")
    ap.add_argument("--lang", help="wanted language (pt, en, es...); default: the video's original")
    ap.add_argument("--out", default=DEFAULT_OUT, help=f"output folder (default {DEFAULT_OUT})")
    ap.add_argument("--formats", default="txt", help="any of txt,srt,vtt,json (default: txt only)")
    ap.add_argument("--list", action="store_true", help="only list the caption tracks")
    ap.add_argument("--check", action="store_true",
                    help="only report which yt-dlp would be used (exit 1 if missing or old)")
    a = ap.parse_args()
    if a.check:
        sys.exit(check())
    if not a.url:
        ap.error("the video URL is required")

    ytdlp, version = require_ytdlp()
    info = json.loads(run_ytdlp(ytdlp, ["-J", "--skip-download", "--ignore-no-formats-error", a.url]))
    vid = info.get("id") or "video"

    if a.list:
        print(f"{info.get('title')} ({vid}), original language: {info.get('language') or '?'}")
        manual = sorted(k for k in (info.get("subtitles") or {}) if k != "live_chat")
        auto = info.get("automatic_captions") or {}
        print("manual:", ", ".join(manual) or "none")
        print("auto (original):", ", ".join(sorted(k for k in auto if k.endswith("-orig"))) or "none")
        print(f"auto-translated: {len([k for k in auto if not k.endswith('-orig')])} languages")
        return

    track = choose_track(info, a.lang)
    if not track:
        has_any = any(k != "live_chat" for k in (info.get("subtitles") or {})) or \
            bool(info.get("automatic_captions"))
        if not info.get("title") or not info.get("duration"):
            die(f"the video {vid} looks unavailable (removed, private or a wrong link).", 5)
        if not has_any:
            die(f"'{info.get('title')}' has no captions at all. It would need speech-to-text "
                "(e.g. Whisper), which is not set up here.", 5)
        if not a.lang:
            tracks = ", ".join(k for k in (info.get("subtitles") or {}) if k != "live_chat")
            die("YouTube does not say this video's original language; pick one with --lang"
                + (f" (manual captions: {tracks})" if tracks else "") + ". See --list.", 5)
        die(f"no captions for language '{a.lang}' in this video. See the tracks with --list.", 5)
    code, kind = track
    lang = base_lang(code)

    with tempfile.TemporaryDirectory() as tmp:
        run_ytdlp(ytdlp, ["--skip-download", "--ignore-no-formats-error",
                          "--write-subs" if kind == "manual" else "--write-auto-subs",
                          "--sub-langs", code, "--sub-format", "vtt",
                          "-o", os.path.join(tmp, "sub.%(ext)s"), a.url])
        files = glob.glob(os.path.join(tmp, "*.vtt"))
        if not files:
            die("yt-dlp finished but wrote no subtitle file", 6)
        vtt = open(files[0], encoding="utf-8").read()

    lines = unique_lines(parse_vtt(vtt))
    if not lines:
        die("the caption track is empty", 7)

    os.makedirs(a.out, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    stem = os.path.join(a.out, f"{stamp}_{vid}_{lang}".lower())
    formats = {f.strip() for f in a.formats.split(",") if f.strip()}
    meta = {
        "title": info.get("title"), "channel": info.get("channel") or info.get("uploader"),
        "url": info.get("webpage_url") or a.url, "video_id": vid,
        "upload_date": info.get("upload_date"), "duration_s": info.get("duration"),
        "original_language": info.get("language"), "track": code, "kind": kind,
        "lines": len(lines), "yt_dlp": version,
    }
    written = []  # subtitle/metadata files first, the text last (it is the main result)
    if "srt" in formats:
        open(stem + ".srt", "w", encoding="utf-8").write(to_srt(lines))
        written.append(stem + ".srt")
    if "vtt" in formats:
        open(stem + ".vtt", "w", encoding="utf-8").write(vtt)
        written.append(stem + ".vtt")
    if "json" in formats:
        with open(stem + ".json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        written.append(stem + ".json")
    if "txt" in formats:
        header = (f"Title: {meta['title']}\nChannel: {meta['channel']}\nURL: {meta['url']}\n"
                  f"Captions: {code} ({kind})\n\n")
        open(stem + ".txt", "w", encoding="utf-8").write(header + to_paragraphs(lines) + "\n")
        written.append(stem + ".txt")

    words = sum(len(t.split()) for _, _, t in lines)
    print(f"{meta['title']} | {meta['channel']} | captions {code} ({kind}) | {words} words")
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
