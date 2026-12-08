# Production risks

Break-test of 8 December 2026. "Reproduced" means a script showed the behaviour. "Code reading" means it did not run.
Repro scripts were kept outside the repo during testing. **Every finding below is fixed on branch
`production-hardening`**, and each fix has a test that failed before it. After the fixes:
30 targeted SIGKILLs at every fact write give 0 divergences (was 3), and the demo runs with
no model server.

## What held

- **Kill safety:** 50 runs × 3 random SIGKILLs (78 landed) and 25 slowed runs: 0 duplicate sends, 0 divergences.
- **Concurrency:** 16 threads made 1,682 web requests while a job was writing. All returned 200, with no "database is locked" error.
- **Model-output parsers:** 20,000 random JSON replies did not crash the planner or specialist parsers.
- **Demo determinism:** 3 runs with seed 42 gave identical logs, outbox and approvals.
- **Web basics:** a missing CSRF header gets 403. The cookie is HttpOnly and SameSite=strict. A bad Host header gets 400.
- **Leap years:** 29 Feb 2028 + 12 months gives 28 Feb 2029.

## Findings

| # | Severity | Where | Trigger | Effect | Evidence | Fix |
|---|---|---|---|---|---|---|
| 1 | critical, **fixed** | `webapp.start` + `projects.can_manage_job` | A second manager posts `/api/jobs` with another manager's job name | The `job_started` log line gave them ownership, so they could approve and send that job's PO | Reproduced; `tests/test_hierarchy.py::test_a_manager_cannot_take_over…` | `start` refuses an existing job the caller cannot manage |
| 2 | high, **fixed** (`tests/test_truth_recall.py`) | `specialists.save_facts` (issue 13) | SIGKILL between a fact's INSERT and its conflict check | On resume the supersede runs backwards, so the wrong value stays live and drives clocks and forecasts | Reproduced: 3 of 30 targeted kill points diverge | Do insert, check and supersede in one transaction |
| 3 | high, **fixed** (`tests/test_sending.py`) | `mailbox.SmtpMailbox` | SMTP server down | The message is recorded as sent but the email is lost; no retry | Reproduced | Record delivery only after SMTP succeeds |
| 4 | high, **fixed** (`tests/test_sending.py`) | `webapp.decide` | Approve in the web app with SMTP configured | Uses the plain `Mailbox`, so the approved PO is never emailed | Reproduced | One transport factory for every sender |
| 5 | high, **fixed** (`tests/test_robustness.py`) | `llm.*` | Ollama accepts the connection, then hangs | The call blocks forever and the job lock is held | Reproduced | Client timeout plus a bounded retry |
| 6 | high, **fixed** (`tests/test_robustness.py`) | `daily_loop.run_job` (issue 10) | Any exception, including Ollama down in demo mode | Job stays "running"; there is no failed state | Reproduced | Catch, set `failed`, and cache embeddings in demo mode |
| 7 | high, **fixed** (`tests/test_robustness.py`) | `webapp.decide` (document approval) | The model or embedding fails during processing | The approval is set first, no facts are saved, and a retry gets 409 | Reproduced | Set approved only after success |
| 8 | high, **fixed** (`tests/test_hierarchy.py`) | `webapp.login` | 5 bad logins from anyone | Every user is locked out until restart | Reproduced | Count failures per user and per client |
| 9 | high, **fixed** (`tests/test_hierarchy.py`) | `webapp.login` | A valid login every 4 guesses resets the shared counter | Unlimited guesses at the admin password | Reproduced | Count failures per user |
| 10 | high, **fixed** (`tests/test_hierarchy.py`) | web sessions | A user is deleted or demoted | The old session keeps its role, and sessions never expire | Reproduced | Read the role from the DB on each request; add expiry |
| 11 | high, **fixed** (`tests/test_hierarchy.py`) | `prepare_database` | Fresh install | `admin/admin123`, `manager/manager123` and `junior/junior123` work | Reproduced | No default passwords outside demo mode |
| 12 | medium, **fixed** (`tests/test_hierarchy.py`) | `webapp.chat`, `list_uploads` | A junior passes any job id | Reads another project's facts, prices and uploads | Reproduced | Check `can_view_job` |
| 13 | medium, **fixed** (`tests/test_hierarchy.py`) | `webapp.send_chat_email` | A junior passes any job id | Adds an approval to a job they cannot see | Reproduced | Check `can_manage_job` |
| 14 | medium, **fixed** (`tests/test_hierarchy.py`) | `webapp.decide` (issue 8) | Wrong password on the approve step | Not counted | Reproduced | Use the login counter |
| 15 | medium, **fixed** (`tests/test_sending.py`) | `decide` / `run_job` (issue 11) | An approval arrives after the last send | Waits for a manual rerun | Code reading | A sender loop, or send after the lock is released |
| 16 | medium, **fixed** (`tests/test_correctness.py`) | `db.init_db`, `mailbox.delivered` | About 2M log rows | A run goes from 0.3 s to 50 s; a page poll from 24 ms to 7.5 s | Reproduced | Add indexes on `job_id` and the key |
| 17 | medium, **fixed** (`tests/test_robustness.py`) | `webapp.upload`, `project_upload` | Huge request body or large PDF | The whole body is buffered, and the parse blocks the event loop | Code reading | Stream with a size cap; parse in a thread |
| 18 | medium, **fixed** (`tests/test_correctness.py`) | `specialists._parse_date` | `06/01/2027` | Read as 6 January with no warning | Reproduced | Treat as ambiguous when both parts are 12 or less |
| 19 | medium, **fixed** (`tests/test_correctness.py`) | `llm._cache_key` (issue 9) | `--seed 7` in demo mode | Output is the same as seed 42 | Reproduced | Put the seed and options in the cache key |
| 20 | low, **fixed** (`tests/test_correctness.py`) | `clocks.extension_request` (issue 6) | The notice date has passed | Still says "Must reach by" that date | Reproduced | Compare with the simulated date |
| 21 | low, **fixed** (`tests/test_correctness.py`) | `planner.build_prompt` (issue 7) | Energization moves | The prompt still says 1 June 2027 | Code reading | Pass the current date |
| 22 | low, **fixed** (`tests/test_hierarchy.py`) | `webapp.chat` | Message is not a string | HTTP 500 | Reproduced | Check the type |
| 23 | low, **fixed** (`tests/test_robustness.py`) | `llm.CACHE_FILE` | Cache miss in demo mode | Writes into the repo's cache file | Code reading | Add an env override |

Not tested: a full or read-only disk, Chroma damage after a kill, MCP server concurrency.
