# Overseer product tour (about 6 minutes)

A narrated screen recording made with ndemo from `overseer-tour.yaml`.

## How it stays repeatable

- `reset.sh` gives each take a clean app on port 7790: it copies `fixtures/base`
  (users, Project Alpha, its six documents, one junior on the team) into `state-7790/`
  and restarts the server in demo mode. Mail goes only to the simulated inbox.
- In demo mode, every model reply is looked up in `demo_cache/cache.json` by the hash of
  its prompt (Rule 10). Jobs replay in seconds instead of running about an hour on this
  laptop's GPU. Anything not in the cache is sent to the live models and then saved.
- `stage.py warm` runs the video's two jobs once, live, on a separate server (port 7799),
  so their replies are in the cache before recording. The job names, instruction and
  answer in `stage.py` must match what the playbook types, or the prompts differ and the
  video falls back to the slow live models.

## Steps

```bash
# 1. once: the starting state (fixtures/base) — only if it is missing
bash demo/overseer-tour/reset.sh none
OVERSEER_DB=$PWD/demo/overseer-tour/state-7790/overseer.db \
    .venv/bin/python demo/overseer-tour/stage.py base
bash demo/overseer-tour/reset.sh --stop
cp -r demo/overseer-tour/state-7790 demo/overseer-tour/fixtures/base

# 2. once: save the jobs' model replies (about an hour)
DEMO_PORT=7799 bash demo/overseer-tour/reset.sh base
DEMO_PORT=7799 .venv/bin/python demo/overseer-tour/stage.py warm
DEMO_PORT=7799 bash demo/overseer-tour/reset.sh --stop

# 3. record (ndemo needs the server up before it opens the page)
bash demo/overseer-tour/reset.sh base
ndemo play   $PWD/demo/overseer-tour/overseer-tour.yaml      # watch it, no audio
ndemo render $PWD/demo/overseer-tour/overseer-tour.yaml      # demo.mp4 with voice-over
```

The voice-over uses ElevenLabs (`ELEVENLABS_API_KEY` in your shell). The audio for each
scene is saved in `audio/` and only regenerated when that scene's narration changes.
