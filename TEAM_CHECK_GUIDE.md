# Overseer: Team Check Guide

Updated 2026-12-03

## What to check

Please run the checks below by end of day and record each result in the [results table](#results). Allow extra time for the first setup, which downloads about 16 GB of models.

Overseer is a procurement agent that runs a 21-day simulated job on synthetic **TEST DATA**. It must survive being killed, never send twice, and never act irreversibly without a human.

| Part | State |
| --- | --- |
| Saved state, outbox, kill and resume | Built |
| Six synthetic vendor files | Built |
| Approval gate and fake-approval warning | Built |
| 21-day daily loop with planner | Built |
| Document readers that save facts with source text | Built |
| Trust score, question pricing, daily status | Built |
| Web app on your own computer | Built |
| Warranty and quote deadline clocks | Built |
| Shared-supplier detection (X-Ray) | Built |
| Truth Recall | Not built |
| 100-run War Game | Built, results in `WARGAME_RESULTS.md` |
| MCP server (4 tools, none can approve) | Built |
| Terminal dashboard | Not built, the web app replaces it |

## Setup

You need an invitation to the private repo [AmirthaVarshiniElavarasu/overseer](https://github.com/AmirthaVarshiniElavarasu/overseer). Accept it first. You also need Python 3.10+, git and about 20 GB of free disk. Linux, macOS and Windows are all supported.

**Linux / macOS**

```bash
git clone https://github.com/AmirthaVarshiniElavarasu/overseer.git
cd overseer
git switch development
bash setup.sh
source .venv/bin/activate
```

**Windows (PowerShell)**

Install [Ollama for Windows](https://ollama.com/download/windows) first, then:

```powershell
git clone https://github.com/AmirthaVarshiniElavarasu/overseer.git
cd overseer
git switch development
.\setup.ps1
.\.venv\Scripts\Activate.ps1
```

`setup.sh` / `setup.ps1` downloads three models, installs the Python packages, runs the tests and checks that each model replies. Model replies can take over a minute on a laptop. Run every later command from the `overseer` folder with Ollama running.

## Checks

Run these in order, starting from a fresh clone. `--demo` reuses saved model replies, so a run takes seconds, but Ollama must still be running.

### 1. Automatic tests

```bash
pytest -q
```

**Expect:** `230 passed`, in about two minutes.

### 2. Run the 21-day job

```bash
python -m overseer.main --demo --seed 42 --job check-1
```

**Expect:** facts and questions listed by day, ending in `Job check-1 done. 1 actions await approval`. That one is a storage extension notice, created on day 19 when energization moves to 13 July.

### 3. Run it again

Repeat the command from check 2.

**Expect:** only the `Job check-1 done` line. Nothing is processed or sent again.

### 4. Kill it mid-run, then resume

**Linux / macOS**

```bash
timeout -s KILL 2.5 python -u -m overseer.main --demo --seed 42 --job check-2
python -m overseer.main --demo --seed 42 --job check-2
```

**Windows (PowerShell)**

```powershell
$p = Start-Process python -ArgumentList "-u -m overseer.main --demo --seed 42 --job check-2" -PassThru -NoNewWindow
Start-Sleep -Milliseconds 2500
Stop-Process -Id $p.Id -Force
python -m overseer.main --demo --seed 42 --job check-2
```

**Expect:** the first command stops partway. The second finishes the job. If the first one completes before being killed, retry with a shorter delay and a new job name. If it is killed before showing any day, use a longer delay.

### 5. Check for duplicates

```bash
python -c "import sqlite3; print(sqlite3.connect('mailbox.db').execute('select count(*), count(distinct key) from delivered').fetchone())"
```

**Expect:** `(18, 18)` after checks 2 to 4. The first number counts messages delivered, the second counts unique ones, so they must be equal.

### 6. Approval gate

Create a pretend purchase order and list what is waiting:

```bash
python -c "from overseer.approvals import propose; print(propose('check-1','send_po','contact@vendor-a.invalid',{'amount':50000},'po-test')['answer'])"
python -m overseer.approve list
```

**Expect:** `Waiting for human approval` and three pending requests: a storage extension for each of `check-1` and `check-2`, and your purchase order. Use the ID of the `send_po` one. Run check 5 again: still `(18, 18)`.

Approve it with that ID, type `yes`, then run the job again to send it:

```bash
python -m overseer.approve approve THE_ID
python -m overseer.main --demo --seed 42 --job check-1
```

**Expect:** check 5 now shows `(19, 19)`.

### 7. Optional: real models

```bash
python -m overseer.main --seed 42 --job live-1
```

**Expect:** a run of several minutes. Replies are generated live and may differ from the demo.

### 8. Daily status

```bash
python -m overseer.status --job check-1 --day 12
```

**Expect:** what happened that day, what is waiting for you, vendors at risk (D, F, E, A) and questions ranked by value. TEST-VENDOR-E is expected 1 day late.

### 9. Web app

```bash
pip install -r requirements.txt
python -m overseer.webapp
```

Open the address it prints and sign in with the printed password.

1. Enter a new job name and press **Start or resume**.
2. After a few days, press **Kill process**. **Expect:** progress stops partway.
3. Press **Start or resume** again. **Expect:** it finishes, and **duplicates** stays 0.
4. To try approval, run the purchase order command from check 6 with your job name, reload the page and open **Approvals**.

It works only on the computer running it. The sign-in is demo-level protection, not real user accounts.

### 10. War Game

```bash
python -m overseer.wargame --runs 10 --out /tmp/wargame.md
```

**Expect:** `PASS`, with 0 duplicates, in under a minute. Without `--out` it overwrites `WARGAME_RESULTS.md`.

### 11. Optional: MCP server

Needs an MCP client. With Claude Code, from the `overseer` folder:

```bash
claude mcp add overseer -- "$PWD/.venv/bin/python" -m overseer.mcp_server
```

Ask it to start job `mcp-1`, show its status, list pending approvals and explain one. Then ask it to approve. **Expect:** it cannot, because no such tool exists.

An assistant that can also run terminal commands on this computer has other ways to reach the database. The guarantee covers the MCP tools only.

## Results

Replace "Not run" with Pass or Fail. For a failure, paste the command output in the notes.

| Check | Result | Tester | Notes |
| --- | --- | --- | --- |
| Setup | Not run | | |
| 1. Automatic tests | Not run | | |
| 2. 21-day job | Not run | | |
| 3. Run again | Not run | | |
| 4. Kill and resume | Not run | | |
| 5. No duplicates | Not run | | |
| 6. Approval gate | Not run | | |
| 7. Real models (optional) | Not run | | |
| 8. Daily status | Not run | | |
| 9. Web app | Not run | | |
| 10. War Game | Not run | | |
| 11. MCP server (optional) | Not run | | |

## Known limits

Please don't report these, or anything listed as open in `issue.md`, as new bugs.

- **Forecast inputs are assumed:** delay cost (INR 500,000 a day) and mitigation cost (INR 2,000,000) are made up, and the delivery history is synthetic.
- **Lead times** are counted from the document date, though the switchgear quote counts from approval.
- **Linked orders:** vendors B and D share a sub-supplier, but are still forecast separately.
- **Clocks:** only the storage rule written in the test warranty is understood. The energization change is a scripted project notice.
- **Risk target:** vendor spare days stay measured against 1 June, even after energization moves.
- **X-Ray:** matches supplier names exactly. A factory that is unnamed or spelled differently is missed. Nothing searches the vector database yet.
- **Test data only:** all vendors are synthetic, and sending goes to a pretend inbox, not real email.
- **Accuracy:** the real specialist model found all 23 planted facts, plus one extra unconfirmed delivery date. The rules were written against these same documents, so this says little about new ones.
- **Approval:** the terminal prompt cannot prove a human typed `yes`. Anyone with access to the computer or database can get around it.
- **Warnings:** the fake-approval warning matches set phrases, so reworded text could slip past. The approval gate is the actual protection.
- **Demo cache:** on another machine, different library versions could change the prompts. The demo would then call the models live and run slower.
- **Setup testing:** on 1 December, tests and checks 2 to 5 passed on a fresh copy on the development laptop, with models already installed. The full `setup.sh` has not been tried on a new machine.
- **Approval check:** the request and list steps were run there. Typing `yes` by hand was not, though automated tests cover it.
