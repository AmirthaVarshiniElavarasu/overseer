"""
Render the Overseer launch film: 1920x1080, 30 fps, with an original synthesized score.

    python -m scripts.film.capture http://127.0.0.1:7799 admin admin123   # UI stills, once
    python -m scripts.film.render                                          # → demo_video/overseer-launch.mp4
    python -m scripts.film.render --stills 5 12 30 45 62 70 78             # contact sheet only

Every frame is a pure function of time (film.html render(t)), so each render is identical.
"""
import argparse
import subprocess
import wave
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
OUT = HERE.parent.parent / "demo_video"
FPS, RATE = 30, 44100


# ── Score ────────────────────────────────────────────────────────────────────

def _env(t, a, b, rise=.01, fall=.3):
    """1 inside [a, b] with linear edges."""
    return np.clip((t - a) / rise, 0, 1) * np.clip((b - t) / fall, 0, 1)


def _lowpass(x, k):
    """One-pole low-pass; k near 0 is darker."""
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):
        acc += k * (v - acc)
        y[i] = acc
    return y


def _hit(t, at, freq=48, decay=1.2, amp=1.0):
    """A low drum hit with a falling pitch."""
    on = t >= at
    d = np.clip(t - at, 0, None)
    phase = 2 * np.pi * (freq * d + 30 * (1 - np.exp(-d * 18)) / 18)
    return np.where(on, amp * np.sin(phase) * np.exp(-d * (3 / decay)), 0)


def score(duration: float) -> np.ndarray:
    rng = np.random.default_rng(42)
    n = int(duration * RATE)
    t = np.arange(n) / RATE
    out = np.zeros(n)

    # Pad: a dark chord that swells at the title and resolves to major at the end.
    level = (np.clip(t / 5, 0, 1) * (1 - 0.55 * _env(t, 22, 28, 1.5, 1.0))
             * (1 + 0.5 * _env(t, 29.5, 66, 1.5, 3)) * np.clip((duration - t) / 4, 0, 1))
    third = np.where(t < 74, 174.61, 185.0)                       # F3 → F#3 for the end card
    for f, a in [(73.42, .32), (110.0, .22), (146.83, .16), (220.0, .07)]:
        lfo = 1 + 0.003 * np.sin(2 * np.pi * 0.11 * t + f)
        out += a * level * (np.sin(2 * np.pi * f * lfo * t) + 0.5 * np.sin(2 * np.pi * f * 1.004 * t))
    out += 0.12 * level * np.sin(2 * np.pi * np.cumsum(third) / RATE)

    # Heartbeat under the documents.
    for beat in np.arange(9.4, 21.6, 0.82):
        out += _hit(t, beat, 52, 0.5, 0.55) + _hit(t, beat + 0.2, 48, 0.4, 0.3)

    # A clock ticking while the problem is stated.
    for tick in np.arange(22.3, 27.9, 0.5):
        d = np.clip(t - tick, 0, 0.03)
        out += np.where((t >= tick) & (t < tick + 0.03), 0.18 * np.sin(2 * np.pi * 3200 * d) * np.exp(-d * 160), 0)

    # Riser into the title, then the gate lands.
    rise = _env(t, 25.8, 29.55, 3.6, 0.02)
    noise = _lowpass(rng.standard_normal(n) * rise, 0.08)
    sweep = np.sin(2 * np.pi * np.cumsum(180 + 520 * np.clip((t - 25.8) / 3.7, 0, 1)) / RATE)
    out += 0.5 * noise + 0.18 * rise * sweep
    out += _hit(t, 29.55, 42, 2.4, 1.4)
    burst = _env(t, 29.55, 30.4, 0.002, 0.8) * rng.standard_normal(n)
    out += 0.35 * _lowpass(burst, 0.25)

    # Soft chimes on each product beat and on the permit.
    for at, f in [(35, 880.0), (41, 987.77), (47, 880.0), (53, 1174.66), (61.5, 659.25)]:
        d = np.clip(t - at, 0, None)
        bell = np.sin(2 * np.pi * f * d) + 0.4 * np.sin(2 * np.pi * f * 2.76 * d)
        out += np.where(t >= at, 0.09 * bell * np.exp(-d * 2.2), 0)

    # Hits for the proof numbers, and the end card.
    for at in (66.7, 69.2, 71.6):
        out += _hit(t, at, 50, 1.0, 0.9)
    out += _hit(t, 74.0, 40, 3.0, 1.1)

    out /= np.max(np.abs(out)) * 1.12
    stereo = np.stack([out, np.roll(out, 220)], axis=1)          # a little width
    return (stereo * 32767).astype(np.int16)


def write_wav(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())


# ── Picture ──────────────────────────────────────────────────────────────────

def frames(times=None):
    """Yield (t, jpeg bytes) for each requested time, or for the whole film."""
    with sync_playwright() as p:
        page = p.chromium.launch(args=["--allow-file-access-from-files"]).new_page(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page.goto((HERE / "film.html").as_uri())
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(500)
        duration = page.evaluate("window.DURATION")
        times = times if times is not None else [i / FPS for i in range(int(duration * FPS))]
        for i, t in enumerate(times):
            page.evaluate("([t, f]) => render(t, f)", [t, i])
            yield t, page.screenshot(type="jpeg", quality=93)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", nargs="*", type=float, help="write a contact sheet at these times instead")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    if args.stills:
        shots = []
        for t, jpg in frames(args.stills):
            path = OUT / f"film-{t:05.1f}.jpg"
            path.write_bytes(jpg)
            shots.append(path)
        print("\n".join(map(str, shots)))
        return

    audio = OUT / "overseer-launch.wav"
    video = OUT / "overseer-launch.mp4"
    ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS),
                           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "19", "-pix_fmt", "yuv420p",
                           str(OUT / "_picture.mp4")], stdin=subprocess.PIPE)
    count = 0
    for _, jpg in frames():
        ff.stdin.write(jpg)
        count += 1
    ff.stdin.close()
    ff.wait()
    write_wav(audio, score(count / FPS))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(OUT / "_picture.mp4"), "-i", str(audio),
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
                    str(video)], check=True)
    (OUT / "_picture.mp4").unlink()
    print(video)


if __name__ == "__main__":
    main()
