#!/usr/bin/env python3
"""Read Claude Code answers out loud (Kokoro voice).

Sends the texts to the Kokoro background process
(~/.local/share/claude-voice/claude_voice_daemon.py), which keeps the model loaded,
speaks everything in a queue (no overlap) and exits by itself after 10 min without speech.

Modes:
  (no arguments)    PreToolUse / PostToolUse / Stop hooks: notify the background
                    process, which follows the session transcript and speaks each
                    new text block as soon as it is written (without repeating).
  --stop            clear the queue and go silent; with UserPromptSubmit hook data,
                    also start following the new answer.
  --skip            skip only the current audio (same as a quick Esc).
  --say "text"      speak any text (tests).
  --status          show the state of the background process.
  --quit            shut down the background process.

While speaking: a quick Esc skips the current audio; holding Esc for 1 s or Ctrl+D cancels the whole queue.

Turn off temporarily:  touch ~/.claude/claude-voice-off
Turn on again:         rm ~/.claude/claude-voice-off
Change the voice:      echo "pm_alex cut=12 speed=1.3" > ~/.claude/claude-voice-config
"""
import datetime
import json
import os
import socket
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
OFF_FLAG = f"{HOME}/.claude/claude-voice-off"
LOG = f"{HOME}/.claude/hooks/claude-voice.log"
KOKORO_DIR = f"{HOME}/.local/share/claude-voice"
SOCK = f"{HOME}/.cache/claude-voice.sock"


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- daemon
def send(msg, wait_reply=False, start=True):
    data = json.dumps(msg).encode() + b"\n"
    for attempt in range(40):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(3)
            s.connect(SOCK)
            s.sendall(data)
            reply = s.recv(65536) if wait_reply else b""
            s.close()
            return reply.decode()
        except OSError:
            if not start:
                return None
            if attempt == 0:
                subprocess.Popen([f"{KOKORO_DIR}/venv/bin/python",
                                  f"{KOKORO_DIR}/claude_voice_daemon.py"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            time.sleep(0.1)
    log("could not reach the background process")
    return None


def say(text):
    if text.strip():
        send({"cmd": "say", "text": text})


# ---------------------------------------------------------------- hooks
def hook(data):
    """Notify the background process; it follows the transcript and speaks the new blocks."""
    event = data.get("hook_event_name", "?")
    msg = {"session": data.get("session_id", "no-session"),
           "turn": data.get("prompt_id") or "?",
           "transcript": data.get("transcript_path") or ""}
    if event == "Stop":
        msg.update(cmd="end", last=data.get("last_assistant_message"))
    else:  # UserPromptSubmit, PreToolUse, PostToolUse
        msg["cmd"] = "turn"
        if event == "UserPromptSubmit":
            # start of the answer: the background process only speaks what is written
            # to the transcript from now on (avoids repeating the previous answer)
            msg["fresh"] = True
    send(msg)
    if event != "PreToolUse" and event != "PostToolUse":
        log(f"{event}: background process notified")


def daemon_status():
    try:
        return json.loads(send({"cmd": "status"}, wait_reply=True, start=False) or "{}")
    except ValueError:
        return {}


def tell_session(before, me=None):
    """UserPromptSubmit: tell the Claude session that the Voice is on.

    The text goes in additionalContext, which Claude Code adds to the model's
    context (the user does not see it). Without it the session does not know it is read aloud.
    """
    sys.path.insert(0, KOKORO_DIR)
    try:
        import claude_voice_i18n as i18n
        lang = i18n.lang()
    except ImportError:
        lang = "?"
    # Kept short on purpose: it is added to the context on every message.
    ctx = f"[Voice on: your answers are read aloud as you write, language {lang}.]"
    playing = before.get("session") if before.get("busy") else None
    queued = set(before.get("queued_sessions") or [])
    if playing:
        queued.add(playing)
    if me in queued:  # only worth saying when it happened
        ctx += " The user cut off the reading of your previous answer; they may not have heard the end."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                             "additionalContext": ctx}}))


def main():
    args = sys.argv[1:]
    if args[:1] == ["--stop"]:
        data = None
        if not sys.stdin.isatty():
            try:
                data = json.load(sys.stdin)
            except ValueError:
                data = None
        session = data.get("session_id") if isinstance(data, dict) else None
        before = daemon_status()
        if session:
            # UserPromptSubmit: a new message silences only its own session; audios
            # of other sessions (playing or queued) go on
            send({"cmd": "stop", "reason": "new message", "session": session}, start=False)
        else:  # claude-voice stop / off: everything
            send({"cmd": "stop", "reason": "command"}, start=False)
        if session and not os.path.exists(OFF_FLAG):
            hook(data)  # start following the new answer right away
            tell_session(before, session)
        return
    if args[:1] == ["--skip"]:
        send({"cmd": "skip"}, start=False)
        return
    if args[:1] == ["--status"]:
        print(send({"cmd": "status"}, wait_reply=True, start=False)
              or "background process is not running")
        return
    if args[:1] == ["--quit"]:
        send({"cmd": "quit"}, start=False)
        return
    if args[:1] == ["--say"]:
        say(" ".join(args[1:]))
        return

    if os.path.exists(OFF_FLAG):
        return
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    hook(data)


if __name__ == "__main__":
    main()
