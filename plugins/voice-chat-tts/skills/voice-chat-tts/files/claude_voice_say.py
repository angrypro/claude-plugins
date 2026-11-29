"""Read text from stdin and write PCM s16le mono 24 kHz audio to stdout (Kokoro).

Usage: echo "text" | claude_voice_say.py ["VOICE [options]"] [speed]

VOICE: a name (af_heart, pf_dora, ef_dora, ...) or a weighted mix,
       e.g. "pm_alex:0.7+pf_dora:0.3". Without it, the default voice of the
       user language. The language (accent) is the user language (claude-voice lang).
Options (space separated, after the voice) to reduce hiss:
  cut=DB     attenuate treble above 'fc' by DB decibels (e.g. cut=8)
  fc=HZ      frequency where the cut starts (default 4500)
  gate=DB    lower the parts without speech by DB decibels (e.g. gate=15)
  speed=X    speech speed (1.0 normal, 1.1 faster, 0.9 slower)
Example: "pm_alex cut=8 gate=15"
"""
import asyncio
import os
import sys

import numpy as np
from kokoro_onnx import Kokoro

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import claude_voice_i18n as i18n  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 24000


def parse_spec(spec):
    tokens = spec.split()
    voice = tokens[0] if tokens else i18n.default_voice()
    opts = {}
    for t in tokens[1:]:
        k, _, v = t.partition("=")
        opts[k] = float(v)
    return voice, opts


def voice_style(kokoro, voice):
    if "+" not in voice and ":" not in voice:
        return voice
    parts = []
    for item in voice.split("+"):
        name, _, w = item.partition(":")
        parts.append((name.strip(), float(w or 1)))
    total = sum(w for _, w in parts)
    return sum(kokoro.get_voice_style(n) * (w / total) for n, w in parts)


def treble_cut(x, cut_db, fc):
    """Gently attenuate frequencies above fc (treble shelf)."""
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    floor = 10 ** (-cut_db / 20)
    t = np.clip((f - fc) / 1500, 0, 1)            # 1.5 kHz transition
    gain = 1 - (1 - floor) * (0.5 - 0.5 * np.cos(np.pi * t))
    return np.fft.irfft(spec * gain, n)


def noise_gate(x, gate_db, frame=240):
    """Lower the volume of very quiet stretches (pauses between words)."""
    n = len(x) // frame * frame
    if n == 0:
        return x
    rms = np.sqrt((x[:n].reshape(-1, frame) ** 2).mean(1)) + 1e-9
    thr = max(np.percentile(rms, 90) * 10 ** (-30 / 20), 1e-4)  # 30 dB below speech
    g = np.where(rms > thr, 1.0, 10 ** (-gate_db / 20))
    k = np.ones(5) / 5                                # smooth (avoids clicks)
    g = np.convolve(np.pad(g, 2, mode="edge"), k, mode="valid")
    gain = np.interp(np.arange(len(x)), np.arange(len(g)) * frame + frame / 2, g)
    return x * gain


async def main():
    spec = (sys.argv[1] if len(sys.argv) > 1 else "") or i18n.default_voice()
    speed = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
    text = sys.stdin.read().strip()
    if not text:
        return
    voice, opts = parse_spec(spec)
    speed = opts.get("speed", speed)
    kokoro = Kokoro(f"{HERE}/kokoro-v1.0.onnx", f"{HERE}/voices-v1.0.bin")
    style = voice_style(kokoro, voice)
    out = sys.stdout.buffer
    async for samples, _sr in kokoro.create_stream(text, voice=style,
                                                   speed=speed, lang=i18n.kokoro_lang()):
        x = samples.astype(np.float64)
        if opts.get("cut"):
            x = treble_cut(x, opts["cut"], opts.get("fc", 4500))
        if opts.get("gate"):
            x = noise_gate(x, opts["gate"])
        out.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        out.flush()


if __name__ == "__main__":
    asyncio.run(main())
