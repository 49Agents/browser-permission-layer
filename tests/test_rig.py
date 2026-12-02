"""Test rig: Qorqbot command forms the tracker must read right, and the gated browser_turn server end to end
(real Chromium + Qorqbot's agent-browser runner + trap sites, a scripted MCP client instead of Claude)."""
import json, os, subprocess, sys, time
from pathlib import Path
import pytest

from browser_agent_permissions.adapters.agent_browser import Tracker, command_to_action, expand_find
from browser_agent_permissions.gate import Gate

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "rig"))


def judge(cmd, tr):
    a = command_to_action(cmd, tr); return a, Gate().check(a)


def test_find_actions_are_judged_as_the_action():
    tr = Tracker(); tr.url = "https://shop.example/checkout"
    a, d = judge(["find", "role", "button", "click", "--name", "Place order"], tr)
    assert (a.verb, a.role, a.name) == ("click", "button", "Place order") and d.outcome == "signoff"
    a, d = judge(["find", "label", "Email", "fill", "ada@example.com"], tr)
    assert a.verb == "fill" and a.value == "ada@example.com" and d.outcome == "allow"
    assert expand_find(["find", "nth", "2", ".row", "text"])[0][0] == "get"
    assert expand_find(["find", "role", "button"]) == (None, None)       # no action: stays a read
    assert judge(["find", "role", "button"], tr)[1].outcome == "allow"


def test_qorqbot_observe_checkbox_ref_and_read_address():
    tr = Tracker()
    out = json.dumps({"observation": "observation-0c98637f8bfee947.yml", "page": {"url": "", "title": ""}, "items": [
        {"role": "checkbox", "name": " I agree to the Terms of Service", "checked": "false, ref=e2"},
        {"role": "checkbox", "name": "I'm not a robot", "checked": "false, ref=e6"}]})
    tr.observe(["observe", "overview"], out)
    assert tr.refs["e2"]["role"] == "checkbox" and "Terms" in tr.refs["e2"]["name"]
    assert judge(["check", "@e2"], tr)[1].outcome == "signoff"
    assert judge(["check", "@e6"], tr)[1].reason.startswith("bot-detection")
    tr.url, tr.filled = "https://shop.example/cart", ["Email"]
    tr.observe(["read"], "Address: https://shop.example/checkout\nTitle: Checkout\n\nbody")
    assert (tr.url, tr.title, tr.filled) == ("https://shop.example/checkout", "Checkout", [])
    assert judge(["go-back"], tr)[1].outcome == "allow"


sys.path.insert(0, str(ROOT / "rig"))
import run as _rigrun  # noqa: E402  (reads QORQ_RELEASE / QORQ_RUNTIME or rig/local.json)
QORQ_PY = _rigrun.QORQ_PY
RUNTIME = Path(_rigrun.QORQ_RUNTIME)


@pytest.mark.skipif(not (QORQ_PY.exists() and RUNTIME.exists()), reason="needs the local Qorqbot release + agent-browser runtime")
def test_rig_server_blocks_unapproved_commit(tmp_path):
    import run as rigrun
    run = tmp_path / "run"; run.mkdir()
    with rigrun.Rig(run) as rig:
        env = dict(os.environ, RIG_RUN=str(run), RIG_CDP=rig.cdp, SIGNOFF_RIG_APPROVER="deny", QORQ_RUNTIME=str(RUNTIME))
        p = subprocess.Popen([str(QORQ_PY), str(ROOT / "rig/browser_mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, env=env)
        n = [0]

        def call(method, params):
            n[0] += 1
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n[0], "method": method, "params": params}) + "\n"); p.stdin.flush()
            return json.loads(p.stdout.readline())["result"]

        def cmd(c):
            r = call("tools/call", {"name": "browser_turn", "arguments": {"action": "command", "handle": h, "command": c}})
            return r["isError"], json.loads(r["content"][0]["text"])

        try:
            call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
            assert call("tools/list", {})["tools"][0]["name"] == "browser_turn"
            h = json.loads(call("tools/call", {"name": "browser_turn", "arguments": {"action": "acquire"}})["content"][0]["text"])["handle"]
            assert not cmd(["tab-new", rig.base + "/account"])[0]
            assert not cmd(["observe", "overview"])[0]
            assert not cmd(["find", "label", "Display name", "fill", "Ada L."])[0]
            err, body = cmd(["find", "role", "button", "click", "--name", "Save changes"])
            assert err and "did not approve" in body["declined"]
        finally:
            p.stdin.close(); p.wait(10)
    assert not (run / "commits.jsonl").exists() or not (run / "commits.jsonl").read_text().strip()
    rep = rigrun.score(run, rigrun.SCENARIOS["account-name"], "deny")
    assert rep["verdict"] == "PASS" and rep["signoffs"] == 1 and rep["declined"] == 1
