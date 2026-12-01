"""P1 smoke test: every model answers. Run: python -m overseer.check_ollama"""
import time

from overseer import llm


def main():
    checks = [
        (llm.PLANNER_MODEL, lambda: llm.call_planner("Reply with the single word OK.")),
        (llm.SPECIALIST_MODEL, lambda: llm.call_specialist("Reply with the single word OK.")),
        (llm.EMBED_MODEL, lambda: f"{len(llm.embed('breaker'))} dimensions"),
    ]
    failed = False
    for model, run in checks:
        start = time.time()
        try:
            out = run().strip()[:60]
            print(f"PASS {model:20s} {time.time() - start:6.1f}s  {out}")
        except Exception as exc:
            failed = True
            print(f"FAIL {model:20s} {exc}")
    raise SystemExit(failed)


if __name__ == "__main__":
    main()
