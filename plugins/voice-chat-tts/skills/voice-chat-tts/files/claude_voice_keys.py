"""Global shortcuts of Claude Voice: Voice on/off, processing sound on/off, repeat.

Three key combinations that work in any window, and the window under the keyboard
never sees them:

  Super+Shift+V   Voice on / off             (default)
  Super+Shift+M   processing sound on / off  (default)
  Super+Shift+R   play the last audio again  (default)

Super is used because terminals and editors keep Ctrl+Alt+letter for themselves.
In a combination, "<" and ">" mean the comma and period keys, with or without Shift.

The first two toggle through the claude-voice command and say the new state out
loud, since there is nothing to look at. The third stops whatever is playing
or queued and plays the last answer audio again, alone (also with the Voice off).

Who listens for the keys depends on the desktop:
  Cinnamon   its own custom shortcuts (gsettings), which run this file with
             --toggle. A key grabbed by an outside program never fires together
             with Super there: the window manager keeps Super for itself.
  other X11  a small process of this file that stays up for the whole desktop
             session and grabs the keys on the X server (XGrabKey). Under GNOME
             Super may not fire either: pick a combination without it.

Settings (all optional):
  ~/.claude/claude-voice-keys       one "ACTION=COMBO" per line or separated by
                                    spaces, e.g. "voice=super+shift+v sound=super+f9";
                                    "ACTION=none" leaves that action without a key
  ~/.claude/claude-voice-keys-off   if it exists, no shortcut is grabbed

The watcher process is started by the hook on the first message of a Claude Code
session and by "claude-voice keys"; one instance only (lock
~/.cache/claude-voice-keys.lock, which also holds its pid). It needs an X display:
without one (console, pure Wayland) it exits. Standard library only (ctypes +
libX11), system python3.

Usage: claude_voice_keys.py                 run the watcher (exits if one is running)
       claude_voice_keys.py --toggle NAME   run "voice", "sound" or "repeat" now
       claude_voice_keys.py --apply         put the settings into effect
       claude_voice_keys.py --remove        take the shortcuts out (uninstall)
       claude_voice_keys.py --check         print the settings and the state
"""
import ast
import ctypes
import ctypes.util
import fcntl
import os
import shutil
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
KEYS_FILE = f"{HOME}/.claude/claude-voice-keys"
KEYS_OFF = f"{HOME}/.claude/claude-voice-keys-off"
VOICE_OFF = f"{HOME}/.claude/claude-voice-off"
SOUND_OFF = f"{HOME}/.claude/claude-voice-sound-off"
LOCK = f"{HOME}/.cache/claude-voice-keys.lock"
LOG = f"{HOME}/.claude/hooks/claude-voice.log"
HOOK = f"{HOME}/.claude/hooks/claude-voice-hook.py"
CLI = f"{HOME}/.local/bin/claude-voice"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_voice_i18n as i18n  # noqa: E402

ACTIONS = ("voice", "sound", "repeat")
DEFAULTS = {"voice": "super+shift+v", "sound": "super+shift+m", "repeat": "super+shift+r"}
# How a key may be typed -> its X name. "<" and ">" are Shift+comma / Shift+period
# on US and Brazilian keyboards: those two are grabbed with and without Shift.
KEY_ALIASES = {",": "comma", "<": "comma", ".": "period", ">": "period"}
KEY_LABELS = {"comma": "<", "period": ">"}
SHIFT_OPTIONAL = ("comma", "period")
NONE_WORDS = ("none", "off", "-")
REPEAT_SECONDS = 0.6   # a held key auto-repeats: presses this close are one press

# X11 modifier masks
SHIFT, LOCK_MASK, CONTROL, MOD1, MOD2, MOD4 = 1, 2, 4, 8, 16, 64
MODIFIERS = {"ctrl": CONTROL, "control": CONTROL, "alt": MOD1, "shift": SHIFT,
             "super": MOD4, "win": MOD4, "meta": MOD4}
MOD_ORDER = (("super", MOD4), ("ctrl", CONTROL), ("alt", MOD1), ("shift", SHIFT))
# Caps Lock and Num Lock change the state of the event: grab every variant
LOCK_VARIANTS = (0, LOCK_MASK, MOD2, LOCK_MASK | MOD2)
KEY_PRESS, GRAB_MODE_ASYNC, BAD_ACCESS = 2, 1, 10


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [keys] {msg}\n")
    except OSError:
        pass


# ================================================================ settings
def parse_combo(text):
    """"ctrl+alt+v" -> (modifier mask, key name), or None if it is not a combination.

    At least one modifier other than Shift is required: a grabbed key never
    reaches the application, so a bare "v" would break typing everywhere.
    """
    parts = [p.strip().lower() for p in text.split("+")]
    if len(parts) < 2 or not all(parts):
        return None
    mask = 0
    for p in parts[:-1]:
        if p not in MODIFIERS:
            return None
        mask |= MODIFIERS[p]
    if not mask & ~SHIFT or parts[-1] in MODIFIERS:
        return None
    return mask, KEY_ALIASES.get(parts[-1], parts[-1])


def combo_text(mask, key):
    """Canonical spelling, e.g. "Super+Shift+V" or "Ctrl+Alt+<"."""
    names = [n.capitalize() for n, m in MOD_ORDER if mask & m]
    label = KEY_LABELS.get(key) or (key.upper() if len(key) == 1 else key.capitalize())
    return "+".join(names + [label])


def read_keys():
    """{action: (mask, key) or None} from the settings file, defaults filled in."""
    spec = dict(DEFAULTS)
    try:
        with open(KEYS_FILE) as f:
            for token in f.read().split():
                action, _, combo = token.partition("=")
                if action in ACTIONS and combo:
                    spec[action] = combo
    except OSError:
        pass
    keys = {}
    for action, combo in spec.items():
        if combo.lower() in NONE_WORDS:
            keys[action] = None
            continue
        keys[action] = parse_combo(combo) or parse_combo(DEFAULTS[action])
    return keys


def write_keys(changes):
    """Save {action: combo text or "none"} over what is in the settings file."""
    spec = {}
    try:
        with open(KEYS_FILE) as f:
            for token in f.read().split():
                action, _, combo = token.partition("=")
                if action in ACTIONS and combo:
                    spec[action] = combo
    except OSError:
        pass
    spec.update(changes)
    with open(KEYS_FILE, "w") as f:
        f.write(" ".join(f"{a}={spec[a]}" for a in ACTIONS if a in spec) + "\n")


def enabled():
    return not os.path.exists(KEYS_OFF)


# ================================================================ watcher process
def running_pid():
    """Pid of the running watcher, or None.

    Read from the lock file and confirmed in /proc. The lock itself is never
    probed: holding it for an instant would make a watcher that is starting
    right then believe another one is running.
    """
    try:
        with open(LOCK) as f:
            pid = int(f.read().strip() or 0)
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"claude_voice_keys" in f.read():
                return pid
    except (OSError, ValueError):
        pass
    return None


def stop_watcher():
    pid = running_pid()
    if not pid:
        return False
    try:
        os.kill(pid, 15)
    except OSError:
        return False
    for _ in range(20):  # wait for it to go: the next one needs the lock and the keys
        if not running_pid():
            break
        time.sleep(0.05)
    return True


def start_watcher():
    """Start the watcher in the background if it should run and is not running."""
    if cinnamon() or not enabled() or not os.environ.get("DISPLAY") or running_pid():
        return
    subprocess.Popen([sys.executable, os.path.abspath(__file__)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# ================================================================ Cinnamon
# Cinnamon keeps custom shortcuts in dconf: a list of ids ("customN", the number is
# required by its settings panel) and, for each id, a name, a command and the keys.
CINNAMON_LIST = ("org.cinnamon.desktop.keybindings", "custom-list")
CINNAMON_SCHEMA = "org.cinnamon.desktop.keybindings.custom-keybinding"
CINNAMON_PATH = "/org/cinnamon/desktop/keybindings/custom-keybindings/{id}/"
CINNAMON_IDS = {"voice": "custom8701", "sound": "custom8702", "repeat": "custom8703"}
CINNAMON_NAMES = {"voice": "Claude Voice: voice on/off",
                  "sound": "Claude Voice: processing sound on/off",
                  "repeat": "Claude Voice: repeat the last audio"}
CINNAMON_MODS = ((CONTROL, "<Control>"), (MOD1, "<Alt>"), (SHIFT, "<Shift>"), (MOD4, "<Super>"))


def cinnamon():
    return ("cinnamon" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
            and shutil.which("gsettings") is not None)


def gsettings(*args):
    r = subprocess.run(["gsettings", *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def cinnamon_list():
    out = gsettings("get", *CINNAMON_LIST) or "[]"
    try:
        return list(ast.literal_eval(out.replace("@as ", "", 1)))
    except (ValueError, SyntaxError):
        return []


def cinnamon_bindings(mask, key):
    """GTK accelerators of a combination, e.g. ["<Shift><Super>m"]."""
    if key.lower().lstrip("f").isdigit() and key.lower().startswith("f"):
        key = key.upper()  # F9
    masks = (mask, mask | SHIFT) if key in SHIFT_OPTIONAL and not mask & SHIFT else (mask,)
    return ["".join(t for m, t in CINNAMON_MODS if one & m) + key for one in masks]


def cinnamon_active():
    """Actions that have a shortcut registered in Cinnamon right now."""
    ids = cinnamon_list()
    return [a for a, i in CINNAMON_IDS.items() if i in ids]


def cinnamon_sync(remove=False):
    """Make Cinnamon's custom shortcuts match the settings (or take ours out)."""
    wanted = {}
    if enabled() and not remove:
        for action, combo in read_keys().items():
            if combo:
                wanted[action] = (CINNAMON_NAMES[action],
                                  f"python3 {os.path.abspath(__file__)} --toggle {action}",
                                  str(cinnamon_bindings(*combo)))
    before = cinnamon_list()
    ids = [i for i in before if i not in CINNAMON_IDS.values() and i != "__dummy__"]
    changed = False
    for action, cid in CINNAMON_IDS.items():
        where = f"{CINNAMON_SCHEMA}:{CINNAMON_PATH.format(id=cid)}"
        if action in wanted:
            ids.append(cid)
            for field, value in zip(("name", "command", "binding"), wanted[action]):
                cur = gsettings("get", where, field) or ""
                if field == "binding":
                    cur = cur.replace("@as ", "", 1)
                elif len(cur) >= 2:
                    cur = cur[1:-1]
                if cur != value:
                    gsettings("set", where, field, value)
                    changed = True
        elif cid in before:
            for field in ("name", "command", "binding"):
                gsettings("reset", where, field)
    if ids != before or changed:
        # Cinnamon only rereads the shortcuts when the list itself changes
        gsettings("set", *CINNAMON_LIST, str(ids + ["__dummy__"]))
        if ids:
            gsettings("set", *CINNAMON_LIST, str(ids))
        else:
            gsettings("reset", *CINNAMON_LIST)
        log("cinnamon shortcuts: " + (", ".join(
            f"{a} {combo_text(*read_keys()[a])}" for a in wanted) or "none"))


def apply():
    """Put the settings into effect, whoever listens for the keys here."""
    stop_watcher()
    if cinnamon():
        cinnamon_sync()
    else:
        start_watcher()


def active():
    """True if something is listening for the shortcuts right now."""
    if cinnamon():
        return bool(cinnamon_active())
    return running_pid() is not None


def remove():
    stop_watcher()
    if cinnamon():
        cinnamon_sync(remove=True)


# ================================================================ actions
def say(text):
    subprocess.run(["python3", HOOK, "--say", text], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cli(*args):
    subprocess.run([CLI, *args], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def toggle(action):
    if action == "repeat":
        r = subprocess.run(["python3", HOOK, "--repeat"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True)
        if r.stdout.strip() == "none":
            say(i18n.t("repeat_none"))
        log("shortcut: repeat" + (" (nothing to repeat)" if r.stdout.strip() == "none" else ""))
        return
    if action == "voice":
        turn_on = os.path.exists(VOICE_OFF)
        cli("on" if turn_on else "off")   # "off" also silences what is playing
        say(i18n.t("on" if turn_on else "off"))
    else:
        turn_on = os.path.exists(SOUND_OFF)
        cli("sound", "on" if turn_on else "off")
        say(i18n.t("key_sound_on" if turn_on else "key_sound_off"))
    log(f"shortcut: {action} {'on' if turn_on else 'off'}")


# ================================================================ X11
class XKeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
                ("state", ctypes.c_uint), ("keycode", ctypes.c_uint),
                ("same_screen", ctypes.c_int)]


class XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("key", XKeyEvent), ("pad", ctypes.c_long * 24)]


class XErrorEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("display", ctypes.c_void_p),
                ("resourceid", ctypes.c_ulong), ("serial", ctypes.c_ulong),
                ("error_code", ctypes.c_ubyte), ("request_code", ctypes.c_ubyte),
                ("minor_code", ctypes.c_ubyte)]


ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(XErrorEvent))


def watch():
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    lockf = open(LOCK, "a+")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # another watcher is already running
    lockf.seek(0)
    lockf.truncate()
    lockf.write(f"{os.getpid()}\n")
    lockf.flush()

    if not enabled() or cinnamon():
        return 0
    lib = ctypes.util.find_library("X11")
    if not lib or not os.environ.get("DISPLAY"):
        log("no X display or libX11: shortcuts unavailable")
        return 1
    x = ctypes.CDLL(lib)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XStringToKeysym.restype = ctypes.c_ulong
    x.XStringToKeysym.argtypes = [ctypes.c_char_p]
    x.XKeysymToKeycode.restype = ctypes.c_ubyte
    x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int]
    x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(XEvent)]
    x.XSetErrorHandler.argtypes = [ERROR_HANDLER]

    dpy = x.XOpenDisplay(None)
    if not dpy:
        log("could not open the X display: shortcuts unavailable")
        return 1
    root = x.XDefaultRootWindow(dpy)

    errors = []
    handler = ERROR_HANDLER(lambda _d, e: errors.append(e.contents.error_code) or 0)
    x.XSetErrorHandler(handler)

    grabbed = {}  # (keycode, mask) -> action
    for action, combo in read_keys().items():
        if combo is None:
            continue
        mask, key = combo
        text = combo_text(mask, key)
        keysym = (x.XStringToKeysym(key.encode())
                  or x.XStringToKeysym(key.upper().encode())
                  or x.XStringToKeysym(key.capitalize().encode()))
        keycode = x.XKeysymToKeycode(dpy, keysym) if keysym else 0
        if not keycode:
            log(f"{action}: no key named \"{key}\" on this keyboard ({text})")
            continue
        masks = {mask, mask | SHIFT} if key in SHIFT_OPTIONAL else {mask}
        del errors[:]
        for m in masks:
            for extra in LOCK_VARIANTS:
                x.XGrabKey(dpy, keycode, m | extra, root, 0, GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
        x.XSync(dpy, 0)
        if BAD_ACCESS in errors:
            log(f"{action}: {text} is already taken by another program; pick another one")
            continue
        for m in masks:
            grabbed[(keycode, m)] = action
        log(f"{action}: {text}")
    if not grabbed:
        return 1

    last = {}
    event = XEvent()
    watched = CONTROL | MOD1 | SHIFT | MOD4
    while True:
        x.XNextEvent(dpy, ctypes.byref(event))  # the process ends with the X session
        if event.type != KEY_PRESS:
            continue
        action = grabbed.get((event.key.keycode, event.key.state & watched))
        if not action:
            continue
        # server time of the press, in ms: presses that piled up while the last
        # toggle was running are still told apart from a held key
        now = event.key.time
        repeat = now - last.get(action, -10 ** 9) < REPEAT_SECONDS * 1000
        last[action] = now
        if repeat:
            continue
        try:
            toggle(action)
        except Exception as e:  # noqa: BLE001
            log(f"shortcut {action} failed: {e}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        for a, c in read_keys().items():
            print(a, combo_text(*c) if c else "none")
        print("enabled" if enabled() else "disabled",
              "cinnamon" if cinnamon() else "x11",
              "active" if active() else "inactive")
        sys.exit(0)
    if sys.argv[1:2] == ["--toggle"] and sys.argv[2:] and sys.argv[2] in ACTIONS:
        # run by the desktop on every press: a held key repeats, so count it once
        stamp = f"{HOME}/.cache/claude-voice-key-{sys.argv[2]}"
        try:
            repeat = time.time() - os.path.getmtime(stamp) < REPEAT_SECONDS
        except OSError:
            repeat = False
        os.makedirs(os.path.dirname(stamp), exist_ok=True)
        open(stamp, "w").close()
        if not repeat:
            toggle(sys.argv[2])
        sys.exit(0)
    if sys.argv[1:] == ["--apply"]:
        apply()
        sys.exit(0)
    if sys.argv[1:] == ["--remove"]:
        remove()
        sys.exit(0)
    sys.exit(watch())
