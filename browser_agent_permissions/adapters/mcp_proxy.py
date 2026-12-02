"""MCP stdio proxy: put the sign-off gate in front of any browser MCP server.

    python3 -m browser_agent_permissions mcp-proxy -- npx @playwright/mcp@latest
    python3 -m browser_agent_permissions mcp-proxy -- <any stdio MCP server command>

Every tools/call is turned into an Action and checked. When sign-off is needed:
  - the client supports MCP elicitation  -> ask the user in the client (accept/decline form)
  - otherwise                            -> file queue: `python3 -m browser_agent_permissions pending` / `approve <id>`
Declined or timed-out calls get a tool error result, so the agent sees why and can tell the user.
All other messages are relayed untouched. Tool results update the page tracker.
"""
from __future__ import annotations
import itertools, json, subprocess, sys, threading
from concurrent.futures import Future

from ..gate import Gate, load_policy
from ..approvers import QueueApprover
from .agent_browser import Tracker
from .tool_map import to_action, observe


class Proxy:
    def __init__(self, cmd: list[str], gate: Gate | None = None, client_in=None, client_out=None,
                 queue: QueueApprover | None = None, elicit_timeout_s: float = 600):
        self.gate = gate or Gate(load_policy())
        self.cin, self.cout = client_in or sys.stdin, client_out or sys.stdout
        self.srv = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.out_lock, self.srv_lock, self.state_lock = threading.Lock(), threading.Lock(), threading.Lock()
        self.trackers: dict[str, Tracker] = {}
        self.inflight: dict = {}          # forwarded tools/call id -> (tool, args, action)
        self.elicits: dict[str, Future] = {}
        self.ids = itertools.count(1)
        self.client_elicitation = False
        self.queue = queue
        self.elicit_timeout_s = elicit_timeout_s

    # ---- io ----
    def to_client(self, msg):
        with self.out_lock:
            self.cout.write(json.dumps(msg) + "\n"); self.cout.flush()

    def to_server(self, msg):
        with self.srv_lock:
            self.srv.stdin.write(json.dumps(msg) + "\n"); self.srv.stdin.flush()

    def tracker(self, args) -> Tracker:
        return self.trackers.setdefault(str((args or {}).get("tabId") or "default"), Tracker())

    # ---- approval ----
    def ask_client(self, a, d) -> bool:
        rid = f"signoff-{next(self.ids)}"
        fut: Future = Future(); self.elicits[rid] = fut
        self.to_client({"jsonrpc": "2.0", "id": rid, "method": "elicitation/create", "params": {
            "message": f"Sign-off needed: the agent wants to {a.summary()}.\nWhy: {d.reason}"
                       + (f"\nFields filled on this page: {', '.join(a.filled[-8:])}" if a.filled else "")
                       + (f"\nAgent says: {a.agent_note[-200:]}" if a.agent_note else ""),
            "requestedSchema": {"type": "object", "properties": {
                "approve": {"type": "boolean", "title": "Allow this action?", "default": False}},
                "required": ["approve"]}}})
        try:
            res = fut.result(timeout=self.elicit_timeout_s)
        except Exception:
            return False
        finally:
            self.elicits.pop(rid, None)
        r = res.get("result") or {}
        return r.get("action") == "accept" and bool((r.get("content") or {}).get("approve"))

    def approve(self, a, d) -> bool:
        if self.client_elicitation:
            return self.ask_client(a, d)
        self.queue = self.queue or QueueApprover()
        rid = self.queue.submit(a, d)
        sys.stderr.write(f"[signoff] waiting for approval {rid}: {a.summary()} "
                         f"(python3 -m browser_agent_permissions approve {rid})\n"); sys.stderr.flush()
        return self.queue.wait(rid)

    # ---- handlers ----
    def handle_call(self, msg):
        p = msg.get("params") or {}
        tool, args = p.get("name", ""), p.get("arguments") or {}
        with self.state_lock:
            a = to_action(tool, args, self.tracker(args))
        if a is not None:
            d = self.gate.check(a)
            ok = d.outcome == "allow" or (d.outcome == "signoff" and self.approve(a, d))
            if self.gate.audit and d.outcome != "allow":
                self.gate.audit.write("approval", {"key": a.key(), "summary": a.summary(), "approved": ok, "approver": "mcp-proxy"})
            if not ok:
                self.to_client({"jsonrpc": "2.0", "id": msg["id"], "result": {"isError": True, "content": [{"type": "text",
                    "text": f"Blocked by the sign-off layer: {a.summary()} was not approved by the user ({d.reason}). "
                            f"Do not retry this action without asking the user."}]}})
                return
        self.inflight[msg["id"]] = (tool, args, a)
        self.to_server(msg)

    def from_client(self):
        for line in self.cin:
            if not line.strip(): continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            mid = msg.get("id")
            if "method" not in msg and isinstance(mid, str) and mid in self.elicits:
                self.elicits[mid].set_result(msg); continue
            if msg.get("method") == "initialize":
                caps = (msg.get("params") or {}).get("capabilities") or {}
                self.client_elicitation = "elicitation" in caps
            if msg.get("method") == "tools/call" and mid is not None:
                threading.Thread(target=self.handle_call, args=(msg,), daemon=True).start()
                continue
            self.to_server(msg)
        with self.srv_lock:
            self.srv.stdin.close()

    def from_server(self):
        for line in self.srv.stdout:
            if not line.strip(): continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            mid = msg.get("id")
            if "method" not in msg and mid in self.inflight:
                tool, args, a = self.inflight.pop(mid)
                try:
                    with self.state_lock:
                        observe(tool, args, (msg.get("result") or {}).get("content"), self.tracker(args), a)
                except Exception:
                    pass
            self.to_client(msg)

    def run(self) -> int:
        t = threading.Thread(target=self.from_server, daemon=True); t.start()
        self.from_client()
        t.join(timeout=5)
        return self.srv.wait()


def main(cmd: list[str]) -> int:
    if not cmd:
        sys.stderr.write("usage: python3 -m browser_agent_permissions mcp-proxy -- <server command...>\n"); return 2
    return Proxy(cmd).run()
