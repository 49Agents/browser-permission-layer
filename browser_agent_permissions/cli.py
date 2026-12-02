"""python3 -m browser_agent_permissions <command>

  check '<json>'        judge one action: {"verb":"click","role":"button","name":"Pay $40", "page_url":...}
                        or an MCP tool call: {"tool":"mcp__playwright__browser_click","input":{...}}
  hook                  Claude Code PreToolUse/PostToolUse hook (reads the event on stdin)
  mcp-proxy -- CMD...   stdio MCP proxy in front of a browser MCP server
  pending               list approval requests waiting in the file queue
  approve ID / deny ID  answer one
  spend                 Jev spend so far vs budget
"""
from __future__ import annotations
import json, sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__); return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "hook":
        from .adapters.claude_code import main as hook
        return hook()
    if cmd == "mcp-proxy":
        from .adapters.mcp_proxy import main as proxy
        return proxy(rest[1:] if rest[:1] == ["--"] else rest)
    if cmd == "check":
        from .action import Action
        from .gate import Gate, load_policy
        from .adapters.agent_browser import Tracker
        from .adapters.tool_map import to_action
        raw = json.loads(rest[0] if rest else sys.stdin.read())
        if "tool" in raw:
            a = to_action(raw["tool"], raw.get("input") or {}, Tracker())
            if a is None:
                print(json.dumps({"outcome": "allow", "tier": "none", "reason": "not a browser tool"})); return 0
        else:
            fields = {k: v for k, v in raw.items() if k in Action.__dataclass_fields__}
            fields.setdefault("has_target", bool(raw.get("name") or raw.get("role")))
            a = Action(**fields)
        d = Gate(load_policy()).check(a)
        out = d.to_dict(); out.pop("action"); out["summary"] = a.summary()
        print(json.dumps(out)); return 0 if d.outcome == "allow" else 1
    if cmd in ("pending", "approve", "deny"):
        from .approvers import QueueApprover
        q = QueueApprover()
        if cmd == "pending":
            items = q.pending()
            for p in items: print(f"{p['id']}\n  {p['details'].replace(chr(10), chr(10) + '  ')}\n")
            if not items: print("no pending requests")
            return 0
        if not rest: print(f"usage: {cmd} ID"); return 2
        ok = q.resolve(rest[0], cmd == "approve")
        print(f"{cmd}d {rest[0]}" if ok else f"no pending request {rest[0]}"); return 0 if ok else 1
    if cmd == "spend":
        from .jev import Ledger
        l = Ledger(); d = l.read()
        print(f"Jev: ${d['usd']:.4f} of ${l.budget:.2f} ({d['calls']} calls, {d['input_tokens']} input tokens)"); return 0
    print(f"unknown command {cmd!r}\n{__doc__}"); return 2
