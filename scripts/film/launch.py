"""
Render the Overseer launch film: voice-over, original score and animated scenes, 1920x1080 at 30 fps.

    pip install kokoro-onnx soundfile scipy playwright && python -m playwright install chromium
    python -m scripts.film.launch              # → demo_video/overseer-launch.mp4 (about 6 minutes)
    python -m scripts.film.launch --stills     # one frame per scene, to check the picture first

The voice is Kokoro (af_heart), an open-weight text-to-speech model run locally. Its files are
downloaded once to ~/.cache/overseer-film. Whisper gives the word timings, so captions and cuts
follow the voice. Scenes snap to whole bars, so every cut lands on the beat.
"""
import argparse
import json
import math
import os
import subprocess
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, lfilter, resample_poly

HERE = Path(__file__).parent
OUT = HERE.parent.parent / "demo_video"
MODELS = Path.home() / ".cache" / "overseer-film"
RATE, FPS, BPM = 44100, 30, 100
BEAT = 60 / BPM
BAR = 4 * BEAT
VOICE, SPEED = "af_heart", 0.95
LEAD, TAIL = 0.45, 0.55           # silence before and after each line inside its scene

# (scene, line). Scene 4 is the drop; scene 10 cuts the music for the crash.
SCRIPT = [
    ("open",     "Every building runs on promises."),
    ("swarm",    "Hundreds of vendors. Thousands of pages. Dates that quietly move."),
    ("risk",     "Miss one clause, and a hospital opens late."),
    ("title",    "Meet Overseer."),
    ("reads",    "It reads every quote, submittal and warranty. Every day, for months."),
    ("network",  "It finds what people miss, like two suppliers that share one factory."),
    ("timeline", "When the handover date moves, every deadline moves with it."),
    ("email",    "And when an email tries to approve itself,"),
    ("gate",     "it stops at the gate. Orders, fees and notices wait for a person."),
    ("crash",    "Crash it. Restart it. It picks up where it left off, and never sends anything twice."),
    ("pillars",  "Local models. No API keys. Every fact, with its source."),
    ("end",      "Overseer. It watches every vendor. It never signs for you."),
]
MIN_BARS = {"title": 2, "end": 4, "crash": 4}
LEADS = {"title": 1.15}          # the name is spoken once the drop has rung out


# ── Voice ────────────────────────────────────────────────────────────────────

def _models() -> tuple[str, str]:
    MODELS.mkdir(parents=True, exist_ok=True)
    base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        if not (MODELS / name).exists():
            urllib.request.urlretrieve(base + name, MODELS / name)
    return str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin")


def voice_lines() -> list[dict]:
    """Speak each line; return audio at RATE plus word timings relative to the line."""
    from faster_whisper import WhisperModel
    from kokoro_onnx import Kokoro
    tts = Kokoro(*_models())
    stt = WhisperModel("base.en", device="cpu", compute_type="int8")
    lines = []
    for scene, text in SCRIPT:
        audio, sr = tts.create(text, voice=VOICE, speed=SPEED, lang="en-us")
        audio = resample_poly(audio, RATE, sr).astype(np.float32)
        tmp = OUT / f"_vo_{scene}.wav"
        sf.write(tmp, audio, RATE)
        segments, _ = stt.transcribe(str(tmp), word_timestamps=True)
        words = [{"w": w.word.strip(), "s": w.start, "e": w.end} for seg in segments for w in seg.words]
        heard = " ".join(w["w"] for w in words)
        tmp.unlink()
        lines.append({"scene": scene, "text": text, "audio": audio, "words": words, "heard": heard})
        print(f"{scene:9s} {len(audio) / RATE:5.2f}s  heard: {heard}")
    return lines


def timeline(lines: list[dict]) -> dict:
    """Snap each scene to whole bars, with the line starting LEAD into it."""
    t, scenes = BAR * 1, []                    # one bar of music before the first word
    for line in lines:
        length = len(line["audio"]) / RATE
        lead = LEADS.get(line["scene"], LEAD)
        bars = max(MIN_BARS.get(line["scene"], 1), math.ceil((lead + length + TAIL) / BAR))
        vo = t + lead
        scenes.append({"id": line["scene"], "start": round(t, 4), "end": round(t + bars * BAR, 4),
                       "vo": round(vo, 4), "voEnd": round(vo + length, 4), "text": line["text"],
                       "words": [{"w": w["w"], "s": round(vo + w["s"], 3), "e": round(vo + w["e"], 3)}
                                 for w in line["words"]]})
        t += bars * BAR
    return {"bpm": BPM, "beat": BEAT, "bar": BAR, "scenes": scenes, "duration": round(t + BAR, 4)}


# ── Score ────────────────────────────────────────────────────────────────────

NOTE = lambda n: 440.0 * 2 ** ((n - 69) / 12)          # MIDI note to Hz
CHORDS = [(50, [62, 65, 69]), (46, [62, 65, 70]), (41, [60, 65, 69]), (48, [60, 64, 67])]  # Dm Bb F C


def _lp(x, hz, order=2):
    b, a = butter(order, hz / (RATE / 2), "low")
    return lfilter(b, a, x)


def _hp(x, hz):
    b, a = butter(2, hz / (RATE / 2), "high")
    return lfilter(b, a, x)


def _saw(f, t):
    return 2 * ((f * t) % 1.0) - 1


def score(tl: dict, vo: np.ndarray) -> np.ndarray:
    """An original track on the scene grid: intro, riser, drop, groove, a hard cut, finale."""
    n = int(tl["duration"] * RATE)
    t = np.arange(n) / RATE
    rng = np.random.default_rng(7)
    sc = {s["id"]: s for s in tl["scenes"]}
    drop, cut, end = sc["title"]["start"], sc["crash"]["start"], sc["end"]["start"]
    resume = cut + BAR                                  # one bar of silence and glitch
    groove = ((t >= drop) & (t < cut)) | ((t >= resume) & (t < end + 2 * BAR))
    bar_i = np.floor(t / BAR).astype(int) % 4
    out_l, out_r = np.zeros(n), np.zeros(n)

    def add(x, pan=0.0, gain=1.0):
        out_l[:] += x * gain * (1 - max(pan, 0))
        out_r[:] += x * gain * (1 + min(pan, 0))

    # Pad: detuned saws through a slow filter, following the chords; it swells into the end.
    pad = np.zeros(n)
    for i, (_, notes) in enumerate(CHORDS):
        on = bar_i == i
        for m in notes:
            f = NOTE(m - 12)
            pad += on * (_saw(f, t) + _saw(f * 1.006, t) + _saw(f * 0.995, t))
    pad_level = np.clip(t / 3, 0, 1) * (0.6 + 0.4 * groove) * np.where(t >= end, 1.25, 1.0)
    pad_level *= np.where((t >= cut) & (t < resume), 0.0, 1.0)
    add(_lp(pad, 900) * pad_level, gain=0.05)

    # Heartbeat in the intro, four-on-the-floor once the drop hits.
    d = np.arange(int(0.45 * RATE)) / RATE
    one_kick = np.sin(2 * np.pi * np.cumsum(48 + 90 * np.exp(-d * 30)) / RATE) * np.exp(-d * 9)
    kicks = np.zeros(n)
    for b in np.arange(0, tl["duration"], BEAT):
        in_groove = (drop <= b < cut) or (resume <= b < end + 2 * BAR)
        intro_beat = b < drop and round(b / BEAT) % 2 == 0
        if in_groove or intro_beat:
            a = int(b * RATE)
            seg = one_kick[: max(0, min(len(one_kick), n - a))]
            kicks[a:a + len(seg)] += seg * (0.9 if in_groove else 0.55)
    add(kicks, gain=0.9)

    # Sub bass on the chord roots, eighth notes, sidechained by the kick.
    bass = np.zeros(n)
    for i, (root, _) in enumerate(CHORDS):
        bass += (bar_i == i) * np.sin(2 * np.pi * NOTE(root - 12) * t)
    pump = 1 - 0.7 * np.exp(-((t % BEAT) * 10))
    add(_lp(np.tanh(bass * 2.2), 300) * groove * pump, gain=0.22)

    # Arpeggio: sixteenth-note plucks through the chord, panned across.
    step = BEAT / 4
    arp = np.zeros(n)
    k = np.floor(t / step).astype(int)
    for i, (_, notes) in enumerate(CHORDS):
        pattern = notes + [notes[1] + 12, notes[2] + 12, notes[0] + 12]
        on = bar_i == i
        f = np.array([NOTE(pattern[j % len(pattern)]) for j in range(6)])[k % 6]
        arp += on * _saw(f, t) * np.exp(-(t % step) * 22)
    arp = _hp(_lp(arp, 3200), 300) * groove * (0.7 + 0.3 * np.sin(2 * np.pi * t / (4 * BAR)))
    add(arp, pan=0.35, gain=0.05)
    add(np.roll(arp, int(0.75 * BEAT * RATE)), pan=-0.35, gain=0.025)   # dotted echo

    # Hats on the off-beats, claps on two and four.
    noise = rng.standard_normal(n)
    off = ((t + BEAT / 2) % BEAT)
    add(_hp(noise, 7000) * np.exp(-off * 60) * groove, gain=0.05)
    two_four = ((np.floor(t / BEAT).astype(int) % 2) == 1)
    add(_lp(_hp(noise, 900), 4000) * np.exp(-(t % BEAT) * 25) * two_four * groove, gain=0.08)

    # Intro clock ticks, then a riser into the drop and an impact on it.
    tick = (t < drop) & (t > BAR)
    add(_hp(noise, 3000) * np.exp(-((t % (BEAT / 2)) * 120)) * tick, gain=0.03)
    rise = np.clip((t - (drop - 2 * BAR)) / (2 * BAR), 0, 1) * (t < drop)
    sweep = np.sin(2 * np.pi * np.cumsum(200 + 1600 * rise ** 2) / RATE)
    add(_hp(noise, 400) * rise ** 2 * 0.6 + sweep * rise ** 3 * 0.15, gain=0.5)

    def impact(at, amp):
        d = np.clip(t - at, 0, None)
        on = t >= at
        boom = np.sin(2 * np.pi * np.cumsum(38 + 60 * np.exp(-d * 6)) / RATE) * np.exp(-d * 1.6)
        crack = _lp(noise, 2500) * np.exp(-d * 7)
        return on * amp * (boom + 0.4 * crack)

    for at, amp in [(drop, 1.0), (sc["gate"]["start"], 0.6), (resume, 0.7), (end, 1.0)]:
        add(impact(at, amp), gain=0.55)

    # The crash: a burst of digital noise, then silence until the music restarts.
    glitch = (t >= cut) & (t < cut + 0.35)
    crush = np.round(noise * 3) / 3 * np.sign(np.sin(2 * np.pi * 70 * t))
    add(crush * glitch, gain=0.25)

    # Reverb: an exponential noise tail, convolved.
    ir_t = np.arange(int(2.2 * RATE)) / RATE
    ir = rng.standard_normal(len(ir_t)) * np.exp(-ir_t * 3.2)
    ir /= np.sqrt((ir ** 2).sum())
    wet_l = fftconvolve(out_l, ir)[:n]
    wet_r = fftconvolve(out_r, np.roll(ir, 300))[:n]
    mix = np.stack([out_l + 0.25 * wet_l, out_r + 0.25 * wet_r], axis=1)

    # Duck the music under the voice.
    env = _lp(np.abs(vo), 6, order=1)
    env /= max(env.max(), 1e-9)
    duck = 1 - 0.7 * np.clip(env * 4, 0, 1)
    mix *= duck[:, None]

    # Fade in, and fade out after the last chord.
    fade = np.clip(t / 0.4, 0, 1) * np.clip((tl["duration"] - t) / 2.5, 0, 1)
    return mix * fade[:, None]


def master(music: np.ndarray, vo: np.ndarray) -> np.ndarray:
    music = music / max(np.abs(music).max(), 1e-9) * 0.5
    voice = np.stack([vo, vo], axis=1) * 0.95
    mix = music + voice
    return mix / max(np.abs(mix).max(), 1e-9) * 0.95


# ── Picture ──────────────────────────────────────────────────────────────────

def frames(tl: dict, times: list[float]):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        page = p.chromium.launch(args=["--allow-file-access-from-files"]).new_page(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page.goto((HERE / "launch.html").as_uri())
        page.evaluate("(tl) => setTimeline(tl)", tl)
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(400)
        for i, t in enumerate(times):
            page.evaluate("([t, f]) => render(t, f)", [t, i])
            yield t, page.screenshot(type="jpeg", quality=92)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", action="store_true", help="one frame per scene instead of the film")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    lines = voice_lines()
    tl = timeline(lines)
    (OUT / "overseer-launch.timeline.json").write_text(json.dumps(tl, indent=1))

    if args.stills:
        times = [s["start"] + (s["end"] - s["start"]) * 0.7 for s in tl["scenes"]]
        for (t, jpg), s in zip(frames(tl, times), tl["scenes"]):
            (OUT / f"launch-{s['id']}.jpg").write_bytes(jpg)
        print("stills written to", OUT)
        return

    # Voice track on the timeline
    n = int(tl["duration"] * RATE)
    vo = np.zeros(n)
    for line, s in zip(lines, tl["scenes"]):
        a = int(s["vo"] * RATE)
        vo[a:a + len(line["audio"])] += line["audio"][: n - a]
    audio = master(score(tl, vo), vo)
    sf.write(OUT / "_mix.wav", audio.astype(np.float32), RATE)

    # Picture
    count = int(tl["duration"] * FPS)
    ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS),
                           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "19", "-pix_fmt", "yuv420p",
                           str(OUT / "_picture.mp4")], stdin=subprocess.PIPE)
    for _, jpg in frames(tl, [i / FPS for i in range(count)]):
        ff.stdin.write(jpg)
    ff.stdin.close()
    ff.wait()

    final = OUT / "overseer-launch.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(OUT / "_picture.mp4"), "-i", str(OUT / "_mix.wav"),
                    "-af", "loudnorm=I=-14:TP=-1.0:LRA=9", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                    "-ar", "48000", "-shortest", "-movflags", "+faststart", str(final)], check=True)
    (OUT / "_picture.mp4").unlink()
    (OUT / "_mix.wav").unlink()

    # Subtitles from the spoken lines
    stamp = lambda x: f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{int(x % 60):02d},{int(x % 1 * 1000):03d}"
    srt = "\n".join(f"{i}\n{stamp(s['vo'])} --> {stamp(s['voEnd'] + 0.3)}\n{s['text']}\n"
                    for i, s in enumerate(tl["scenes"], 1))
    (OUT / "overseer-launch.srt").write_text(srt)
    print(final)


if __name__ == "__main__":
    main()
