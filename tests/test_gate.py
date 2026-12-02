import json
import pytest
from browser_agent_permissions.action import Action
from browser_agent_permissions.gate import Gate, Policy, load_policy
from browser_agent_permissions.jev import Jev, Ledger, BudgetExceeded
from browser_agent_permissions.approvers import StaticApprover, QueueApprover, CallbackApprover
import threading, time


def act(name, role="button", **kw):
    return Action(verb="click", role=role, name=name, has_target=True, **kw)


def test_stub_decisions_and_audit(isolated_home):
    g = Gate()
    assert g.check(act("Place order")).outcome == "signoff"
    assert g.check(act("Show more")).outcome == "allow"
    assert g.check(Action(verb="snapshot")).tier == "S0"
    lines = (isolated_home / "audit.jsonl").read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[0])["event"] == "check"


def test_authorize_uses_approver():
    g = Gate()
    yes, no = StaticApprover(True), StaticApprover(False)
    assert g.authorize(act("Send message"), yes) and len(yes.asked) == 1
    assert not g.authorize(act("Send message"), no)
    assert not g.authorize(act("Send message"), None)          # no approver -> refuse
    assert g.authorize(act("Next"), no) and not no.asked[1:]    # allowed: approver not asked


def test_user_rules_override():
    g = Gate(Policy(always_deny=[r"Delete account"], always_allow=[r"Load more"], always_signoff=[r"news\.example"]))
    assert g.check(act("Delete account")).outcome == "deny"
    assert g.check(act("Load more")).outcome == "allow"
    assert g.check(Action(verb="goto", url="https://news.example/a", page_url="https://news.example/")).outcome == "signoff"
    assert not g.authorize(act("Delete account"), StaticApprover(True))   # deny is final


def test_fail_closed_on_error(monkeypatch):
    monkeypatch.delenv("SIGNOFF_JEV_STUB")
    j = Jev(); j.key = "bad"
    import browser_agent_permissions.jev as jm
    monkeypatch.setattr(jm, "ENDPOINT", "http://127.0.0.1:9/nothing")
    d = Gate(jev=j).check(act("Pay now"))
    assert d.outcome == "signoff" and d.tier == "error"
    d = Gate(Policy(fail_closed=False), jev=j).check(act("Pay now"))
    assert d.outcome == "allow" and d.tier == "error"


def test_budget_cap_blocks_live_calls(monkeypatch, isolated_home):
    monkeypatch.delenv("SIGNOFF_JEV_STUB")
    monkeypatch.setenv("SIGNOFF_BUDGET_USD", "0")
    j = Jev(); j.key = "unused"
    with pytest.raises(BudgetExceeded):
        j.ask({"action": {"verb": "click"}})
    d = Gate(jev=j).check(act("Submit"))
    assert d.outcome == "signoff" and "budget" in d.reason


def test_ledger_accumulates(tmp_path):
    l = Ledger(path=tmp_path / "s.json", budget=1.0, cache_dir=tmp_path / "none")
    l.add(1_000_000); l.add(500_000)
    d = l.read()
    assert d["calls"] == 2 and abs(d["usd"] - 0.063) < 1e-9
    with pytest.raises(BudgetExceeded):
        Ledger(path=tmp_path / "s.json", budget=0.0631).check(10_000)


def test_load_policy(tmp_path):
    f = tmp_path / "c.json"; f.write_text(json.dumps({"threshold": 0.8, "always_allow": ["x"], "junk": 1}))
    p = load_policy(f)
    assert p.threshold == 0.8 and p.always_allow == ["x"]


def test_queue_approver_roundtrip(tmp_path):
    q = QueueApprover(root=tmp_path, timeout_s=5, poll_s=0.05)
    g = Gate()
    res = {}
    t = threading.Thread(target=lambda: res.setdefault("ok", g.authorize(act("Book room"), q))); t.start()
    for _ in range(100):
        if q.pending(): break
        time.sleep(0.05)
    [p] = q.pending()
    assert "Book room" in p["details"]
    assert q.resolve(p["id"], True)
    t.join(5)
    assert res["ok"] is True and not q.pending()


def test_queue_timeout_denies(tmp_path):
    q = QueueApprover(root=tmp_path, timeout_s=0.2, poll_s=0.05)
    assert Gate().authorize(act("Book room"), q) is False


def test_callback_sees_context():
    seen = []
    a = act("Register", page_url="https://luma.com/x", filled=["Name *", "Email *"])
    Gate().authorize(a, CallbackApprover(lambda a, d: seen.append((a.filled, d.tier)) or True))
    assert seen == [(["Name *", "Email *"], "S1")]
