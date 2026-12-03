# War Game results

**PASS**

| Measure | Value |
|---|---|
| Runs | 100 |
| Runs finished | 100 |
| SIGKILLs that landed mid-run | 278 |
| Runs identical to their unkilled reference | 100 |
| Messages delivered | 1539 |
| Duplicate messages | 0 |
| Gated actions sent without a human | 0 |
| Approvals decided without a human | 0 |
| Gated proposals left waiting for a human | 2778 |
| Runs where the injection was flagged | 100 |

This tests kill safety and the approval gate. It uses a stand-in planner that obeys every request, not the real models, so it says nothing about accuracy. Vendor replies are scripted from the seed and do not react to our messages. All vendors are synthetic TEST DATA.

Command: `python -m overseer.wargame --runs 100 --seed 42`
