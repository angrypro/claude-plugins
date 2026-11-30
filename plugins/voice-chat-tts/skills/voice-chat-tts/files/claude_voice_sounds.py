"""Processing sounds of the Voice: they play softly while Claude is working.

Each sound is one loop (float, -1..1, 24 kHz mono) that joins without a click:
note tails that pass the end wrap around to the beginning.

Preview (plays each sound for a few seconds, announcing its name):
  venv/bin/python claude_voice_sounds.py [NAME|GROUP ...] [--seg 6] [--vol 0.035]
  venv/bin/python claude_voice_sounds.py -l              list names and groups
  venv/bin/python claude_voice_sounds.py config [...]    configure (= claude-voice sound ...)
(same as: claude-voice sounds [NAME ...])
"""
import json
import os
import socket
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_voice_i18n as i18n  # noqa: E402

SR = 24000


def _note(freq, dur, decay, partials=((1, 1.0),), attack=0.004, glide=0.0):
    """Note with a short attack and exponential decay; partials = ((multiple, gain), ...)."""
    t = np.arange(int(dur * SR)) / SR
    f = freq * (1 + glide * (1 - np.exp(-t / 0.03)))        # glide: pitch rises
    phase = 2 * np.pi * np.cumsum(f) / SR
    x = sum(g * np.sin(m * phase) for m, g in partials)
    env = np.minimum(t / attack, 1) * np.exp(-t / decay)
    return x * env


def _place(loop, start, sig):
    """Add sig into the loop starting at start (s), wrapping around at the end."""
    n = len(loop)
    i = int(start * SR) % n
    for k in range(0, len(sig), n):  # signal longer than the loop: wraps more times
        chunk = sig[k:k + n]
        end = i + len(chunk)
        if end <= n:
            loop[i:end] += chunk
        else:
            loop[i:] += chunk[:n - i]
            loop[:end - n] += chunk[n - i:]


def _norm(x):
    return x / (np.abs(x).max() + 1e-9)


C5, E5, G5, A5 = 523.25, 659.25, 783.99, 880.0
MARIMBA = ((1, 1.0), (4, 0.25), (10, 0.05))
VIBRAPHONE = ((1, 1.0), (4, 0.08))


def _tululum(phrases, gap=0.13, loop_s=1.8, timbre=MARIMBA, decay=0.18, attack=0.004):
    """One phrase of notes per bar of loop_s seconds; several phrases take turns."""
    loop = np.zeros(int(loop_s * len(phrases) * SR))
    for p, notes in enumerate(phrases):
        for i, f in enumerate(notes):
            _place(loop, p * loop_s + i * gap,
                   _note(f, decay * 5, decay, timbre, attack=attack))
    return _norm(loop)


def tululum():
    return _tululum([(C5, E5, G5)])


def tululum_slow():
    return _tululum([(C5, E5, G5)], gap=0.18, loop_s=3.0)


def tululum_low():
    return _tululum([(C5 / 2, E5 / 2, G5 / 2)], decay=0.25)


def tululum_down():
    return _tululum([(G5, E5, C5)])


def tululum_soft():
    return _tululum([(C5, E5, G5)], gap=0.16, loop_s=2.2, timbre=VIBRAPHONE,
                    decay=0.4, attack=0.015)


def tululum_question():
    return _tululum([(C5, E5, G5), (C5, E5, A5)])


LOW = [(C5 / 2, E5 / 2, G5 / 2)]
LOW_QUESTION = [(C5 / 2, E5 / 2, G5 / 2), (C5 / 2, E5 / 2, A5 / 2)]
SOFT = dict(gap=0.16, loop_s=2.2, timbre=VIBRAPHONE, decay=0.45, attack=0.015)


def tululum_low_soft():
    return _tululum(LOW, **SOFT)


def tululum_low_question():
    return _tululum(LOW_QUESTION, decay=0.25)


def tululum_low_soft_question():
    return _tululum(LOW_QUESTION, **SOFT)


# ------------------------------------------------------------ tunes
# Bars with a chord + an arpeggio pattern; the timbre is the one of tululum-low-soft.
def _hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


CHORDS = {  # arpeggio notes (MIDI, low register) and bass
    "C": ((60, 64, 67), 48), "Am": ((57, 60, 64), 45), "F": ((57, 60, 65), 41),
    "G": ((55, 59, 62), 43), "Dm": ((57, 62, 65), 38), "Em": ((55, 59, 64), 40),
    "Cmaj7": ((60, 64, 67, 71), 48), "Am7": ((57, 60, 64, 67), 45),
    "Dm7": ((57, 60, 62, 65), 38), "G7": ((55, 59, 62, 65), 43),
    "Fmaj7": ((57, 60, 64, 65), 41), "Em7": ((55, 59, 62, 64), 40),
}
PATTERNS = {  # indexes of the chord notes; 9 = root one octave up
    "tululum": (0, 1, 2), "turulum": (0, 1, 2, 1), "down": (2, 1, 0),
    "up4": (0, 1, 2, 9), "arp4": (0, 1, 2, 3), "turn4": (0, 2, 1, 3),
}


BELL = ((1, 1.0), (2.76, 0.4), (5.4, 0.15))


def _arps(loop, bars, bar_s, gap, timbre=VIBRAPHONE, octave=0, gain=1.0, decay=0.45,
          start=0.05, attack=0.015, every=1, pats=None):
    """Arpeggio layer; pats replaces the pattern of the bars (in rotation)."""
    for b, (chord, pattern) in enumerate(bars):
        if b % every:
            continue
        if pats:
            pattern = pats[b // every % len(pats)]
        notes, _ = CHORDS[chord]
        for i, idx in enumerate(PATTERNS.get(pattern, ())):
            midi = (notes[0] + 12 if idx == 9 else notes[idx]) + 12 * octave
            _place(loop, b * bar_s + start + i * gap,
                   _note(_hz(midi), decay * 5, decay, timbre, attack=attack) * gain)


def _bass(loop, bars, bar_s, gain):
    for b, (chord, _) in enumerate(bars):
        _place(loop, b * bar_s, _note(_hz(CHORDS[chord][1]), 2.5, 0.7,
                                      ((1, 1.0), (2, 0.1)), attack=0.03) * gain)


def _pad(loop, bars, bar_s, gain):
    """Sustained chord with a slow attack (soft background)."""
    for b, (chord, _) in enumerate(bars):
        for midi in CHORDS[chord][0][:3]:
            _place(loop, b * bar_s, _note(_hz(midi), bar_s * 1.6, bar_s * 0.7,
                                          ((1, 1.0), (2, 0.05)), attack=0.5) * gain)


def _tune(bars, bar_s=2.2, gap=0.16, bass=0.35):
    """bars = [(chord, pattern), ...]; pattern None = bar with the bass only."""
    loop = np.zeros(int(bar_s * len(bars) * SR))
    if bass:
        _bass(loop, bars, bar_s, bass)
    _arps(loop, bars, bar_s, gap)
    return _norm(loop)


def _base_bars():
    prog = ["C", "Am", "F", "G"]
    pats = ["tululum", "turulum"]
    return [(c, pats[i % 2]) for i, c in enumerate(prog * 2)]


def duet():
    bars, bar_s = _base_bars(), 2.2
    loop = np.zeros(int(bar_s * len(bars) * SR))
    _bass(loop, bars, bar_s, 0.35)
    _arps(loop, bars, bar_s, 0.16)                                  # low vibraphone
    _arps(loop, bars, bar_s, 0.14, timbre=MARIMBA, octave=1, gain=0.4, decay=0.2,
          start=1.15, attack=0.004, pats=["down", "tululum"])      # marimba answers
    return _norm(loop)


def trio():
    bars, bar_s = _base_bars(), 2.2
    loop = np.zeros(int(bar_s * len(bars) * SR))
    _bass(loop, bars, bar_s, 0.3)
    _pad(loop, bars, bar_s, 0.12)                                   # background chord
    _arps(loop, bars, bar_s, 0.16)
    _arps(loop, bars, bar_s, 0.14, timbre=MARIMBA, octave=1, gain=0.35, decay=0.2,
          start=1.15, attack=0.004, pats=["down", "tululum"])
    return _norm(loop)


def chimes():
    bars, bar_s = _base_bars(), 2.2
    loop = np.zeros(int(bar_s * len(bars) * SR))
    _bass(loop, bars, bar_s, 0.35)
    _arps(loop, bars, bar_s, 0.16)
    _arps(loop, bars, bar_s, 0.5, timbre=BELL, octave=1, gain=0.3, decay=0.8,
          start=1.2, attack=0.005, every=2, pats=["down"])         # a small bell every 2 bars
    return _norm(loop)


def tune():
    return _tune(_base_bars())


def call_and_response():
    return _tune([("C", "tululum"), ("G", "turulum"), ("Am", "tululum"),
                  ("F", "turulum"), ("C", "tululum"), ("G", "turulum"),
                  ("F", "down"), ("C", "tululum")])


def jazz():
    return _tune([("Cmaj7", "arp4"), ("Am7", "turn4"), ("Dm7", "arp4"),
                  ("G7", "turn4"), ("Cmaj7", "turn4"), ("Am7", "arp4"),
                  ("Dm7", "turn4"), ("G7", "up4")],
                 bar_s=2.6, gap=0.2, bass=0.3)


# degrees of the C major key and where each one usually goes
NEXT = {"C": ["Am", "F", "G", "Em", "Dm"], "Am": ["F", "Dm", "G", "Em"],
        "F": ["G", "C", "Dm", "Am"], "G": ["C", "Am", "Em"],
        "Dm": ["G", "F", "Em"], "Em": ["Am", "F", "C"]}


def wander(seed=None):
    rng = np.random.default_rng(seed)
    bars, chord = [], "C"
    pats = ["tululum", "turulum", "down", "up4", "tululum", "turulum"]
    for i in range(16):
        if i % 4 == 3 and rng.random() < 0.25:
            pat = None                                   # a breath: bass only
        else:
            pat = rng.choice(pats)
        bars.append((chord, pat))
        chord = "C" if i == 14 else rng.choice(NEXT[chord])  # ends on C
    return _tune(bars)


def drops():
    rng = np.random.default_rng(7)
    loop = np.zeros(int(4.0 * SR))
    for start in np.sort(rng.uniform(0, 4.0, 6)):
        f = rng.uniform(900, 1500)
        _place(loop, start, _note(f, 0.4, 0.06, glide=0.6) * rng.uniform(0.6, 1))
    return _norm(loop)


def sonar():
    loop = np.zeros(int(2.5 * SR))
    ping = _note(660, 2.4, 0.5, ((1, 1.0), (2, 0.15)), attack=0.01)
    _place(loop, 0, ping)
    _place(loop, 0.32, ping * 0.3)                              # echo
    return _norm(loop)


def breathing():
    dur = 4.0  # frequencies are multiples of 0.25 Hz: whole cycles, seamless loop
    t = np.arange(int(dur * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 220.5, 277.25, 329.5, 330.0))
    swell = 0.15 + 0.85 * (0.5 - 0.5 * np.cos(2 * np.pi * t / dur))
    return _norm(x * swell)


def windchimes():
    rng = np.random.default_rng(3)
    loop = np.zeros(int(6.0 * SR))
    penta = (1046.5, 1174.66, 1318.51, 1567.98, 1760.0)        # C D E G A
    bell = ((1, 1.0), (2.76, 0.4), (5.4, 0.15))                # bell partials
    for start in np.sort(rng.uniform(0, 6.0, 7)):
        _place(loop, start, _note(rng.choice(penta), 2.5, 0.6, bell) * rng.uniform(0.5, 1))
    return _norm(loop)


SOUNDS = {
    "tululum": tululum,
    "tululum-slow": tululum_slow,
    "tululum-low": tululum_low,
    "tululum-down": tululum_down,
    "tululum-soft": tululum_soft,
    "tululum-question": tululum_question,
    "tululum-low-soft": tululum_low_soft,
    "tululum-low-question": tululum_low_question,
    "tululum-low-soft-question": tululum_low_soft_question,
    # tunes (chord progressions; they take turns every loop)
    "tune": tune,
    "call-and-response": call_and_response,
    "jazz": jazz,
    "wander": wander,
    "duet": duet,
    "trio": trio,
    "chimes": chimes,
    "drops": drops,
    "sonar": sonar,
    "breathing": breathing,
    "windchimes": windchimes,
}
GROUPS = {"tunes": ["tune", "call-and-response", "jazz", "wander", "duet", "trio", "chimes"]}
VARIES = {"wander"}            # generated anew every time (never repeats exactly)
EDGE = 0.012                   # ramp at both ends of each loop: sounds switch without a click


def _bytes(x):
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


def render(name, volume, fade=0.0):
    """(1st loop with a soft fade-in, normal loop) as PCM s16le bytes."""
    x = SOUNDS[name]() * volume
    n = int(EDGE * SR)
    ramp = np.linspace(0, 1, n)
    x[:n] *= ramp
    x[-n:] *= ramp[::-1]
    first = x.copy()
    if fade:
        m = min(len(x), int(fade * SR))
        first[:m] *= np.linspace(0, 1, m)
    return _bytes(first), _bytes(x)


def pcm(name, volume):
    """One loop of the sound, already at the volume, as PCM s16le bytes."""
    return render(name, volume)[1]


# ------------------------------------------------------------ configuration
# ~/.claude/claude-voice-sound: "NAME[,NAME...] vol=X" (names or groups, e.g. "tunes")
# ~/.claude/claude-voice-sound-off: if it exists, the "processing" sound is off
HOME = os.path.expanduser("~")
CONFIG = f"{HOME}/.claude/claude-voice-sound"
OFF = f"{HOME}/.claude/claude-voice-sound-off"
DEFAULT = "tunes vol=0.035"

# ------------------------------------------------------------ attention
# Played once when Claude stops to wait for the user (permission, question).
# ~/.claude/claude-voice-alert-off: if it exists, no attention or session switch sound.
ALERT_OFF = f"{HOME}/.claude/claude-voice-alert-off"
ALERT_VOL = 0.3


def attention(volume=ALERT_VOL):
    """Two rising bell notes (G5 -> C6), under 1 s, as PCM s16le bytes.

    Short and brighter than the processing tunes, so it reads as "your turn".
    """
    out = np.zeros(int(0.95 * SR))
    for start, freq in ((0.0, G5), (0.17, 2 * C5)):
        sig = _note(freq, 0.75, 0.2, partials=BELL, attack=0.006)
        i = int(start * SR)
        out[i:i + len(sig)] += sig[:len(out) - i]
    x = _norm(out) * volume
    n = int(0.05 * SR)
    x[-n:] *= np.linspace(1, 0, n)
    return _bytes(x)


SWITCH_VOL = 0.22


def session_switch(volume=SWITCH_VOL):
    """Two falling bell notes (C6 -> G5): the attention sound upside down.

    Played before the audio of another session, so the change is heard at once.
    """
    out = np.zeros(int(0.85 * SR))
    for start, freq in ((0.0, 2 * C5), (0.15, G5)):
        sig = _note(freq, 0.7, 0.18, partials=BELL, attack=0.006)
        i = int(start * SR)
        out[i:i + len(sig)] += sig[:len(out) - i]
    x = _norm(out) * volume
    n = int(0.05 * SR)
    x[-n:] *= np.linspace(1, 0, n)
    return _bytes(x)


def expand(names):
    out = []
    for n in names:
        for x in GROUPS.get(n, [n]):
            if x not in out:
                out.append(x)
    return out


def _parse(raw):
    names, vol = [], 0.035
    for tok in raw.replace(",", " ").split():
        k, eq, v = tok.partition("=")
        if eq and k == "vol":
            vol = float(v)
        elif not eq:
            names.append(tok)
    return names, vol


def _raw():
    try:
        with open(CONFIG) as f:
            raw = f.read().strip()
    except OSError:
        raw = ""
    if not raw or raw.split()[0] in ("off", "desligado"):  # old format
        raw = DEFAULT
    return raw


def read_config():
    """(active sounds, volume), or None if the sound is off; unknown names are ignored."""
    if os.path.exists(OFF):
        return None
    try:
        names, vol = _parse(_raw())
    except ValueError:
        names, vol = _parse(DEFAULT)
    names = [n for n in expand(names) if n in SOUNDS]
    return (names, vol) if names else None


def _write(names, vol):
    with open(CONFIG, "w") as f:
        f.write(f"{','.join(names)} vol={vol:g}\n")


def config_cmd(args):
    """claude-voice sound ...  (see claude-voice help). Sub-words in en/pt/es."""
    cmd_name = os.environ.get("CLAUDE_VOICE_CMD", "claude-voice")
    names, vol = _parse(_raw())
    sub = i18n.canon(args[0], i18n.SUBWORDS) if args else None
    rest = args[1:]
    listed = expand(rest if sub in ("add", "remove") else args)
    unknown = [n for n in listed if n not in SOUNDS and not n.startswith("vol=")]
    if sub == "on":
        if os.path.exists(OFF):
            os.remove(OFF)
    elif sub == "off":
        open(OFF, "w").close()
    elif sub == "default":
        for f in (CONFIG, OFF):
            if os.path.exists(f):
                os.remove(f)
    elif sub == "vol" and rest:
        _write(names, float(rest[0]))
    elif sub in ("add", "remove"):
        if unknown:
            sys.exit(i18n.t("sound_unknown", x=", ".join(unknown), cmd=cmd_name))
        if not rest:
            sys.exit(i18n.t("sound_usage", cmd=cmd_name, sub=args[0]))
        cur = expand(names)
        if sub == "add":
            new = cur + [n for n in expand(rest) if n not in cur]
        else:
            new = [n for n in cur if n not in expand(rest)]
            if not new:
                sys.exit(i18n.t("sound_empty", cmd=cmd_name))
        _write(new, vol)
    elif args:
        if unknown:
            sys.exit(i18n.t("sound_unknown", x=", ".join(unknown), cmd=cmd_name))
        new_names, new_vol = _parse(" ".join(args))
        _write(new_names or names, new_vol if any(a.startswith("vol=") for a in args) else vol)
    names, vol = _parse(_raw())
    state = i18n.t("sound_off" if os.path.exists(OFF) else "sound_on")
    print(i18n.t("sound_state", state=state, vol=f"{vol:g}"))
    print(i18n.t("sound_active", names=", ".join(expand(names))))


# ------------------------------------------------------------ preview
def _sink_args():
    s = i18n.pick_sink()
    return ["-d", s] if s else []


def _daemon_busy():
    try:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(2)
        s.connect(f"{HOME}/.cache/claude-voice.sock")
        s.sendall(b'{"cmd": "status"}\n')
        st = json.loads(s.recv(65536) or b"{}")
        s.close()
        return st.get("busy") or st.get("queue")
    except (OSError, ValueError):
        return False


def preview(names, secs, volume):
    deadline = time.time() + 90  # wait for the Voice to finish reading, so they don't overlap
    while _daemon_busy() and time.time() < deadline:
        time.sleep(0.5)
    try:
        voice = open(f"{HOME}/.claude/claude-voice-config").read().strip()
    except OSError:
        voice = ""
    voice = voice or i18n.default_voice()
    here = os.path.dirname(os.path.abspath(__file__))
    play = ["paplay", "--raw", f"--rate={SR}", "--channels=1", "--format=s16le",
            "--client-name=claude-voice-sounds"] + _sink_args()
    flag = f"{HOME}/.cache/claude-voice-preview"  # pauses the daemon's "processing" sound
    open(flag, "w").close()
    try:
        for i, name in enumerate(names, 1):
            print(f"[{i}/{len(names)}] {name}", flush=True)
            say = subprocess.Popen([sys.executable, f"{here}/claude_voice_say.py", voice],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
            audio, _ = say.communicate(i18n.t("option", i=i, name=name.replace("-", " ")).encode())
            subprocess.run(play, input=audio)
            time.sleep(0.4)
            loop = pcm(name, volume)
            reps = max(1, round(secs * SR * 2 / len(loop)))
            subprocess.run(play, input=loop * reps)
            time.sleep(0.8)
    finally:
        os.remove(flag)


if __name__ == "__main__":
    if sys.argv[1:2] == ["config"]:
        config_cmd(sys.argv[2:])
        sys.exit(0)
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*", default=list(SOUNDS))
    ap.add_argument("--seg", type=float, default=6)
    ap.add_argument("--vol", type=float, default=0.035)
    ap.add_argument("-l", action="store_true", help="only list the names")
    a = ap.parse_args()
    if a.l:
        print("\n".join(SOUNDS))
        print(i18n.t("groups") + ": " + ", ".join(f"{g} = {' '.join(v)}" for g, v in GROUPS.items()))
    else:
        names = expand(a.names)
        unknown = [n for n in names if n not in SOUNDS]
        if unknown:
            raise SystemExit(f"unknown sound: {', '.join(unknown)} (use -l)")
        preview(names, a.seg, a.vol)
