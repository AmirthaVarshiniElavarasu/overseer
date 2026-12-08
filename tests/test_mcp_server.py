"""P10: the MCP interface Amber uses. It must never be able to decide anything."""
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from overseer import mcp_server
from overseer.daily_loop import create_job, run_job
from overseer.mailbox import Mailbox
from tests.fakes import fake_embed, fake_planner, fake_specialist

ROOT = Path(__file__).parent.parent
TOOLS = {"start_job", "job_status", "pending_approvals", "explain_decision"}
KEYS = {"answer", "status", "confidence", "needs_human", "sources", "next_actions"}


@pytest.fixture
def job(temp_state, monkeypatch):
    monkeypatch.setenv("OVERSEER_MAILBOX", str(temp_state / "m.db"))
    create_job("job-m", seed=42, load_scenario=True)
    run_job("job-m", fake_planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    return "job-m"


def test_there_are_exactly_four_tools_and_none_decides():
    names = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    assert names == TOOLS
    source = (ROOT / "overseer" / "mcp_server.py").read_text(encoding="utf-8")
    assert not re.search(r"\bresolve\b|\bwithdraw\b|\bdispatch_pending\b|\binsert_action\b", source)


def test_job_status(job):
    result = mcp_server.job_status(job)
    assert KEYS <= set(result) and result["status"] == "needs_approval"
    assert result["running"] is False
    assert mcp_server.job_status("nope")["status"] == "cannot_match"


def test_pending_approvals_and_explain(job):
    listed = mcp_server.pending_approvals(job)
    assert KEYS <= set(listed) and listed["needs_human"] and listed["approvals"]
    order = next(a for a in listed["approvals"]
                 if a["action_type"] == "send_po" and a["recipient"] == "contact@vendor-e.invalid")
    assert any("expired" in w for w in order["warnings"])
    why = mcp_server.explain_decision(order["id"])
    assert KEYS <= set(why) and why["status"] == "needs_approval"
    assert why["evidence"] and all(f["source_text"] for f in why["evidence"])
    assert why["unverified_planner_reason"] == "test"
    assert why["sources"] == ["quote_E_electrical.txt"]


@pytest.mark.parametrize("bad", ["", "abc", "%", "zzzzzzzz"])
def test_explain_needs_one_exact_match(job, bad):
    assert mcp_server.explain_decision(bad)["status"] == "cannot_match"


@pytest.mark.parametrize("name", ["", "../x", "a b", "-x", "x" * 41])
def test_start_job_refuses_bad_names(temp_state, name):
    assert mcp_server.start_job(name)["status"] == "cannot_match"


def test_a_real_mcp_client_can_start_and_follow_a_job(temp_state):
    """The server as a separate process, over stdio, as Amber would use it."""
    env = {**os.environ, "OVERSEER_MAILBOX": str(temp_state / "m.db")}
    params = StdioServerParameters(command=sys.executable, cwd=str(ROOT), env=env,
                                   args=["-m", "overseer.mcp_server"])

    async def session():
        async with Client(stdio_client(params), read_timeout_seconds=60) as client:
            async def call(tool, **args):
                reply = await client.call_tool(tool, args)
                return json.loads(reply.content[0].text)

            assert {t.name for t in (await client.list_tools()).tools} == TOOLS
            started = await call("start_job", job_id="over-mcp")
            again = await call("start_job", job_id="over-mcp")
            status = {}
            for _ in range(50):
                status = await call("job_status", job_id="over-mcp")
                if status["status"] != "cannot_match":
                    break
                await asyncio.sleep(0.2)
            return started, again, status

    started, again, status = asyncio.run(session())
    assert started["status"] == "match"
    assert again["status"] == "flag" and "already running" in again["answer"]
    assert "day" in status
    # stop the runner it started: this test is about the interface
    try:
        os.kill(started["process_id"], 9)
    except OSError:
        pass    # already finished; Windows reports that as access denied
