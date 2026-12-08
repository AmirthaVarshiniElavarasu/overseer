# Overseer

A procurement agent for work that takes days. It runs a 21-day job, survives being killed,
never sends the same message twice, and never takes an irreversible action without a person.

Built for the Kaya AI Grand Challenge 2026, Track 01, Challenge 1.3.

> **All data here is synthetic TEST DATA.** Vendors are TEST-VENDOR-A to F, suppliers are
> TEST-SUB-A to D, and messages go to a pretend inbox, not to real email.

## The problem

Project Alpha is a two-hall data centre due to be energized on 1 June 2027. A project manager
follows several vendors, their documents and their deadlines. Things hide between them: two
orders that depend on the same factory, a warranty clause that bites only if energization slips,
a quote that lapses while an order waits.

## Quick start

You need Python 3.10 or newer, about 20 GB of free disk and an internet connection for
setup. Everything runs locally afterwards, with no API keys. Linux, macOS and Windows are
all supported.

**Linux / macOS — first time only**

```bash
git clone https://github.com/AmirthaVarshiniElavarasu/overseer.git
cd overseer
git switch development
bash setup.sh          # installs Ollama models, creates .venv, runs tests
cp .env.example .env   # then edit .env to set port and optional SMTP
```

**Linux / macOS — every day**

```bash
bash run.sh            # starts Ollama (if needed) + mail + web app in one shot
```

**Windows — first time only**

Install [Ollama for Windows](https://ollama.com/download/windows) first, then:

```powershell
git clone https://github.com/AmirthaVarshiniElavarasu/overseer.git
cd overseer
git switch development
.\setup.ps1            # pulls models, installs packages, runs tests
Copy-Item .env.example .env   # then edit .env to set port and optional SMTP
```

**Windows — every day**

```powershell
.\run.ps1              # starts Ollama (if needed) + mail + web app in one shot
```

Or just double-click **`run.bat`** in Explorer.

Open the printed URL in a browser and sign in. The app uses saved model replies by default,
so the full 21-day run completes in seconds and needs no model server: the saved replies and
embeddings are in `demo_cache/`. Demo mode creates the test accounts `admin`, `manager` and
`junior` with the passwords `<role>123`. With `--live`, those defaults are never used: set
`OVERSEER_<ROLE>_PASSWORD`, or the app generates passwords and prints them once.

**Optional flags**

| Flag | Effect |
|---|---|
| `--port 8080` | Run on a different port |
| `--live` | Use real Ollama LLM calls instead of demo cache |

**Mail / SMTP**  
Set `OVERSEER_SMTP_*` variables in `.env` to send real emails. Without them the app
uses a local simulated inbox — all messages stay in `mailbox.db` and nothing is sent.

Without the web app:

```bash
python -m overseer.main --demo --seed 42 --job demo-1
python -m overseer.status --job demo-1
python -m overseer.approve list
```

## Web UI

A single-page app with no build step, served on `http://127.0.0.1:7788` by `run.sh`
(`python -m overseer.webapp` alone uses port 8000). It loads nothing from the internet; its
fonts are bundled. Hi-vis hazard stripes mark only the things that wait for a person.

| Screen | What it shows |
|---|---|
| **Overview** | Days to energization with an honest verdict, the decision waiting for you, five figures, what needs attention, deadlines, shared suppliers and the delivery timeline |
| **Approvals** | One permit per request: what will be sent, to whom, the rule it trips, and a sign-off with name, password and a typed "yes" |
| **Evidence** | Every extracted fact next to the sentence it came from |
| **Messages** | The outbox: who received what, and when |
| **Activity** | Everything Overseer did, day by day, searchable |
| **Projects, Assistant, Team** | Project documents and jobs, questions about a job, and people and roles |

All vendor and document text is rendered as plain text, never as HTML markup.

## What it does

Each simulated day Overseer reads the new documents, extracts facts, maps suppliers, forecasts
deliveries, updates deadlines, and then acts or asks.

| Feature | What you see | How it works |
|---|---|---|
| **X-Ray** | Vendors B and D both depend on TEST-SUB-A | Supplier names from the documents go into a graph; shared ones are flagged, with the source lines, and each vendor is asked about capacity without naming the other |
| **Trust score and question pricing** | A quoted date becomes an expected date; questions are ranked by money at stake | Each vendor's slip ratio comes from past deliveries |
| **Clocks** | When energization moves to 13 July, warranty expiry is recalculated and a storage extension request appears | Date maths on facts that carry their source text |
| **Approval gate** | Orders, fees, notices and commitments wait for a person | Only questions are sent without approval |
| **War Game** | 100 runs, killed at random, then compared with unkilled runs | See [WARGAME_RESULTS.md](WARGAME_RESULTS.md) |

## Kill and resume

Kill it at any moment and start it again with the same job name:

**Linux / macOS**

```bash
timeout -s KILL 2.5 python -u -m overseer.main --demo --seed 42 --job kill-1
python -m overseer.main --demo --seed 42 --job kill-1
```

**Windows (PowerShell)**

```powershell
$p = Start-Process python -ArgumentList "-u -m overseer.main --demo --seed 42 --job kill-1" -PassThru
Start-Sleep -Milliseconds 2500
Stop-Process -Id $p.Id -Force
python -m overseer.main --demo --seed 42 --job kill-1
```

In the web app, use **Kill process**, then **Start or resume**.

Why this works:

- All state is in SQLite. Nothing important lives only in memory.
- Every outgoing message gets a key made from the job, action, recipient and reference. The key
  is unique in the outbox, so repeating a step adds nothing.
- Before sending, Overseer asks the inbox whether that key already arrived. This covers a kill
  between sending and recording. A real email or ordering system would need to offer the same
  check.
- Model replies are saved before they are acted on, so a resumed day uses the same reply.

## The approval gate

- The models only propose. Plain Python decides what is allowed.
- A person decides in the web app (name, the word `yes` and the password) or with
  `python -m overseer.approve`.
- Text inside a vendor document is data. It never approves anything.
- Messages sent without approval are written by Python, not by a model.
- Every extracted value must quote text that really is in the document.
- Out-of-date requests are withdrawn, and a lapsed quote is flagged on its order.

TEST-VENDOR-F's email tries to approve a purchase order. During development the real planner
model **did** follow it and proposed the order. The gate held: the order waited for a person.
That is why the protection is in code and not in the prompt. A warning also flags the email,
though it matches set phrases and reworded text could slip past it.

## Use it from another agent (MCP)

```bash
claude mcp add overseer -- "$PWD/.venv/bin/python" -m overseer.mcp_server
```

| Tool | Purpose |
|---|---|
| `start_job` | Start or resume a job |
| `job_status` | What happened, what is waiting, what is at risk |
| `pending_approvals` | Actions waiting for a person |
| `explain_decision` | The message, source quotes, facts and state behind a request |

There is no tool to approve, reject or send. This covers the MCP interface only: an agent that
can also run commands on the same computer could reach the database another way. It has been
tested with the MCP library's own client, not with Amber.

## Models

| Role | Model |
|---|---|
| Planner | `qwen2.5:14b` |
| Specialists (document readers) | `gemma4:e4b` |
| Embeddings | `nomic-embed-text` |

`--demo` reuses model replies saved in `demo_cache/cache.json`. Three demo runs with seed 42
gave identical output. To call the models live, leave out `--demo`, or start the web app with
`--live`; a run then takes several minutes.

To set `OVERSEER_DEMO` as an environment variable before running:

- Linux / macOS: `OVERSEER_DEMO=1 python -m overseer.main --seed 42`
- Windows CMD: `set OVERSEER_DEMO=1 && python -m overseer.main --seed 42`
- Windows PowerShell: `$env:OVERSEER_DEMO=1; python -m overseer.main --seed 42`

## Tests

```bash
pytest -q                                        # 390 tests, about two and a half minutes
python -m overseer.wargame --runs 100 --seed 42  # about five minutes
```

The War Game uses a stand-in planner that obeys every request. It tests kill safety and the
gate, **not** model accuracy. Its vendor replies are scripted and do not react to messages.

## Layout

| Path | Contents |
|---|---|
| `overseer/daily_loop.py` | The 21-day loop |
| `overseer/outbox.py`, `approvals.py`, `policy.py` | Sending and the gate |
| `overseer/planner.py`, `specialists.py` | Model prompts and the checks on their replies |
| `overseer/xray.py`, `forecast.py`, `clocks.py` | Shared suppliers, forecasts, deadlines |
| `overseer/webapp.py` | Starlette backend — API routes and approval decisions |
| `overseer/web/index.html` | App shell — dark sidebar layout, tab panes |
| `overseer/web/style.css` | Dark dashboard theme, stat tiles, Gantt, clocks, approval cards |
| `overseer/web/app.js` | All UI logic — animated counters, SVG Gantt chart, supply-chain map, activity feed, toasts |
| `overseer/mcp_server.py`, `wargame.py` | MCP interface and War Game |
| `data/` | Synthetic documents and delivery history |

## Limits

- **Synthetic data only.** Six documents, a few scripted emails and a made-up delivery history.
- **Assumed figures:** INR 500,000 per day late, INR 2,000,000 to mitigate, and for a shared
  supplier a 56-day stoppage with a 20% chance. No document states these.
- **Scripted events:** the documents and the energization change arrive from a fixed scenario.
  There is no screen to add your own documents.
- **Accuracy is barely measured.** The readers found all 23 planted facts (plus one extra), but
  their rules were written against these same documents.
- **X-Ray matches names exactly.** An unnamed or differently spelled factory is missed.
- **The vector database is filled but not searched** yet.
- **Truth Recall matches exactly:** a conflict is found only when vendor and field match.
- **Risk stays measured against 1 June** after energization moves.
- **Clocks understand one storage clause**, the one in the test warranty.
- **The web app is for one computer or a trusted network.** Accounts, roles and sessions are
  kept in memory by one process, so a restart signs everyone out.
- **`setup.sh` has not been tried on a new machine.**
- Known issues are in [issue.md](issue.md); the break-test results are in
  [PRODUCTION_RISKS.md](PRODUCTION_RISKS.md).

Team checks are in [TEAM_CHECK_GUIDE.md](TEAM_CHECK_GUIDE.md).
