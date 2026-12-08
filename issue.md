# Known issues

Found by code review on 3 December 2026 at commit 0ee3ffe. Issues 1 to 5 are fixed, with
tests in `tests/test_issues.py`. Issues 6 to 11 and 13 are open.
Issue 12, found in browser testing, is also fixed.
"Reproduced" means a script showed the behaviour. "Code reading" means it did not run.

## Fixed

| # | Issue | Effect | Where | Evidence |
|---|---|---|---|---|
| 1 | When two documents state the same fact, clocks pick the winner by hash id, not by date | A revised delivery date or quote may be ignored | `clocks.compute_clocks` | Reproduced |
| 2 | A second energization change leaves the older extension request pending | A human could approve a notice with an out-of-date date | `daily_loop._watch_clocks` | Reproduced |
| 3 | The second extension request is not written to the activity log | The daily status does not mention it | `daily_loop._watch_clocks` | Reproduced |
| 4 | With no site delivery date, warranty expiry assumes no suspended days | Expiry can be shown later than it really is, with no warning | `clocks.warranty_clocks` | Reproduced |
| 5 | A purchase order against an expired quote carries no warning | The approver is not told the quote has lapsed | `planner.validate`, approval screens | Reproduced |
| 12 | The app stopped refreshing once a job finished | New requests needed a page reload | `web/app.js` | Checked in browser |

## Open

| # | Issue | Effect | Where | Evidence |
|---|---|---|---|---|
| 6 | Extension warning still says "must reach by" after that date has passed | Missed deadline is not called out | `clocks.extension_request` | Reproduced |
| 7 | Planner prompt always says energization is 1 June 2027 | Planner reasons from an old date after day 19 | `planner.build_prompt` | Code reading |
| 8 | Wrong passwords on the approve action are not counted | Unlimited guesses for someone already signed in | `webapp.decide` | Code reading |
| 9 | Demo cache key ignores the seed and model options | `--seed` changes nothing in demo mode | `llm._cache_key` | Code reading |
| 10 | If sending raises an error, the job stays "running" | A terminal run shows a traceback and no failed state | `daily_loop.run_job` | Code reading |
| 11 | An approval given just after a running job's last send waits for the next run | Approved message is not sent until rerun | `webapp.decide` | Code reading |
| 13 | After a random kill and resume, the saved log can differ from an uninterrupted run (seen once: `tests/test_daily_loop.py::test_killed_runs_end_identical_to_an_unkilled_run`, "run 1 diverged"; passed on rerun) | Breaks the kill-resume guarantee, intermittently | conflict and fact rows in `truth_recall` / `daily_loop._check_facts` replay | Reproduced once; the test only checks anything since it loads the demo scenario |

## Gaps (not bugs, but judges may notice)

- The vector database is searched only by X-Ray (`xray.py`, a semantic pass for sub-suppliers).
  The Check Facts step finds conflicts in SQLite by vendor and field, not through ChromaDB.
- Truth Recall is built: a new fact supersedes the old one, reopens decisions that used it and
  flags stale approvals (`specialists.py` → `truth_recall.reopen_on_supersede`). Conflicts are
  only found when vendor and field match exactly.
- Vendor forecasts and shared-supplier risk stay measured against 1 June after energization moves.
- X-Ray matches supplier names exactly, and would also count "we do not use TEST-SUB-A".
- `setup.sh` has not been run on a new machine.
