# Known issues

Found by code review on 3 December 2026 at commit 0ee3ffe. Issues 1 to 5 are fixed, with
tests in `tests/test_issues.py`. Issue 12, found in browser testing, is also fixed.
Issues 6 to 11 and 13 were fixed on 8 December 2026 (branch `production-hardening`).
The break-test findings from that day are in [PRODUCTION_RISKS.md](PRODUCTION_RISKS.md).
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
| 6 | Extension warning still said "must reach by" after that date had passed | Now says the date has passed and to send it at once | `clocks.extension_request` | `tests/test_correctness.py` |
| 7 | Planner prompt always said energization is 1 June 2027 | The prompt now carries the current date | `planner.build_prompt` | `tests/test_correctness.py` |
| 8 | Wrong passwords on the approve action were not counted | They count toward the account lock | `webapp.decide` | `tests/test_hierarchy.py` |
| 9 | Demo cache ignored the seed | Another seed uses its own cache file | `llm.CACHE_FILE` | `tests/test_correctness.py` |
| 10 | If a job raised an error, it stayed "running" | It is marked failed and the error is logged | `daily_loop.run_job` | `tests/test_robustness.py` |
| 11 | An approval just after a running job's last send waited for a rerun | It is sent as soon as the runner stops | `webapp.decide`, `run_job` | `tests/test_sending.py` |
| 13 | After a kill between a fact's insert and its conflict check, the older value could win | A fact supersedes only facts stored before it; 30 targeted kills, 0 divergences | `truth_recall.check_conflict` | `tests/test_truth_recall.py` |

## Gaps (not bugs, but judges may notice)

- The vector database is searched only by X-Ray (`xray.py`, a semantic pass for sub-suppliers).
  The Check Facts step finds conflicts in SQLite by vendor and field, not through ChromaDB.
- Truth Recall is built: a new fact supersedes the old one, reopens decisions that used it and
  flags stale approvals (`specialists.py` → `truth_recall.reopen_on_supersede`). Conflicts are
  only found when vendor and field match exactly.
- Vendor forecasts and shared-supplier risk stay measured against 1 June after energization moves.
- X-Ray matches supplier names exactly, and would also count "we do not use TEST-SUB-A".
- `setup.sh` has not been run on a new machine.
