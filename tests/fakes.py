"""Deterministic stand-ins for the models, so loop tests run in seconds."""
import json
import re

from overseer.planner import MAX_QUOTE, QUESTIONS


def fake_planner(prompt: str) -> str:
    """For every event: one RFI and one PO, quoting the first line that fits a question."""
    actions = []
    for vendor, text in re.findall(r"<event vendor=\"([\w-]+)\"[^>]*>\n(.*?)\n</event>", prompt, re.S):
        quote, kind = next(
            (line, kind) for line in text.splitlines() if 8 <= len(line) <= MAX_QUOTE
            for kind, (pattern, _) in QUESTIONS.items() if re.search(pattern, line, re.I))
        for action in ("send_rfi", "send_po"):
            actions.append({"action_type": action, "vendor": vendor, "source_quote": quote,
                            "question_type": kind, "reason": "test", "message": "test message"})
    return json.dumps({"actions": actions})


def fake_specialist(prompt: str) -> str:
    """Offers every line under every allowed field; Python keeps what is valid."""
    fields = re.findall(r"^- (\w+):", prompt, re.M)
    text = re.search(r"<document[^>]*>\n(.*?)\n</document>", prompt, re.S).group(1)
    return json.dumps({"facts": [{"field": f, "source_text": line}
                                 for f in fields for line in text.splitlines()]})


def fake_embed(text: str) -> list:
    return [float(len(text) % 97), 1.0]
