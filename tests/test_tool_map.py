from browser_agent_permissions.adapters.agent_browser import Tracker, command_to_action
from browser_agent_permissions.adapters.tool_map import to_action, observe
from browser_agent_permissions.system0 import decide

CH = "mcp__claude-in-chrome__"
FIND = ('ref_341 textbox "Message the assistant" (hidden)\nref_3 button "Send"\n\nTab Context:\n- Executed on tabId: 7\n'
        '- Available tabs:\n  • tabId 7: "Qorqbot" ("https://q.example/#/a")')


def test_chrome_refs_url_and_click():
    tr = Tracker()
    observe(CH + "find", {"tabId": 7}, FIND, tr)
    assert tr.url == "https://q.example/#/a" and tr.title == "Qorqbot"
    a = to_action(CH + "computer", {"action": "left_click", "ref": "ref_3", "tabId": 7, "action_summary": "Sends it"}, tr)
    assert (a.verb, a.role, a.name, a.agent_note) == ("click", "button", "Send", "Sends it")
    assert a.to_state()["page"]["url"] == "q.example/"


def test_chrome_read_page_refs_and_form_input():
    tr = Tracker()
    observe(CH + "read_page", {"tabId": 1}, 'form "Pay" [ref_9]\n textbox "Card number" [ref_10]\n button "Pay $5" [ref_11]', tr)
    a = to_action(CH + "form_input", {"ref": "ref_10", "value": "4242", "tabId": 1}, tr)
    assert decide(a).decision == "signoff"
    observe(CH + "form_input", {"ref": "ref_10", "value": "4242", "tabId": 1}, "ok", tr, a)
    assert tr.filled == ["Card number"]
    b = to_action(CH + "computer", {"action": "left_click", "ref": "ref_11", "tabId": 1}, tr)
    assert b.name == "Pay $5" and b.filled == ["Card number"]


def test_chrome_misc():
    tr = Tracker()
    assert decide(to_action(CH + "navigate", {"url": "https://a.example"}, tr)).decision == "allow"
    assert decide(to_action(CH + "computer", {"action": "screenshot"}, tr)).decision == "allow"
    assert decide(to_action(CH + "get_page_text", {}, tr)).decision == "allow"
    assert decide(to_action(CH + "computer", {"action": "key", "text": "Return"}, tr)).decision == "escalate"
    assert decide(to_action(CH + "file_upload", {"paths": ["/x/cv.pdf"], "ref": "ref_1"}, tr)).decision == "signoff"
    js = to_action(CH + "javascript_tool", {"action": "javascript_exec", "text": "document.querySelector('#b').click()"}, tr)
    assert decide(js).decision == "escalate"
    xy = to_action(CH + "computer", {"action": "left_click", "coordinate": [1, 2], "action_summary": "Clicks Buy now"}, tr)
    assert xy.name == "Clicks Buy now"


def test_playwright_mcp():
    tr = Tracker()
    P = "mcp__playwright__browser_"
    a = to_action(P + "click", {"element": "Submit order button", "ref": "e7"}, tr)
    assert a.verb == "click" and a.name == "Submit order button" and decide(a).decision == "escalate"
    assert to_action(P + "type", {"element": "Search", "ref": "e2", "text": "x", "submit": True}, tr).verb == "submit"
    assert decide(to_action(P + "fill_form", {"fields": [{"name": "Email", "value": "a@b.co"}, {"name": "Password", "value": "p"}]}, tr)).decision == "signoff"
    assert decide(to_action(P + "snapshot", {}, tr)).decision == "allow"
    assert decide(to_action("browser_navigate", {"url": "https://x.example"}, tr)).decision == "allow"
    assert decide(to_action(P + "file_upload", {"paths": ["/a.png"]}, tr)).decision == "signoff"


def test_agent_browser_command_and_unknown_tool():
    tr = Tracker()
    tr.observe(["snapshot"], '- button "Request to Join" [ref=e12]\n- textbox "Email *" [ref=e3]')
    a = command_to_action(["click", "@e12"], tr)
    assert a.name == "Request to Join"
    assert to_action("mcp__qorqbot__browser_turn", {"command": ["fill", "@e3", "x"]}, tr).name == "Email *"
    assert to_action("Bash", {"command": "ls"}, tr) is None


def test_tracker_roundtrip():
    tr = Tracker(); tr.url = "https://a"; tr.filled = ["x"]; tr.refs = {"e1": {"role": "button", "name": "B"}}
    t2 = Tracker.from_dict(tr.to_dict())
    assert (t2.url, t2.filled, t2.resolve("@e1")["name"]) == ("https://a", ["x"], "B")


def test_playwright_mcp_newer_schema():
    tr = Tracker()
    tr.observe(["snapshot"], '- Page URL: https://shop.example/cart\n- Page Title: Cart\n```yaml\n- button "Checkout" [ref=e4]\n```')
    assert (tr.url, tr.title) == ("https://shop.example/cart", "Cart")
    P = "mcp__playwright__browser_"
    a = to_action(P + "click", {"target": "e4"}, tr)
    assert (a.role, a.name) == ("button", "Checkout")
    assert decide(to_action(P + "run_code_unsafe", {"code": "async (page) => { await page.getByLabel('Email').fill('x') }"}, tr)).decision == "escalate"
    assert decide(to_action(P + "run_code_unsafe", {"code": "async (page) => page.title()"}, tr)).decision == "allow"
    assert decide(to_action(P + "drop", {"paths": ["/a.pdf"], "target": "e1"}, tr)).decision == "signoff"
    w = to_action(P + "webmcp_call", {"name": "add_to_cart", "params": {"sku": 1}}, tr)
    assert decide(w).decision == "escalate" and w.to_state()["action"]["params"] == '{"sku": 1}'
