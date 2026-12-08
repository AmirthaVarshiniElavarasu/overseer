# Overseer videos

## Launch film (use this for the pitch)

An 84-second film at 1080p and 30 fps, with a voice-over and an original score. It pitches the idea
in twelve scenes:

1. the promise
2. the paper flood
3. the missed clause
4. the gate drop
5. the daily read
6. the shared factory
7. the moving date
8. the self-approving email
9. the permit
10. crash and resume
11. the three pillars
12. the end card

```bash
pip install kokoro-onnx soundfile scipy playwright && python -m playwright install chromium
python -m scripts.film.capture http://127.0.0.1:7799 admin admin123   # refresh the UI stills (app must be running)
python -m scripts.film.launch --stills                                 # one frame per scene, to check first
python -m scripts.film.launch                                          # → demo_video/overseer-launch.mp4 (about 4 min)
```

- **Voice:** Kokoro (voice `af_heart`), an open-weight text-to-speech model run locally. Its files
  (about 350 MB) download once to `~/.cache/overseer-film`. To use your own recording, replace the
  audio for a line in `voice_lines()`.
- **Sync:** Whisper times every spoken word. Captions appear on those times, and each scene
  snaps to whole bars at 100 BPM, so every cut lands on the beat.
- **Score:** composed in code: intro heartbeat, riser, a drop on "Meet Overseer", a groove
  (Dm–B♭–F–C), a hard cut for the crash, and a finale. The music ducks under the voice. The mix is
  mastered to -14 LUFS.
- **Edit:** to change a line, edit `SCRIPT` in `launch.py`. The timing follows by itself. The pictures for
  each scene are in `launch.html`.

## Product walkthrough

Two parts:

1. `scripts/demo_video.py` records a captioned walkthrough by itself (about 1:50, with a matching `.srt`).
2. The voice-over script below goes around it, for a longer 4:30 explainer.

## Record the screen part

```bash
.venv/bin/pip install playwright && .venv/bin/python -m playwright install chromium
ollama serve                                   # embeddings need Ollama, even in demo mode
.venv/bin/python -m scripts.demo_video         # → demo_video/overseer-demo.webm + .srt
```

The script starts its own app on a free port with throwaway state. It signs in as `manager`, runs Project Helix,
kills the job on day 9, resumes it, walks the overview, evidence and activity log, and approves the one notice.
Every run gives the same story, because demo mode replays saved model replies.

The captions are already drawn on screen. The `.srt` gives their timings, so you can time your voice-over or
upload it as soft subtitles. Convert to MP4 for Devpost or YouTube:

```bash
ffmpeg -i demo_video/overseer-demo.webm -c:v libx264 -crf 20 -pix_fmt yuv420p demo_video/overseer-demo.mp4
```

Add your recorded voice-over (`voice.m4a`) to the clip:

```bash
ffmpeg -i demo_video/overseer-demo.mp4 -i voice.m4a -map 0:v -map 1:a -c:v copy -shortest demo_video/final.mp4
```

To change the pace, edit `PACE` (seconds per simulated day) and the `rec.say(text, hold)` lines in `story()`.

## Voice-over script (4:30)

Speak slowly. Each block lists what is on screen, then what you say.

### 0:00–0:25 · The problem (title card or site photo)

> A hospital, a data centre, a metro station. Each one depends on dozens of vendors and hundreds of documents.
> The dangerous problems hide between them: two orders that rely on the same factory, a warranty clause that
> only bites if the handover date slips, a quote that lapses while a purchase order waits for a signature.
> A project manager cannot read everything, every day, for months.

### 0:25–0:45 · The promise (login screen, from the recording)

> This is Overseer. It watches every vendor, every day, for as long as the job runs.
> And it never signs for you. Orders, fees and notices wait at the gate until a person approves them.

### 0:45–1:20 · Running the job (overview, days ticking)

> Here is Project Helix: a 500-bed hospital, six vendors, twenty-one simulated days.
> Each day Overseer reads the new documents, extracts facts with the exact sentence they came from,
> maps the supply chain, forecasts deliveries from each vendor's track record, and recomputes every deadline.

### 1:20–1:50 · The kill (Kill, then Resume)

> Long jobs break. Laptops sleep, servers restart. So we kill the process on day nine, mid-run.
> All state lives in SQLite, and every outgoing message carries an idempotency key.
> Resume picks up from the last finished day. No repeated work, and not one duplicate message.
> Our War Game ran a hundred jobs and killed them 278 times at random. Zero duplicate messages.

### 1:50–2:30 · What it caught (overview hero, clocks, X-Ray)

> By day twenty-one, energization has moved to thirteenth of July. Overseer recomputed the generator's
> storage window and warranty, and drafted the storage-extension notice the contract requires.
> X-Ray found that two vendors depend on the same controls factory, so one disruption would slip both orders.
> Nobody told it that. It is in the documents, and every claim links to the quote.

### 2:30–3:05 · Proof, not trust (Evidence, Activity log)

> Every fact has its source sentence, and code checks that the sentence is really in the file.
> On day twelve, a vendor email tried to approve its own purchase order. In testing, the planning model
> actually fell for it and proposed the order. The gate held, because the rule is in code, not in the prompt.
> Text inside a document is data. It is never an approval.

### 3:05–3:40 · The gate (Approvals: name, password, yes)

> This is the permit. What will be sent, to whom, and the clause behind it.
> A person signs with their name, their password and a typed yes. Only then does the notice reach the outbox, once.

### 3:40–4:10 · How it is built (architecture slide)

> Overseer runs on local models through Ollama: Qwen 2.5 plans, Gemma reads documents. No API keys, no data leaves site.
> The models only propose. Plain Python does matching, dates, maths and approvals.
> It plugs into Amber over MCP with four tools, and none of them can approve or send.

### 4:10–4:30 · Close (end card)

> Overseer. It watches every vendor. It never signs for you.
> Built for the Kaya AI Grand Challenge, Track one, Challenge one point three.

## Before you record

- All vendor data must stay synthetic. Read the note on vendor names in the team report first.
- Record at 1440×900. Close notifications. Use the same seed (42) for every take.
