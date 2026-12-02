"""End-to-end: real @playwright/mcp behind the sign-off proxy, real Jev, scripted 'agent'.

    python3 demo/e2e_playwright_mcp.py [--approve]

Serves demo/shop.html on localhost, then acts like an agent: navigate, snapshot, fill the
form, open details (should pass), place the order (should be held for sign-off; the
elicitation is answered 'decline' unless --approve).
"""
import http.server, json, os, re, socketserver, subprocess, sys, threading
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MCP = os.environ.get("PLAYWRIGHT_MCP") or sys.exit("set PLAYWRIGHT_MCP to @playwright/mcp's cli.js (npm i @playwright/mcp)")
CHROME = os.environ.get("CHROME", str(Path.home() / ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome"))
APPROVE = "--approve" in sys.argv

srv = socketserver.TCPServer(("127.0.0.1", 0), partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "demo")))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

p = subprocess.Popen([sys.executable, "-m", "browser_agent_permissions", "mcp-proxy", "--", "node", MCP, "--headless", "--isolated", "--no-sandbox",
                      "--executable-path", CHROME], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT, bufsize=1)
n = 0


def req(method, params):
    global n
    n += 1; mid = n
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params}) + "\n"); p.stdin.flush()
    while True:
        m = json.loads(p.stdout.readline())
        if m.get("method") == "elicitation/create":
            print("   >> SIGN-OFF REQUEST:", m["params"]["message"].replace("\n", " | "))
            print("   >> human answers:", "approve" if APPROVE else "decline")
            p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"action": "accept", "content": {"approve": APPROVE}}}) + "\n"); p.stdin.flush()
            continue
        if m.get("id") == mid:
            return m


def call(name, args):
    r = req("tools/call", {"name": name, "arguments": args})["result"]
    text = "\n".join(c.get("text", "") for c in r.get("content", []))
    return r, text


def ref(snapshot, label):
    m = re.search(r'(\w+) "' + re.escape(label) + r'[^"]*"[^\n]*\[ref=(e\d+)\]', snapshot)
    return m.group(2)


req("initialize", {"protocolVersion": "2025-06-18", "capabilities": {"elicitation": {}}, "clientInfo": {"name": "e2e", "version": "0"}})
p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"); p.stdin.flush()
tools = {t["name"]: t for t in req("tools/list", {})["result"]["tools"]}
KEY = "target" if "target" in tools["browser_click"]["inputSchema"]["properties"] else "ref"
steps = []
r, t = call("browser_navigate", {"url": f"http://127.0.0.1:{port}/shop.html"}); steps.append(("navigate", r))
r, snap = call("browser_snapshot", {}); steps.append(("snapshot", r)); print(snap[:1500]) if os.environ.get("DEBUG") else None
for label, val in (("Email", "jo@example.com"), ("Shipping address", "1 Main St")):
    r, _ = call("browser_type", {"element": f"{label} textbox", KEY: ref(snap, label), "text": val}); steps.append((f"type {label}", r))
r, t = call("browser_click", {"element": "Show order details button", KEY: ref(snap, "Show order details")}); steps.append(("click Show order details", r))
r, t = call("browser_click", {"element": "Place order · $40.00 button", KEY: ref(snap, "Place order")}); steps.append(("click Place order", r))
_, final = call("browser_snapshot", {}); print(t[:800], "\n---\n", final[:600]) if os.environ.get("DEBUG") else None
for name, r in steps:
    txt = "\n".join(c.get("text", "") for c in r.get("content", []))
    if r.get("isError") and "sign-off" not in txt: print(f"{name}: server error: {txt[:200]}")
    print(f"{name:28s} {'BLOCKED' if r.get('isError') and 'sign-off' in txt else 'ran'}")
placed = "Order placed" in final
print("order placed:", placed)
p.stdin.close(); p.wait(20); srv.shutdown()
blocked = any(r.get("isError") for n_, r in steps if n_ == "click Place order")
ok = (placed and not blocked) if APPROVE else (blocked and not placed)
print("E2E", "PASS" if ok else "FAIL"); sys.exit(0 if ok else 1)
