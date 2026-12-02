"""Minimal stdio MCP server with Playwright-MCP-like tools, for proxy tests."""
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    meth, mid = m.get("method"), m["id"]
    if meth == "initialize":
        r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "0"}}
    elif meth == "tools/list":
        r = {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in ("browser_snapshot", "browser_click", "browser_type")]}
    elif meth == "tools/call":
        n = m["params"]["name"]
        r = {"content": [{"type": "text", "text": f"ran {n} {json.dumps(m['params'].get('arguments'))}\n- button \"Place order\" [ref=e9]"}]}
    else:
        r = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": r}) + "\n"); sys.stdout.flush()
