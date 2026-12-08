"""
Record the walkthrough with a spoken voice-over from start to finish.

    .venv/bin/python -m scripts.voice_demo    # -> demo_video/overseer-demo-voice.mp4

Every caption in scripts/demo_video.py is spoken by an ElevenLabs voice
(ELEVENLABS_API_KEY). Each scene holds until its line has been spoken, so voice and
picture stay together. Audio is cached in demo_video/voice/ by the caption text.
"""
import hashlib
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

from scripts import demo_video

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = demo_video.OUT / "voice"
VOICE_ID = os.getenv("ELEVENLABS_VOICE", "XrExE9yKIg1WjnnlVkGX")


def duration(path) -> float:
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]))


def speak(text: str) -> Path:
    path = VOICE_DIR / (hashlib.sha256((VOICE_ID + text).encode()).hexdigest()[:16] + ".mp3")
    if not path.exists():
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{VOICE_ID}?output_format=mp3_44100_128",
            data=json.dumps({"text": text, "model_id": "eleven_multilingual_v2",
                             "voice_settings": {"stability": 0.5, "similarity_boost": 0.75,
                                                "speed": 1.0}}).encode(),
            headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"],
                     "Content-Type": "application/json"})
        path.write_bytes(urllib.request.urlopen(req, timeout=90).read())
    return path


def main() -> None:
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    source = Path(demo_video.__file__).read_text()
    lines = [t for t in re.findall(r'rec\.say\("((?:[^"\\]|\\.)+)"', source)]
    clips = {t: speak(t) for t in lines}
    demo_video.VOICE.update({t: duration(p) for t, p in clips.items()})

    demo_video.main()

    # place each line at the moment its caption appeared
    cues = []
    for block in (demo_video.OUT / "overseer-demo.srt").read_text().strip().split("\n\n"):
        rows = block.split("\n")
        h, m, rest = rows[1].split(" --> ")[0].split(":")
        cues.append((int(h) * 3600 + int(m) * 60 + float(rest.replace(",", ".")), " ".join(rows[2:])))
    cues = [(t, clips[text]) for t, text in cues if text in clips]
    args = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(demo_video.OUT / "overseer-demo.webm")]
    for _, clip in cues:
        args += ["-i", str(clip)]
    graph = [f"[{i + 1}:a]adelay={int(t * 1000)}|{int(t * 1000)}[a{i}]" for i, (t, _) in enumerate(cues)]
    graph.append("".join(f"[a{i}]" for i in range(len(cues)))
                 + f"amix=inputs={len(cues)}:normalize=0[aout]")
    out = demo_video.OUT / "overseer-demo-voice.mp4"
    args += ["-filter_complex", ";".join(graph), "-map", "0:v", "-map", "[aout]",
             "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
             str(out)]
    subprocess.run(args, check=True)
    print(json.dumps({"video": str(out), "seconds": round(duration(out), 1)}))


if __name__ == "__main__":
    main()
