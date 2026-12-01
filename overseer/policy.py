"""
overseer/policy.py — what may happen without a human (Rules 2 and 3)

Fails closed: an action type not listed here needs approval, including
POs, fees, notices, commitments, free-form email and anything new.
"""

AUTO_ACTIONS = frozenset({"send_rfi"})


def needs_approval(action_type: str) -> bool:
    return action_type not in AUTO_ACTIONS
