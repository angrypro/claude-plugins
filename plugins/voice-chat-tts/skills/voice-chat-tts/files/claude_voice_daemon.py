"""Kokoro background process: keeps the model loaded and speaks a queue of texts.

Listens on a Unix socket (~/.cache/claude-voice.sock), one JSON message per connection:
  {"cmd": "say", "text": "...", "voice": "pm_alex cut=12 ..."}  -> goes into the queue
  {"cmd": "stop"}                                                -> clears the queue and goes silent
  {"cmd": "stop", "session": "..."}                              -> new message: silences only that session
  {"cmd": "skip"}                                                -> skips only the current audio
  {"cmd": "repeat", "text": "...", "session": "..."}             -> clears the queue and speaks only this
  {"cmd": "status"}                                              -> replies with the state
  {"cmd": "quit"}                                                -> shuts the process down
  {"cmd": "turn", "session", "turn", "transcript"}  -> follows the transcript of this answer
                     and speaks each new text block as soon as it is written
  {"cmd": "end",  "session", "turn", "transcript", "last"}  -> end of the answer:
                     speaks what is left (or "last", if there is no transcript) and stops following
  {"cmd": "wait", "session", "turn", "transcript", "kind"}  -> Claude waits for the user
                     (permission, question, plan): no processing sound until the next
                     "turn"/"end", and the attention sound plays once

- Texts are spoken in order, one after the other (no overlap).
- While speaking, the Esc key (passive watcher via xinput):
    quick tap         -> skips only the current audio, the queue goes on;
    hold for 1 s      -> clears the whole queue and goes silent.
  And Ctrl+D (voice dictation shortcut) clears the whole queue, goes silent at once and
  speaks nothing more of the current answer (until the user's next message).
- "Processing" sound: while an answer is in progress and there is nothing
  to speak, softly plays the active sounds (claude_voice_sounds.py), switching sound
  every loop. List in ~/.claude/claude-voice-sound ("NAME,NAME vol=X"; default: all
  the tunes); off if ~/.claude/claude-voice-sound-off exists. Stops when speech
  starts, when the answer ends or is interrupted, on a held Esc, on Ctrl+D and
  when the Voice or the sound is turned off.
- Turning the Voice and the sound on/off with a key is not done here: the global
  shortcuts live in claude_voice_keys.py, which runs even while this process is down.
- After IDLE_SECONDS without receiving any text (nothing playing and no answer
  being followed), the process exits by itself. The next speech starts it again.
"""
import fcntl
import hashlib
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_voice_i18n as i18n  # noqa: E402

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
SOCK = f"{HOME}/.cache/claude-voice.sock"
LAST = f"{HOME}/.cache/claude-voice-last.json"  # last answer audio played (for "repeat")
LOCK = f"{HOME}/.cache/claude-voice.lock"
LOG = f"{HOME}/.claude/hooks/claude-voice.log"
IDLE_SECONDS = int(os.environ.get("CLAUDE_VOICE_IDLE", 10 * 60))  # 10 min
SR = 24000
ESC_KEYCODE = "9"
CTRL_KEYCODES = {"37", "105"}  # Control_L, Control_R
D_KEYCODE = "40"               # Ctrl+D (dictation in VS Code) silences the whole queue
VOICE_FILE = f"{HOME}/.claude/claude-voice-config"
OFF_FLAG = f"{HOME}/.claude/claude-voice-off"
SOUND_OFF_FLAG = f"{HOME}/.claude/claude-voice-sound-off"
PREVIEW_FLAG = f"{HOME}/.cache/claude-voice-preview"  # exists while the sound preview plays
AMBIENT_DELAY = 0.8          # seconds processing without speech before the sound starts
AMBIENT_FADE = 0.4            # sound fade-in (s)
AMBIENT_FADE_OUT = 0.8        # fade-out before speech starts or when the answer ends (s)
AMBIENT_FADE_QUICK = 0.25     # fade-out on held Esc / Ctrl+D: the user wants silence (s)
ALERT_REPEAT = 5.0            # one attention sound per wait (permission + question hooks)
AMBIENT_AHEAD = 0.25          # how far ahead of playback the sound is written (s)
AMBIENT_CHUNK = int(0.05 * SR) * 2  # bytes per write: 50 ms of s16le mono
MAX_CHARS = 3000              # per text block
POLL_SECONDS = 0.3            # how often the transcript is read
FOLLOW_EXPIRE = 10 * 60       # stop following after this long without a signal from the hooks
TRANSCRIPT_TAIL = 4_000_000   # on the 1st read, only the end of the transcript (bytes)
ESC_HOLD_SECONDS = 1.0   # holding Esc this long cancels the whole queue
SESSIONS_DIR = f"{HOME}/.claude/sessions"  # Claude Code: one <pid>.json per open session
SESSION_NAME_WORDS = 6        # session name spoken in the announcement: at most this many words


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [daemon] {msg}\n")
    except OSError:
        pass


def remember(text, session):
    """Keep the audio about to play, so "claude-voice repeat" can play it again.

    In a file, not in memory: this process exits when idle, and the user may ask
    for the repeat long after hearing it.
    """
    try:
        tmp = f"{LAST}.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"text": text, "session": session, "time": time.time()}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, LAST)
    except OSError:
        pass


# ================================================================ text
def clean(text):
    text = re.sub(r"```.*?```", i18n.t("code_omitted"), text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links -> text
    text = re.sub(r"https?://\S+", i18n.t("link"), text)
    text = re.sub(r"^\s*#+\s*", "", text, flags=re.M)        # headings
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)     # bullets
    text = re.sub(r"[*_~|>#]+", "", text)
    text = re.sub(r"\s*\n\s*", ". ", text)
    text = re.sub(r"([.!?:;])\s*\.(\s|$)", r"\1\2", text)    # duplicate periods
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit(" ", 1)[0] + i18n.t("cut")
    return text


def digest(text):
    return hashlib.sha1(text.strip().encode()).hexdigest()[:16]


def current_voice():
    try:
        with open(VOICE_FILE) as f:
            return f.read().strip() or i18n.default_voice()
    except OSError:
        return i18n.default_voice()


def session_name(session, transcript):
    """Name of a Claude Code session, as the user sees it.

    1. name the user gave (~/.claude/sessions/<pid>.json with nameSource "user");
    2. /rename in the transcript ("custom-title"), the last one;
    3. title Claude Code generated ("ai-title"), the last one;
    4. name Claude Code derived (sessions/<pid>.json, e.g. "angry-ai-c0").
    """
    derived = None
    try:
        for fn in os.listdir(SESSIONS_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(SESSIONS_DIR, fn)) as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            if d.get("sessionId") == session and d.get("name"):
                if d.get("nameSource") == "user":
                    return d["name"]
                derived = d["name"]
    except OSError:
        pass
    custom = ai = None
    try:
        with open(transcript, "rb") as f:
            for line in f:
                if b'"custom-title"' not in line and b'"ai-title"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "custom-title" and entry.get("customTitle"):
                    custom = entry["customTitle"]
                elif entry.get("type") == "ai-title" and entry.get("aiTitle"):
                    ai = entry["aiTitle"]
    except (OSError, TypeError):
        pass
    return custom or ai or derived


def attention_key(session):
    """Queue key of the spoken attention message of a session.

    Not the session itself: no "Session <name>." intro before it, and it can be
    dropped on its own when the user answers before it plays.
    """
    return f"attention:{session}"


def owner(key):
    """Session a queue key belongs to (the attention message counts as its session)."""
    if isinstance(key, str) and key.startswith("attention:"):
        return key[len("attention:"):]
    return key


def announcement(name):
    """ "Session <name>." in the user language, with a short name."""
    words = name.split()
    name = " ".join(words[:SESSION_NAME_WORDS])
    return i18n.t("session", name=name)


def is_interruption(entry):
    """Entry that Claude Code writes when the user interrupts the answer."""
    if entry.get("type") != "user" or entry.get("isSidechain"):
        return False
    content = (entry.get("message") or {}).get("content")
    texts = [content] if isinstance(content, str) else \
        [c.get("text", "") for c in content or [] if isinstance(c, dict)]
    return any(t.startswith("[Request interrupted by user") for t in texts)


def is_real_user_prompt(entry):
    if entry.get("type") != "user" or entry.get("isSidechain"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        has_text = any(isinstance(c, dict) and c.get("type") == "text" for c in content)
        has_result = any(isinstance(c, dict) and c.get("type") == "tool_result"
                         for c in content)
        return has_text and not has_result
    return False


class Follower:
    """Follows the transcript (.jsonl) of a session during an answer."""

    def __init__(self, session, turn, path):
        self.session, self.turn, self.path = session, turn, path
        self.offset = None
        self.spoken = set()
        self.touched = time.time()
        self.muted = False  # Ctrl+D: speak nothing more of this answer
        self.interrupted = False  # user interrupted: the answer ended without a Stop hook
        self.no_ambient = False   # held Esc: no "processing" sound in this answer
        self.waiting = False      # stopped to wait for the user (permission, question)
        self.alerted = 0.0        # when the attention sound last played (no repeats)

    def _parse(self, raw, blocks):
        for line in raw.decode("utf-8", "replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if is_interruption(entry):
                self.interrupted = True
            if is_real_user_prompt(entry):
                blocks.clear()
                continue
            if entry.get("type") != "assistant" or entry.get("isSidechain"):
                continue
            for c in (entry.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text" \
                        and c.get("text", "").strip():
                    blocks.append(c["text"])

    def new_blocks(self):
        """Text blocks not spoken yet (reads only the new part of the file)."""
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        blocks = []
        with open(self.path, "rb") as f:
            if self.offset is None:  # 1st read: from the end of the file backwards
                start = max(0, size - TRANSCRIPT_TAIL)
                f.seek(start)
                raw = f.read()
                if start:
                    raw = raw.split(b"\n", 1)[-1]
                end = raw.rfind(b"\n") + 1
                self._parse(raw[:end], blocks)
                self.offset = size - (len(raw) - end)
            elif size > self.offset:
                f.seek(self.offset)
                raw = f.read()
                end = raw.rfind(b"\n") + 1
                self._parse(raw[:end], blocks)
                self.offset += end
        out = []
        for b in blocks:
            d = digest(b)
            if d not in self.spoken:
                self.spoken.add(d)
                out.append(b)
        return out


class SessionQueue:
    """Single audio queue, each item tagged with its source session.

    Arrival order, with one exception: when an audio ends, if there are still
    audios from the SAME session in the queue, they come before those of other
    sessions (the answer being played finishes before the next one starts).
    """

    def __init__(self):
        self.items = []              # [(session, text, spec)]
        self.cond = threading.Condition()

    def put(self, item):
        with self.cond:
            self.items.append(item)
            self.cond.notify()

    def put_front(self, item):
        with self.cond:
            self.items.insert(0, item)
            self.cond.notify()

    def get(self, timeout, prefer=None):
        with self.cond:
            if not self.items:
                self.cond.wait(timeout)
            if not self.items:
                raise queue.Empty
            idx = 0
            if prefer is not None:
                idx = next((i for i, it in enumerate(self.items) if it[0] == prefer), 0)
            return self.items.pop(idx)

    def remove_session(self, session):
        """Drop the queued audios of one session; returns how many."""
        with self.cond:
            before = len(self.items)
            self.items = [it for it in self.items if it[0] != session]
            return before - len(self.items)

    def get_nowait(self):
        with self.cond:
            if not self.items:
                raise queue.Empty
            return self.items.pop(0)

    def qsize(self):
        with self.cond:
            return len(self.items)

    def empty(self):
        return self.qsize() == 0

    def sessions(self):
        with self.cond:
            return [it[0] for it in self.items]


class AmbientPlayer:
    """One paplay playing the processing sound, with a volume that can fade out."""

    def __init__(self, proc):
        self.proc = proc
        self.fade_at = None          # monotonic time the fade-out started
        self.fade_len = AMBIENT_FADE_OUT
        self.done = threading.Event()  # set when the sound has finished (faded out)

    def gain(self):
        if self.fade_at is None:
            return 1.0
        return max(0.0, 1.0 - (time.monotonic() - self.fade_at) / self.fade_len)

    def fade(self, seconds):
        """Start fading out; if already fading, only ever speed it up."""
        seconds = max(seconds, 0.01)
        if self.fade_at is None:
            self.fade_at, self.fade_len = time.monotonic(), seconds
        elif seconds < self.fade_len * self.gain():
            g = self.gain()  # keep the current level, reach zero in `seconds`
            self.fade_len = seconds / g if g > 0 else 0.01
            self.fade_at = time.monotonic() - (1 - g) * self.fade_len


class Speaker:
    def __init__(self):
        self.q = SessionQueue()
        self.cur_session = None      # session of the audio playing (or of the last one played)
        self.gen = 0                 # changes on every "stop": discards what is in progress
        self.player = None
        self.busy = False
        self.last_activity = time.time()
        self.lock = threading.Lock()
        self.kokoro = None
        self.ready = threading.Event()
        self.watcher = None
        self.cur_item = 0            # number of the current audio
        self.skip_item = -1          # audio to be skipped (quick Esc)
        self.followers = {}          # session_id -> Follower
        self.transcripts = {}        # session_id -> transcript path (for the session name)
        self.cuts = {}               # session_id -> times stopped by a new message
        self.flock = threading.Lock()
        self.speaking = False        # synthesizing/playing speech right now
        self.amb = None              # paplay of the "processing" sound
        self.amb_cache = {}          # (name, volume) -> (loop with fade-in, loop)
        self.amb_last = None         # last sound played (the next one is different)
        self.fading = None           # AmbientPlayer fading out (speech waits for it)
        self.wlock = threading.Lock()

    # ------------------------------------------------------------ model
    def load(self):
        t = time.time()
        sys.path.insert(0, HERE)
        global ks, np, sounds
        import numpy as np
        import claude_voice_say as ks
        import claude_voice_sounds as sounds
        from kokoro_onnx import Kokoro
        self.kokoro = Kokoro(f"{HERE}/kokoro-v1.0.onnx", f"{HERE}/voices-v1.0.bin")
        self.ready.set()
        log(f"model loaded in {time.time() - t:.1f}s")

    # ------------------------------------------------------------ audio
    def sink(self):
        return i18n.pick_sink()

    def stop(self, reason):
        with self.lock:
            self.gen += 1
            while True:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    break
            if self.player and self.player.poll() is None:
                self.player.kill()
        log(f"stopped ({reason})")

    def stop_session(self, session, reason):
        """New message in a session: silence only that session.

        Its queued audios are dropped and, if the audio playing is its own, it is
        cut. Audios of other sessions (playing or queued) go on.
        """
        with self.lock:
            self.cuts[session] = self.cuts.get(session, 0) + 1
            n = self.q.remove_session(session)
            n += self.q.remove_session(attention_key(session))
            cut = self.speaking and self.cur_session == session
            if cut:
                self.skip_item = self.cur_item
                if self.player and self.player.poll() is None:
                    self.player.kill()
        log(f"stopped session {str(session)[:8]} ({reason}): {n} queued"
            + (", current audio cut" if cut else ""))

    def skip_current(self):
        """Skip only the audio that is playing; the queue goes on."""
        with self.lock:
            self.skip_item = self.cur_item
            if self.player and self.player.poll() is None:
                self.player.kill()
        log("quick Esc: skipped the current audio")

    def start_watcher(self):
        """Keyboard watcher: runs while there is speech or a "processing" sound."""
        with self.wlock:
            if not os.environ.get("DISPLAY"):
                return
            if self.watcher and self.watcher.poll() is None:
                return  # running (one that died by itself is replaced below)
            try:
                self.watcher = subprocess.Popen(["xinput", "test-xi2", "--root"],
                                                stdout=subprocess.PIPE,
                                                stderr=subprocess.DEVNULL, text=True)
            except OSError:
                return
            w = self.watcher

        def watch():
            kind = None
            held = {"timer": None}
            ctrl = set()  # Ctrl keys pressed right now (left/right)

            def long_press():
                held["timer"] = "fired"
                self.quiet_ambient()
                self.stop("held Esc: whole queue and background sound")

            for line in w.stdout:
                if "EVENT type" in line:
                    kind = ("press" if "(RawKeyPress)" in line else
                            "release" if "(RawKeyRelease)" in line else None)
                    continue
                if not kind or not line.strip().startswith("detail:"):
                    continue
                key = line.split(":", 1)[1].strip()
                if key in CTRL_KEYCODES:
                    if kind == "press":
                        ctrl.add(key)
                    else:
                        ctrl.discard(key)
                elif key == D_KEYCODE and kind == "press" and ctrl:
                    # Ctrl+D (voice dictation in VS Code): silence everything at once and
                    # don't speak the rest of the current answers (the microphone is open)
                    self.mute_followers()
                    self.stop("Ctrl+D: whole queue and rest of the answer")
                elif key == ESC_KEYCODE:
                    if kind == "press" and held["timer"] is None:
                        t = threading.Timer(ESC_HOLD_SECONDS, long_press)
                        held["timer"] = t
                        t.start()
                    elif kind == "release" and held["timer"] is not None:
                        t, held["timer"] = held["timer"], None
                        if t != "fired":
                            t.cancel()
                            self.skip_current()
                kind = None
            # xinput is gone: killed by stop_watcher, or it died by itself (seen
            # happening; Esc then did nothing until this process restarted)
            rc = w.wait()
            with self.wlock:
                died = self.watcher is w
                if died:
                    self.watcher = None
            if died:
                log(f"key watcher ended by itself (exit {rc})")
                time.sleep(0.5)
                if self.busy or self.amb is not None:
                    self.start_watcher()

        threading.Thread(target=watch, daemon=True).start()

    def stop_watcher(self):
        with self.wlock:
            if self.watcher and not self.busy and self.amb is None:
                w, self.watcher = self.watcher, None
                w.kill()

    # ------------------------------------------------------------ "processing" sound
    def ambient_wanted(self):
        """An answer is in progress and there is nothing to speak right now."""
        if self.speaking or not self.q.empty() or os.path.exists(OFF_FLAG):
            return False
        if os.path.exists(SOUND_OFF_FLAG):  # turned off (command or shortcut): stop now
            return False
        try:  # sound preview playing (claude-voice sounds); valid for at most 10 min
            if time.time() - os.path.getmtime(PREVIEW_FLAG) < 600:
                return False
        except OSError:
            pass
        with self.flock:
            return any(not (f.muted or f.no_ambient or f.waiting)
                       for f in self.followers.values())

    def quiet_ambient(self):
        """Held Esc: no "processing" sound until the current answers end."""
        with self.flock:
            for f in self.followers.values():
                f.no_ambient = True
        if self.amb:
            self.stop_ambient(fade=AMBIENT_FADE_QUICK)

    def tune(self, name, vol):
        """(loop with fade-in, loop) of a sound; the ones that vary are generated anew."""
        key = (name, vol)
        if key not in self.amb_cache or name in sounds.VARIES:
            self.amb_cache[key] = sounds.render(name, vol, fade=AMBIENT_FADE)
        return self.amb_cache[key]

    def next_tune(self, names):
        """Pick the next sound from the list at random, not repeating the last one (if there is another)."""
        options = [n for n in names if n != self.amb_last] or names
        self.amb_last = options[int(time.time_ns() // 1000) % len(options)]
        return self.amb_last

    def start_ambient(self):
        spec = sounds.read_config()   # (active sounds, volume) or None = off
        if spec is None:
            return
        names, vol = spec
        cmd = ["paplay", "--raw", f"--rate={SR}", "--channels=1", "--format=s16le",
               "--latency-msec=150", "--client-name=claude-voice-processing"]
        s = self.sink()
        if s:
            cmd += ["-d", s]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        amb = AmbientPlayer(p)
        self.amb = amb

        def feed():
            """One loop of each sound in the list, switching every loop.

            Written in small chunks at real-time pace (at most AMBIENT_AHEAD
            seconds ahead of playback), so a fade-out is heard right away.
            """
            try:
                first, prev = True, 1.0
                t0, written = time.monotonic(), 0.0
                while True:
                    intro, loop = self.tune(self.next_tune(names), vol)
                    data = intro if first else loop
                    first = False
                    for i in range(0, len(data), AMBIENT_CHUNK):
                        chunk = data[i:i + AMBIENT_CHUNK]
                        g = amb.gain()
                        if g < 1.0 or prev < 1.0:  # fading: ramp from the last gain
                            x = np.frombuffer(chunk, "<i2").astype(np.float32)
                            x *= np.linspace(prev, g, len(x), dtype=np.float32)
                            chunk = x.astype("<i2").tobytes()
                        prev = g
                        p.stdin.write(chunk)
                        written += len(chunk) / 2 / SR
                        ahead = written - (time.monotonic() - t0)
                        if ahead > AMBIENT_AHEAD:
                            time.sleep(ahead - AMBIENT_AHEAD)
                        if g <= 0.0:
                            return
            except (BrokenPipeError, OSError, ValueError):
                pass
            except Exception as e:  # noqa: BLE001
                log(f"error in the processing sound: {e}")
            finally:
                try:
                    p.stdin.close()  # paplay plays what is left (already silent) and exits
                except OSError:
                    pass
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
                amb.done.set()

        threading.Thread(target=feed, daemon=True).start()
        self.start_watcher()

    def stop_ambient(self, fade=None):
        """Fade the processing sound out (AMBIENT_FADE_OUT by default) without waiting."""
        amb, self.amb = self.amb, None
        if amb:
            amb.fade(AMBIENT_FADE_OUT if fade is None else fade)
            self.fading = amb
        self.stop_watcher()

    def wait_ambient_faded(self):
        """Before speech starts: let the processing sound finish fading out."""
        amb = self.fading
        if amb:
            amb.done.wait(timeout=AMBIENT_FADE_OUT + 0.5)

    def ambient(self):
        self.ready.wait()
        since = None
        while True:
            time.sleep(0.1)
            if not self.ambient_wanted():
                since = None
                if self.amb:
                    self.stop_ambient()
                continue
            since = since or time.time()
            if self.amb is None and time.time() - since >= AMBIENT_DELAY:
                self.start_ambient()
                since = float("inf") if self.amb is None else since  # off: don't keep trying

    def speak(self, text, spec):
        voice, opts = ks.parse_spec(spec or i18n.default_voice())
        speed = opts.get("speed", 1.0)
        style = ks.voice_style(self.kokoro, voice)
        gen = self.gen
        self.cur_item += 1
        item = self.cur_item
        cmd = ["paplay", "--raw", f"--rate={SR}", "--channels=1",
               "--format=s16le", "--client-name=claude-voice"]
        s = self.sink()
        if s:
            cmd += ["-d", s]
        with self.lock:
            if gen != self.gen:
                return
            self.player = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL)
        player = self.player
        import asyncio

        async def run():
            async for samples, _ in self.kokoro.create_stream(
                    text, voice=style, speed=speed, lang=i18n.kokoro_lang()):
                if gen != self.gen or self.skip_item == item:
                    return
                x = samples.astype(np.float64)
                if opts.get("cut"):
                    x = ks.treble_cut(x, opts["cut"], opts.get("fc", 4500))
                if opts.get("gate"):
                    x = ks.noise_gate(x, opts["gate"])
                # speech enters once the processing sound has faded out (synthesis
                # of this first chunk ran in parallel with the fade)
                await asyncio.to_thread(self.wait_ambient_faded)
                if gen != self.gen or self.skip_item == item:
                    return
                try:
                    player.stdin.write((np.clip(x, -1, 1) * 32767)
                                       .astype("<i2").tobytes())
                    player.stdin.flush()
                except (BrokenPipeError, OSError):
                    return

        try:
            asyncio.run(run())
        except Exception as e:  # noqa: BLE001
            log(f"synthesis error: {e}")
        try:
            player.stdin.close()
        except OSError:
            pass
        player.wait()

    def enqueue(self, text, source, session=None):
        text = clean(text)
        if not text:
            return
        self.last_activity = time.time()
        self.q.put((session, text, current_voice()))
        log(f"queued ({source}, session {str(session)[:8]}) chars={len(text)} "
            f"queue={self.q.qsize()}")

    def follow(self, session, turn, path, fresh=False):
        """Always start following from the current end of the transcript.

        fresh=True (UserPromptSubmit): start of the answer. Reading what was already
        written would repeat the PREVIOUS answer (the new prompt may not even have
        been written yet). Without fresh (background process restarted in the middle
        of an answer): reading what was already written would repeat everything
        already spoken of this answer. In both cases only what is written from now
        on counts; the Stop hook still sends the final text, which covers the case
        without a transcript.
        """
        with self.flock:
            if path:
                self.transcripts[session] = path
            f = self.followers.get(session)
            if f is None or f.turn != turn or f.path != path:
                f = Follower(session, turn, path)
                try:
                    f.offset = os.path.getsize(path)
                except OSError:
                    f.offset = 0
                self.followers[session] = f
                log(f"following session {session[:8]} answer {str(turn)[:8]}"
                    + ("" if fresh else " (joined in the middle of the answer)"))
            f.touched = time.time()
        return f

    def mute_followers(self):
        """Silence the rest of the answers being followed right now.

        Lasts until the user's next message, which creates a new follower.
        Takes the flock before the stop: whatever the poller already read goes into
        the queue and is cleared right after by the stop.
        """
        with self.flock:
            for f in self.followers.values():
                f.muted = True
        if self.amb:
            self.stop_ambient(fade=AMBIENT_FADE_QUICK)

    def wait_user(self, session, turn, path, kind):
        """Claude stopped to wait for the user (permission, question, plan).

        Stops the "processing" sound until the answer goes on (next turn/end) and
        plays the attention sound once. Speech already queued still plays.
        """
        f = self.follow(session, turn, path)
        with self.flock:
            f.waiting = True
            repeat = time.time() - f.alerted < ALERT_REPEAT
            if not repeat:
                f.alerted = time.time()
        if self.amb:
            self.stop_ambient(fade=AMBIENT_FADE_QUICK)
        log(f"waiting for the user ({kind}, session {str(session)[:8]})")
        if not repeat:
            threading.Thread(target=self.play_alert, args=(session, path),
                             daemon=True).start()

    def play_alert(self, session, path):
        """Attention sound, then "Attention needed in session: <name>." (front of the queue)."""
        # own import: does not wait for the model to load (cold start)
        import claude_voice_sounds as snd
        if os.path.exists(snd.ALERT_OFF):
            return
        self.play_cue(snd.attention(), "attention")
        with self.flock:  # answered during the sound: nothing to say
            f = self.followers.get(session)
            if f is None or not f.waiting:
                return
        name = session_name(session, path or self.transcripts.get(session))
        if name:
            text = i18n.t("attention", name=" ".join(name.split()[:SESSION_NAME_WORDS]))
        else:
            text = i18n.t("attention_unnamed")
        self.last_activity = time.time()
        self.q.put_front((attention_key(session), clean(text), current_voice()))
        log(f"queued (attention, session {str(session)[:8]})")

    def play_cue(self, pcm, what):
        """Play a short cue sound (attention, session switch) and wait for it to end."""
        cmd = ["paplay", "--raw", f"--rate={SR}", "--channels=1", "--format=s16le",
               "--client-name=claude-voice-alert"]
        s = self.sink()
        if s:
            cmd += ["-d", s]
        try:
            subprocess.run(cmd, input=pcm, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            log(f"{what} sound failed: {e}")

    def answered(self, session):
        """The answer goes on: no longer waiting; drop an attention message not yet spoken."""
        with self.flock:
            f = self.followers.get(session)
            was = f is not None and f.waiting
            if f is not None:
                f.waiting = False
        if was and self.q.remove_session(attention_key(session)):
            log(f"attention message dropped (session {str(session)[:8]} answered)")

    def end(self, session, turn, path, last):
        self.answered(session)
        f = self.follow(session, turn, path)
        with self.flock:
            if f.muted:
                self.followers.pop(session, None)
                return
            for b in f.new_blocks():
                self.enqueue(b, "transcript", session)
            if isinstance(last, str) and last.strip() and digest(last) not in f.spoken:
                f.spoken.add(digest(last))
                self.enqueue(last, "final text", session)
            self.followers.pop(session, None)

    def poller(self):
        while True:
            time.sleep(POLL_SECONDS)
            with self.flock:
                for sid, f in list(self.followers.items()):
                    if time.time() - f.touched > FOLLOW_EXPIRE:
                        self.followers.pop(sid, None)
                        continue
                    if f.muted:
                        continue
                    try:
                        for b in f.new_blocks():
                            self.enqueue(b, "transcript", sid)
                    except Exception as e:  # noqa: BLE001
                        log(f"error reading transcript: {e}")
                    if f.interrupted:  # no Stop hook: end here (and the background sound)
                        self.followers.pop(sid, None)
                        log(f"answer interrupted by the user (session {sid[:8]})")

    def worker(self):
        self.ready.wait()
        while True:
            try:
                session, text, spec = self.q.get(
                    timeout=1, prefer=self.cur_session if self.busy else None)
            except queue.Empty:
                if self.busy:
                    self.busy = False
                    self.stop_watcher()
                continue
            # Audios of another session right after (queue with several sessions): say
            # first whose they are. The first audio, or one after the queue ran dry,
            # goes without it: it is from the session the user is looking at.
            # The switch sound (two falling bell notes) comes before it, so the change
            # is clear even without listening to the words. Not before the attention
            # message: it has its own sound.
            intro, chime = None, False
            if self.busy and owner(session) != owner(self.cur_session):
                log(f"session switch: {str(self.cur_session)[:8]} -> {str(session)[:8]}")
                if session is not None and owner(session) == session:
                    chime = not os.path.exists(sounds.ALERT_OFF)
                    name = session_name(session, self.transcripts.get(session))
                    if name:
                        intro = announcement(name)
            self.cur_session = session
            self.busy = True
            self.speaking = True
            self.start_watcher()
            try:
                gen, cuts = self.gen, self.cuts.get(session, 0)
                if chime:
                    self.play_cue(sounds.session_switch(), "session switch")
                if intro and gen == self.gen and cuts == self.cuts.get(session, 0):
                    self.speak(intro, spec)
                # held Esc / Ctrl+D / new message in this session during the intro
                if gen == self.gen and cuts == self.cuts.get(session, 0):
                    if session is not None:  # an answer, not a "say" (e.g. "Voice on.")
                        remember(text, session)
                    self.speak(text, spec)
            finally:
                self.speaking = False
            self.last_activity = time.time()


def handle(conn, sp):
    with conn:
        data = b""
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
        try:
            msg = json.loads(data.decode() or "{}")
        except ValueError:
            return
        cmd = msg.get("cmd")
        if cmd == "say" and msg.get("text"):
            sp.enqueue(msg["text"], "say")
        elif cmd == "turn":  # the answer goes on: no longer waiting for the user
            sp.answered(msg.get("session"))
            sp.follow(msg.get("session"), msg.get("turn"), msg.get("transcript") or "",
                      bool(msg.get("fresh")))
        elif cmd == "wait":
            sp.wait_user(msg.get("session"), msg.get("turn"), msg.get("transcript") or "",
                         msg.get("kind") or "?")
        elif cmd == "end":
            sp.end(msg.get("session"), msg.get("turn"), msg.get("transcript") or "",
                   msg.get("last"))
        elif cmd == "stop" and msg.get("session"):
            sp.stop_session(msg["session"], msg.get("reason", "command"))
        elif cmd == "stop":
            sp.stop(msg.get("reason", "command"))
        elif cmd == "skip":
            sp.skip_current()
        elif cmd == "repeat" and msg.get("text"):
            # only this audio: whatever is playing or queued gives way to it. It keeps
            # its session, so a new message there silences it like any other audio.
            sp.stop("repeat")
            sp.enqueue(msg["text"], "repeat", msg.get("session"))
        elif cmd == "status":
            idle = int(time.time() - sp.last_activity)
            conn.sendall(json.dumps({"pid": os.getpid(), "ready": sp.ready.is_set(),
                                     "busy": sp.busy, "queue": sp.q.qsize(),
                                     "session": sp.cur_session if sp.busy else None,
                                     "queued_sessions": sp.q.sessions(),
                                     "following": len(sp.followers),
                                     "ambient": sp.amb is not None,
                                     "idle_s": idle,
                                     "auto_exit_in_s": max(0, IDLE_SECONDS - idle)
                                     }).encode() + b"\n")
        elif cmd == "quit":
            sp.stop("quit")
            sp.stop_ambient(fade=0.05)
            sp.wait_ambient_faded()
            log("shut down by command")
            os._exit(0)


def main():
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    lockf = open(LOCK, "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # another background process is already running
    try:
        os.remove(SOCK)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(16)
    srv.settimeout(5)
    log(f"started pid={os.getpid()}")

    sp = Speaker()
    threading.Thread(target=sp.load, daemon=True).start()
    threading.Thread(target=sp.worker, daemon=True).start()
    threading.Thread(target=sp.poller, daemon=True).start()
    threading.Thread(target=sp.ambient, daemon=True).start()

    while True:
        try:
            conn, _ = srv.accept()
            threading.Thread(target=handle, args=(conn, sp), daemon=True).start()
        except socket.timeout:
            pass
        idle = time.time() - sp.last_activity
        if not sp.busy and sp.q.empty() and not sp.followers and idle > IDLE_SECONDS:
            log(f"auto-shutdown after {int(idle)}s without speech")
            break
    srv.close()
    try:
        os.remove(SOCK)
    except OSError:
        pass
    sp.stop_watcher()


if __name__ == "__main__":
    main()
