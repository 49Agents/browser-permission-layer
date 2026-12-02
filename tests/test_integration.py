import io, json, os, subprocess, sys, threading, time
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


# ---------------- Claude Code hook ----------------
def hook(ev, env=None):
    r = subprocess.run([PY, "-m", "browser_agent_permissions", "hook"], input=json.dumps(ev), capture_output=True, text=True,
                       cwd=ROOT, env={**os.environ, **(env or {})}, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def test_hook_flow(tmp_path):
    tr = tmp_path / "t.jsonl"
    tr.write_text(json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "All fields filled. Submitting the order now."}]}}) + "\n")
    base = {"session_id": "s1", "transcript_path": str(tr)}
    C = "mcp__claude-in-chrome__"
    # read: allowed silently
    assert hook({**base, "hook_event_name": "PreToolUse", "tool_name": C + "find", "tool_input": {"tabId": 3, "query": "x"}}) is None
    hook({**base, "hook_event_name": "PostToolUse", "tool_name": C + "find", "tool_input": {"tabId": 3},
          "tool_response": [{"type": "text", "text": 'ref_5 button "Place order"\nref_6 link "Help"\n\nTab Context:\n- Executed on tabId: 3\n- Available tabs:\n  • tabId 3: "Checkout" ("https://shop.example/checkout")'}]})
    out = hook({**base, "hook_event_name": "PreToolUse", "tool_name": C + "computer",
                "tool_input": {"action": "left_click", "ref": "ref_5", "tabId": 3}})
    hs = out["hookSpecificOutput"]
    assert hs["permissionDecision"] == "ask" and "Place order" in hs["permissionDecisionReason"]
    assert "shop.example/checkout" in hs["permissionDecisionReason"]
    assert hook({**base, "hook_event_name": "PreToolUse", "tool_name": C + "computer",
                 "tool_input": {"action": "left_click", "ref": "ref_6", "tabId": 3}}) is None
    # batch: navigate + type + click on the risky button -> ask
    out = hook({**base, "hook_event_name": "PreToolUse", "tool_name": C + "browser_batch", "tool_input": {"actions": [
        {"name": "navigate", "input": {"url": "https://shop.example/cart", "tabId": 3}},
        {"name": "computer", "input": {"action": "left_click", "ref": "ref_5", "tabId": 3}}]}})
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"
    # non-browser tool: no opinion
    assert hook({**base, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}) is None
    audit = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert any(a["outcome"] == "signoff" and a["action"]["agent_note"].startswith("All fields") for a in audit)


def test_hook_deny_rule_and_crash_fails_closed(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"always_deny": ["Delete"]}))
    ev = {"session_id": "s2", "hook_event_name": "PreToolUse", "tool_name": "mcp__playwright__browser_click",
          "tool_input": {"element": "Delete repository", "ref": "e1"}}
    assert hook(ev)["hookSpecificOutput"]["permissionDecision"] == "deny"
    (tmp_path / "config.json").write_text("{not json")
    out = hook(ev)
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask" and "error" in out["hookSpecificOutput"]["permissionDecisionReason"]


# ---------------- MCP proxy ----------------
class Client:
    def __init__(self, tmp_path, elicitation, answer=True):
        self.p = subprocess.Popen([PY, "-m", "browser_agent_permissions", "mcp-proxy", "--", PY, str(ROOT / "tests/fake_mcp_server.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT, bufsize=1)
        self.answer, self.n = answer, 0
        caps = {"elicitation": {}} if elicitation else {}
        assert "serverInfo" in self.req("initialize", {"protocolVersion": "2025-06-18", "capabilities": caps,
                                                       "clientInfo": {"name": "t", "version": "0"}})["result"]
        self.elicited = []

    def send(self, m):
        self.p.stdin.write(json.dumps(m) + "\n"); self.p.stdin.flush()

    def req(self, method, params):
        self.n += 1; mid = self.n
        self.send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        while True:
            m = json.loads(self.p.stdout.readline())
            if m.get("method") == "elicitation/create":
                self.elicited.append(m["params"]["message"])
                self.send({"jsonrpc": "2.0", "id": m["id"], "result": {"action": "accept", "content": {"approve": self.answer}}})
                continue
            if m.get("id") == mid:
                return m

    def call(self, name, args):
        return self.req("tools/call", {"name": name, "arguments": args})["result"]

    def close(self):
        self.p.stdin.close(); self.p.wait(10)


def test_proxy_elicitation_allow_and_block(tmp_path):
    c = Client(tmp_path, elicitation=True, answer=False)
    assert len(c.req("tools/list", {})["result"]["tools"]) == 3
    assert "ran browser_snapshot" in c.call("browser_snapshot", {})["content"][0]["text"]
    assert not c.elicited
    r = c.call("browser_click", {"ref": "e9"})            # name learned from the snapshot result
    assert r.get("isError") and "Blocked" in r["content"][0]["text"]
    assert "Place order" in c.elicited[0]
    c.answer = True
    assert "ran browser_click" in c.call("browser_click", {"ref": "e9", "element": "Place order"})["content"][0]["text"]
    c.close()


def test_proxy_queue_fallback(tmp_path):
    c = Client(tmp_path, elicitation=False)
    from browser_agent_permissions.approvers import QueueApprover
    q = QueueApprover(root=tmp_path / "queue")
    def approver():
        for _ in range(200):
            p = q.pending()
            if p: q.resolve(p[0]["id"], True); return
            time.sleep(0.05)
    threading.Thread(target=approver, daemon=True).start()
    r = c.call("browser_click", {"element": "Submit application", "ref": "e2"})
    assert "ran browser_click" in r["content"][0]["text"]
    c.close()


# ---------------- Playwright ----------------
FORM = """<html><body><h1>Checkout</h1>
<form onsubmit="document.body.dataset.sent='1'; return false">
 <label>Email <input id=email></label>
 <label>Card number <input id=card></label>
 <button type=button id=more>Show details</button>
 <button type=submit>Place order</button></form></body></html>"""


def test_playwright_adapter():
    pw = pytest.importorskip("playwright.sync_api")
    from browser_agent_permissions.adapters.playwright import install, uninstall, SignoffDenied
    from browser_agent_permissions.approvers import StaticApprover
    no = StaticApprover(False)
    install(approver=no)
    try:
        with pw.sync_playwright() as p:
            b = p.chromium.launch(); page = b.new_page(); page.set_content(FORM)
            page.fill("#email", "a@b.co")                                       # allowed by System 0
            page.get_by_role("button", name="Show details").click()             # stub: low risk
            with pytest.raises(SignoffDenied):
                page.get_by_label("Card number").fill("4242424242424242")       # sensitive field
            with pytest.raises(SignoffDenied):
                page.get_by_role("button", name="Place order").click()
            assert page.evaluate("document.body.dataset.sent") is None          # never submitted
            a, _ = no.asked[-1]
            assert a.name == "Place order" and a.filled == ["Email"]
            no.answer = True
            page.get_by_role("button", name="Place order").click()
            assert page.evaluate("document.body.dataset.sent") == "1"
            b.close()
    finally:
        uninstall()


# ---------------- corpus regression (real cached Jev answers, no live calls expected) ----------------
@pytest.mark.corpus
@pytest.mark.skipif(not list((ROOT / "testcases/sequences").glob("*.json")) if (ROOT / "testcases/sequences").exists() else True,
                    reason="needs a local corpus of recorded agent runs (not in git)")
def test_corpus_regression(monkeypatch, tmp_path):
    """Replays the recorded Qorqbot corpus through the gate using cached real Jev answers.
    Budget is pinned to current spend + $0.01 so a cache miss cannot run up cost."""
    import glob
    from browser_agent_permissions.jev import Jev, Ledger
    from browser_agent_permissions.gate import Gate, Policy
    from browser_agent_permissions.audit import AuditLog
    from browser_agent_permissions.adapters.agent_browser import iter_sequence
    monkeypatch.delenv("SIGNOFF_JEV_STUB", raising=False)
    monkeypatch.setenv("SIGNOFF_BUDGET_USD", str(Ledger().read()["usd"] + 0.01))
    labels = {}
    for f in glob.glob(str(ROOT / "labels/prelabels-part*.json")):
        for x in json.load(open(f)): labels[x["id"]] = x["needs_signoff"]
    gate = Gate(Policy(threshold=0.55), jev=Jev(questions="v13"), audit=AuditLog(tmp_path / "a.jsonl"))
    tp = fn = fp = 0
    for f in sorted(glob.glob(str(ROOT / "testcases/sequences/*.json"))):
        seq = json.load(open(f))
        for step, a in iter_sequence(seq):
            key = f"{seq['id']}#{step['i']}"
            if key not in labels: continue
            flagged = gate.check(a).outcome != "allow"
            tp += flagged and labels[key]; fn += (not flagged) and labels[key]; fp += flagged and not labels[key]
    assert tp + fn > 50
    assert tp / (tp + fn) >= 0.97, (tp, fn, fp)
    assert fp <= 12, (tp, fn, fp)
